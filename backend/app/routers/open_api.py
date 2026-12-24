"""开放 API（G-01）：API Key 鉴权的检索/问答能力 + Key 管理。

业务端点 /api/v1/*：Bearer rk-… 鉴权，scope + KB 授权 + 每 Key 限流。
管理端点 /api/admin/api-keys：会话管理员鉴权；密钥 SHA-256 哈希存储，明文仅创建/轮换时返回一次。
"""
import logging
import secrets
import time
from datetime import datetime, timedelta, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from .. import agent, auth, db, llm, ratelimit, retrieval, services

logger = logging.getLogger("ragagent.openapi")
router = APIRouter(prefix="/api/v1", tags=["open-api"])
admin_router = APIRouter(prefix="/api/admin/api-keys", tags=["api-keys"])

VALID_SCOPES = {"retrieval", "chat", "read"}


def _key_scope(key, requested):
    allowed = auth.api_key_allowed_kbs(key)
    if not allowed:
        raise HTTPException(403, "API Key 没有可访问的知识库")
    if requested:
        bad = [k for k in requested if k not in set(allowed)]
        if bad:
            raise HTTPException(403, "无权访问部分知识库")
        return requested
    return allowed


def _rate(key):
    ratelimit.check(f"apikey:{key['id']}", int(key.get("rate_limit") or 60), 60, "开放 API")


class OpenRetrievalRequest(BaseModel):
    query: str
    topK: Optional[int] = None
    mode: Optional[str] = None
    kbIds: list[str] = Field(default_factory=list)
    docIds: list[str] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)


@router.post("/retrieval")
def open_retrieval(body: OpenRetrievalRequest, key: dict = Depends(auth.require_api_scope("retrieval"))):
    """混合检索（跟随 KB 检索配置）：返回命中 Chunk、三路分数与排名。"""
    _rate(key)
    if not (body.query or "").strip():
        raise HTTPException(400, "query 不能为空")
    scope = _key_scope(key, body.kbIds)
    mode = body.mode if body.mode in ("hybrid", "vector", "bm25") else None
    return retrieval.search(
        body.query.strip(), top_k=min(30, body.topK) if body.topK else None, mode=mode,
        doc_ids=body.docIds or None, kb_ids=scope, tags=body.tags or None,
    )


class OpenChatRequest(BaseModel):
    message: str
    kbIds: list[str] = Field(default_factory=list)
    topK: Optional[int] = None
    tags: list[str] = Field(default_factory=list)


@router.post("/chat")
async def open_chat(body: OpenChatRequest, key: dict = Depends(auth.require_api_scope("chat"))):
    """同步问答（单轮、无会话记忆）：返回带来源的完整回答。机密证据自动本地抽取。"""
    _rate(key)
    message = (body.message or "").strip()
    if not message:
        raise HTTPException(400, "message 不能为空")
    if len(message) > 4000:
        raise HTTPException(400, "问题过长（上限 4000 字）")
    scope = _key_scope(key, body.kbIds)
    started = time.perf_counter()
    prepared = agent.prepare_answer(
        message, session_id=None, top_k=min(12, body.topK) if body.topK else None, mode=None,
        doc_ids=[], use_memory=False, kb_ids=scope, tags=body.tags or None,
    )
    answer = prepared.get("answer") or ""
    sources = prepared.get("sources") or []
    generator = prepared.get("generator", "extractive")
    usage = dict(prepared.get("usage") or {})
    if prepared.get("use_llm") and prepared.get("llm_messages"):
        sink = {}
        try:
            text = ""
            async for chunk in llm.stream_answer(prepared["llm_messages"], sink):
                text += chunk
            if not text.strip():
                raise RuntimeError("empty LLM response")
            answer, _invalid = agent.sanitize_citations(text, len(sources))
            generator = "llm"
            usage = {
                "promptTokens": sink.get("prompt_tokens") or usage.get("promptTokens", 0),
                "completionTokens": sink.get("completion_tokens") or len(text) // 2,
                "totalTokens": sink.get("total_tokens") or 0,
            }
            if not usage["totalTokens"]:
                usage["totalTokens"] = usage["promptTokens"] + usage["completionTokens"]
        except Exception as exc:
            logger.warning("open-api chat LLM failed, fallback: %s", exc)
            answer, sources, conf = agent.compose_fallback_from_prepared(prepared)
            prepared["confidence"] = conf
            generator = "extractive"
    latency = int((time.perf_counter() - started) * 1000)
    top_score = (sources[0].get("scores") or {}).get("finalNorm", 0.0) if sources else 0.0
    db.execute(
        """INSERT INTO query_logs (id, session_id, user_id, kb_ids, question, answer, mode, latency_ms,
                                   top_score, source_count, insufficient, research, created_at, message_id)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (db.uid("log"), None, f"apikey:{key['id']}", db.json_dump(scope), message, answer,
         (prepared.get("searchResult") or {}).get("mode", "hybrid"), latency, top_score, len(sources),
         1 if prepared.get("insufficient") else 0, 0, db.now_iso(), ""),
    )
    return {
        "answer": answer, "sources": sources, "confidence": prepared.get("confidence", 0.0),
        "generator": generator, "model": llm.llm_model() if generator == "llm" else None,
        "usage": usage, "latencyMs": latency, "rewrittenQuery": prepared.get("rewrittenQuery"),
        "intent": prepared.get("intent"), "citedNumbers": prepared.get("citedNumbers") or [],
    }


@router.post("/chat/stream")
async def open_chat_stream(request: Request, body: OpenChatRequest,
                           key: dict = Depends(auth.require_api_scope("chat"))):
    """流式 SSE 问答（单轮、Bearer API Key 鉴权）：依次推送 sources → delta* → done。"""
    _rate(key)
    message = (body.message or "").strip()
    if not message:
        raise HTTPException(400, "message 不能为空")
    if len(message) > 4000:
        raise HTTPException(400, "问题过长（上限 4000 字）")
    scope = _key_scope(key, body.kbIds)
    started = time.perf_counter()
    prepared = agent.prepare_answer(
        message, session_id=None, top_k=min(12, body.topK) if body.topK else None, mode=None,
        doc_ids=[], use_memory=False, kb_ids=scope, tags=body.tags or None,
    )

    async def gen():
        sources = prepared.get("sources") or []
        generator = prepared.get("generator", "extractive")
        answer = ""
        usage = dict(prepared.get("usage") or {})
        yield services.sse("sources", {
            "sources": sources,
            "confidence": prepared.get("confidence", 0.0),
            "rewrittenQuery": prepared.get("rewrittenQuery"),
            "intent": prepared.get("intent"),
        })
        if prepared.get("use_llm") and prepared.get("llm_messages"):
            sink = {}
            try:
                async for chunk in llm.stream_answer(prepared["llm_messages"], sink):
                    if await request.is_disconnected():
                        break
                    answer += chunk
                    yield services.sse("delta", {"text": chunk})
                if answer.strip():
                    answer, _ = agent.sanitize_citations(answer, len(sources))
                    generator = "llm"
                    usage = {
                        "promptTokens": sink.get("prompt_tokens") or usage.get("promptTokens", 0),
                        "completionTokens": sink.get("completion_tokens") or len(answer) // 2,
                        "totalTokens": sink.get("total_tokens") or 0,
                    }
                    if not usage["totalTokens"]:
                        usage["totalTokens"] = usage["promptTokens"] + usage["completionTokens"]
                else:
                    raise RuntimeError("empty LLM response")
            except Exception as exc:
                logger.warning("open-api stream LLM failed, fallback: %s", exc)
                answer, sources, conf = agent.compose_fallback_from_prepared(prepared)
                prepared["confidence"] = conf
                generator = "extractive"
                yield services.sse("delta", {"text": answer})
        else:
            answer = prepared.get("answer") or ""
            if answer:
                yield services.sse("delta", {"text": answer})
        latency = int((time.perf_counter() - started) * 1000)
        top_score = (sources[0].get("scores") or {}).get("finalNorm", 0.0) if sources else 0.0
        db.execute(
            """INSERT INTO query_logs (id, session_id, user_id, kb_ids, question, answer, mode, latency_ms,
                                       top_score, source_count, insufficient, research, created_at, message_id)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (db.uid("log"), None, f"apikey:{key['id']}", db.json_dump(scope), message, answer,
             (prepared.get("searchResult") or {}).get("mode", "hybrid"), latency, top_score, len(sources),
             1 if prepared.get("insufficient") else 0, 0, db.now_iso(), ""),
        )
        yield services.sse("done", {
            "answer": answer, "sources": sources, "confidence": prepared.get("confidence", 0.0),
            "generator": generator, "model": llm.llm_model() if generator == "llm" else None,
            "usage": usage, "latencyMs": latency,
        })

    headers = {"Cache-Control": "no-cache, no-transform", "Connection": "keep-alive", "X-Accel-Buffering": "no"}
    return StreamingResponse(gen(), media_type="text/event-stream", headers=headers)


@router.get("/kbs")
def open_kbs(key: dict = Depends(auth.get_api_key)):
    """列出该 Key 可访问的知识库。"""
    allowed = auth.api_key_allowed_kbs(key)
    if not allowed:
        return {"knowledgeBases": []}
    marks = ",".join("?" for _ in allowed)
    rows = db.query(
        f"""SELECT kb.id, kb.name, kb.description, kb.classification,
                   (SELECT COUNT(*) FROM documents d WHERE d.kb_id = kb.id) AS doc_count
            FROM knowledge_bases kb WHERE kb.id IN ({marks})""", allowed,
    )
    return {"knowledgeBases": rows}


@router.get("/documents")
def open_documents(kbId: str = "", key: dict = Depends(auth.get_api_key)):
    """列出授权范围内的文档（元数据）。"""
    allowed = auth.api_key_allowed_kbs(key)
    if kbId:
        if kbId not in allowed:
            raise HTTPException(403, "无权访问该知识库")
        allowed = [kbId]
    if not allowed:
        return {"documents": []}
    marks = ",".join("?" for _ in allowed)
    rows = db.query(
        f"""SELECT id, name, ext, kb_id, status, chunk_count, token_count, tags, updated_at
            FROM documents WHERE kb_id IN ({marks}) AND status = 'ready' ORDER BY updated_at DESC LIMIT 500""",
        allowed,
    )
    for r in rows:
        r["tags"] = db.json_load(r.get("tags"), []) or []
    return {"documents": rows}


# ---------------------------------------------------------------- 管理端点

class KeyCreate(BaseModel):
    name: str
    scopes: list[str] = Field(default_factory=lambda: ["retrieval", "chat"])
    kbIds: list[str] = Field(default_factory=list)
    rateLimit: int = 60
    expiresDays: Optional[int] = None


class KeyPatch(BaseModel):
    name: Optional[str] = None
    scopes: Optional[list[str]] = None
    kbIds: Optional[list[str]] = None
    rateLimit: Optional[int] = None
    enabled: Optional[bool] = None
    expiresDays: Optional[int] = None


def _validate_key_fields(name, scopes, kb_ids, rate_limit, expires_days):
    if not (1 <= len((name or "").strip()) <= 60):
        raise HTTPException(400, "名称长度 1~60 字")
    if not scopes or not set(scopes) <= VALID_SCOPES:
        raise HTTPException(400, f"scopes 仅支持 {'/'.join(sorted(VALID_SCOPES))} 且非空")
    for k in kb_ids or []:
        if not db.query_one("SELECT id FROM knowledge_bases WHERE id = ?", (k,)):
            raise HTTPException(400, f"知识库不存在：{k}")
    if not 1 <= int(rate_limit) <= 600:
        raise HTTPException(400, "rateLimit 范围 1~600 次/分钟")
    if expires_days is not None and not 1 <= int(expires_days) <= 3650:
        raise HTTPException(400, "expiresDays 范围 1~3650 天")


def _public_key(row):
    out = dict(row)
    out.pop("key_hash", None)
    out["scopes"] = db.json_load(out.get("scopes"), []) or []
    out["kb_ids"] = db.json_load(out.get("kb_ids"), []) or []
    out["masked"] = (out.get("key_prefix") or "") + "••••••••"
    out["enabled"] = bool(out.get("enabled"))
    return out


def _expires_at(days):
    if not days:
        return None
    return (datetime.now(timezone.utc) + timedelta(days=int(days))).isoformat(timespec="milliseconds").replace("+00:00", "Z")


@admin_router.get("")
def list_keys(user: dict = Depends(auth.require_admin)):
    rows = db.query("SELECT * FROM api_keys ORDER BY created_at DESC")
    return {"keys": [_public_key(r) for r in rows]}


@admin_router.post("")
def create_key(body: KeyCreate, user: dict = Depends(auth.require_admin)):
    _validate_key_fields(body.name, body.scopes, body.kbIds, body.rateLimit, body.expiresDays)
    secret = "rk-" + secrets.token_hex(16)
    now = db.now_iso()
    kid = db.uid("key")
    db.execute(
        """INSERT INTO api_keys (id, name, key_prefix, key_hash, scopes, kb_ids, rate_limit, expires_at,
                                 enabled, use_count, created_by, created_at, updated_at)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (kid, body.name.strip(), secret[:11], auth.hash_api_key(secret), db.json_dump(sorted(set(body.scopes))),
         db.json_dump(body.kbIds), int(body.rateLimit), _expires_at(body.expiresDays), 1, 0, user["id"], now, now),
    )
    auth.audit("api_key_created", username=user["username"], user_id=user["id"], detail=body.name.strip())
    return {"key": _public_key(db.query_one("SELECT * FROM api_keys WHERE id = ?", (kid,))), "secret": secret}


@admin_router.patch("/{kid}")
def patch_key(kid: str, body: KeyPatch, user: dict = Depends(auth.require_admin)):
    row = db.query_one("SELECT * FROM api_keys WHERE id = ?", (kid,))
    if not row:
        raise HTTPException(404, "API Key 不存在")
    name = body.name if body.name is not None else row["name"]
    scopes = body.scopes if body.scopes is not None else db.json_load(row["scopes"], [])
    kb_ids = body.kbIds if body.kbIds is not None else db.json_load(row["kb_ids"], [])
    rate = body.rateLimit if body.rateLimit is not None else row["rate_limit"]
    _validate_key_fields(name, scopes, kb_ids, rate, body.expiresDays)
    fields = ["name = ?", "scopes = ?", "kb_ids = ?", "rate_limit = ?"]
    params = [name.strip(), db.json_dump(sorted(set(scopes))), db.json_dump(kb_ids), int(rate)]
    if body.enabled is not None:
        fields.append("enabled = ?"); params.append(1 if body.enabled else 0)
    if body.expiresDays is not None:
        fields.append("expires_at = ?"); params.append(_expires_at(body.expiresDays))
    fields.append("updated_at = ?"); params.append(db.now_iso()); params.append(kid)
    db.execute(f"UPDATE api_keys SET {', '.join(fields)} WHERE id = ?", params)
    auth.audit("api_key_updated", username=user["username"], user_id=user["id"], detail=name)
    return {"key": _public_key(db.query_one("SELECT * FROM api_keys WHERE id = ?", (kid,)))}


@admin_router.post("/{kid}/rotate")
def rotate_key(kid: str, user: dict = Depends(auth.require_admin)):
    row = db.query_one("SELECT * FROM api_keys WHERE id = ?", (kid,))
    if not row:
        raise HTTPException(404, "API Key 不存在")
    secret = "rk-" + secrets.token_hex(16)
    db.execute(
        "UPDATE api_keys SET key_prefix = ?, key_hash = ?, updated_at = ? WHERE id = ?",
        (secret[:11], auth.hash_api_key(secret), db.now_iso(), kid),
    )
    auth.audit("api_key_rotated", username=user["username"], user_id=user["id"], detail=row["name"])
    return {"key": _public_key(db.query_one("SELECT * FROM api_keys WHERE id = ?", (kid,))), "secret": secret}


@admin_router.delete("/{kid}")
def delete_key(kid: str, user: dict = Depends(auth.require_admin)):
    row = db.query_one("SELECT * FROM api_keys WHERE id = ?", (kid,))
    if not row:
        raise HTTPException(404, "API Key 不存在")
    db.execute("DELETE FROM api_keys WHERE id = ?", (kid,))
    auth.audit("api_key_deleted", username=user["username"], user_id=user["id"], detail=row["name"])
    return {"ok": True}
