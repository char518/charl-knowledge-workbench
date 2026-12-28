"""飞书 / 钉钉机器人 Webhook 接收与管理接口。

公开回调端点：
- POST /api/im/feishu/{bot_id}/webhook
- POST /api/im/dingtalk/{bot_id}/webhook

管理端点（admin）：
- GET/POST /api/admin/im-bots
- PATCH/DELETE /api/admin/im-bots/{bot_id}
- POST /api/admin/im-bots/{bot_id}/test
"""
import asyncio
import logging
import time
from typing import Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from .. import agent, auth, db, llm, ratelimit, tenant
from ..connectors import crypto
from ..im import adapters

logger = logging.getLogger("ragagent.im")
router = APIRouter(prefix="/api/im", tags=["im-webhooks"])
admin_router = APIRouter(prefix="/api/admin/im-bots", tags=["im-bots"])

VALID_PROVIDERS = {"feishu", "dingtalk"}


class ImBotCreate(BaseModel):
    name: str
    provider: str
    kbIds: list[str] = Field(default_factory=list)
    credentials: dict = Field(default_factory=dict)
    enabled: bool = True
    rateLimit: int = 60
    greeting: str = ""
    showSources: bool = True


class ImBotPatch(BaseModel):
    name: Optional[str] = None
    kbIds: Optional[list[str]] = None
    credentials: Optional[dict] = None
    enabled: Optional[bool] = None
    rateLimit: Optional[int] = None
    greeting: Optional[str] = None
    showSources: Optional[bool] = None


class ImBotTestRequest(BaseModel):
    message: str


def _public_bot(row: dict) -> dict:
    creds = crypto.decrypt_credentials(row.get("credentials_enc") or "")
    masked = {}
    for k, v in creds.items():
        sv = str(v or "")
        if not sv:
            continue
        if k in ("app_id", "base_url"):
            masked[k] = sv
        else:
            masked[k] = f"****{sv[-4:]}" if len(sv) > 4 else "****"
    provider = row["provider"]
    return {
        "id": row["id"],
        "name": row["name"],
        "provider": provider,
        "kb_ids": db.json_load(row.get("kb_ids"), []) or [],
        "enabled": bool(row.get("enabled")),
        "rate_limit": int(row.get("rate_limit") or 60),
        "greeting": row.get("greeting") or "",
        "show_sources": bool(row.get("show_sources")),
        "credentials_masked": masked,
        "credentials_configured": bool(creds),
        "webhook_path": f"/api/im/{provider}/{row['id']}/webhook",
        "last_event_at": row.get("last_event_at"),
        "use_count": int(row.get("use_count") or 0),
        "created_at": row.get("created_at"),
        "updated_at": row.get("updated_at"),
    }


def _bot_scope_kbs(bot: dict) -> list[str]:
    ids = db.json_load(bot.get("kb_ids"), []) or []
    if ids:
        placeholders = ",".join("?" for _ in ids)
        rows = db.query(f"SELECT id FROM knowledge_bases WHERE id IN ({placeholders})", ids)
        return [r["id"] for r in rows]
    rows = db.query("SELECT id FROM knowledge_bases WHERE visibility = 'public'")
    return [r["id"] for r in rows]


def _validate_kbs(kb_ids: list[str]) -> list[str]:
    out = list(dict.fromkeys([k.strip() for k in (kb_ids or []) if k and k.strip()]))
    if out:
        placeholders = ",".join("?" for _ in out)
        found = {r["id"] for r in db.query(f"SELECT id FROM knowledge_bases WHERE id IN ({placeholders})", out)}
        missing = [k for k in out if k not in found]
        if missing:
            raise HTTPException(400, f"知识库不存在：{', '.join(missing)}")
    return out


def _dedup_claim(event_id: str, provider: str) -> bool:
    """原子记录 event_id，若已处理过返回 False（优先 Redis SET NX EX，回退 DB）。"""
    if not event_id:
        return True
    from .. import redis_store
    redis_res = redis_store.claim_dedup(f"{provider}:{event_id}", ttl_s=86400)
    if redis_res is not None:
        return redis_res
    try:
        with db.transaction() as conn:
            cur = conn.execute(
                """INSERT INTO im_event_dedup (event_id, provider, created_at) VALUES (?,?,?)
                   ON CONFLICT (event_id) DO NOTHING""",
                (f"{provider}:{event_id}", provider, db.now_iso()),
            )
            return cur.rowcount == 1
    except Exception:
        return True


def _audit(event: str, user: dict, detail: str):
    try:
        db.execute(
            "INSERT INTO auth_audit (id, user_id, username, event, ip, detail, created_at) VALUES (?,?,?,?,?,?,?)",
            (db.uid("aud"), user.get("id"), user.get("username"), event, "", detail, db.now_iso()),
        )
    except Exception:
        pass


async def _run_rag_answer(bot: dict, question: str, sender_id: str = "tester", record_log: bool = True) -> dict:
    scope = _bot_scope_kbs(bot)
    if not scope:
        return {
            "answer": "当前机器人尚未绑定可访问的知识库，请联系管理员配置。",
            "sources": [],
            "insufficient": True,
            "generator": "system",
            "latencyMs": 0,
        }
    started = time.perf_counter()
    prepared = agent.prepare_answer(
        question, session_id=None, top_k=None, mode=None,
        doc_ids=[], use_memory=False, kb_ids=scope,
    )
    answer = prepared.get("answer") or ""
    sources = prepared.get("sources") or []
    generator = prepared.get("generator", "extractive")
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
        except Exception as exc:
            logger.warning("im bot LLM failed, fallback: %s", exc)
            answer, sources, conf = agent.compose_fallback_from_prepared(prepared)
            prepared["confidence"] = conf
            generator = "extractive"
    latency = int((time.perf_counter() - started) * 1000)
    log_id = ""
    if record_log:
        log_id = db.uid("log")
        top_score = (sources[0].get("scores") or {}).get("finalNorm", 0.0) if sources else 0.0
        db.execute(
            """INSERT INTO query_logs (id, session_id, user_id, kb_ids, question, answer, mode, latency_ms,
                                       top_score, source_count, insufficient, research, created_at, message_id)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (log_id, None, f"im:{bot['provider']}:{bot['id']}:{sender_id}", db.json_dump(scope),
             question, answer, (prepared.get("searchResult") or {}).get("mode", "hybrid"),
             latency, top_score, len(sources), 1 if prepared.get("insufficient") else 0, 0, db.now_iso(), ""),
        )
        db.execute(
            "UPDATE im_bots SET use_count = use_count + 1, last_event_at = ? WHERE id = ?",
            (db.now_iso(), bot["id"]),
        )
    return {
        "answer": answer,
        "sources": sources,
        "insufficient": bool(prepared.get("insufficient")),
        "generator": generator,
        "latencyMs": latency,
        "logId": log_id,
    }


def _load_active_bot(bot_id: str, expected_provider: str) -> tuple[dict, dict]:
    bot = db.query_one("SELECT * FROM im_bots WHERE id = ? AND provider = ?", (bot_id, expected_provider))
    if not bot:
        raise HTTPException(404, "机器人不存在")
    if not bot.get("enabled"):
        raise HTTPException(403, "机器人已停用")
    creds = crypto.decrypt_credentials(bot.get("credentials_enc") or "")
    return bot, creds


# ---------- 飞书 Webhook ----------

async def _feishu_process_and_reply(bot: dict, creds: dict, evt: dict, tenant_id: str | None = None):
    tid = (tenant_id or bot.get("tenant_id") or tenant.DEFAULT_TENANT_ID).strip() or tenant.DEFAULT_TENANT_ID
    try:
        with tenant.tenant_scope(tid):
            text = evt.get("text") or ""
            if not text or text in ("帮助", "help", "/help"):
                answer = (bot.get("greeting") or "您好！直接发送问题即可查询企业知识库，回答会附带可核查来源。").strip()
                card = adapters.feishu_build_card(answer, [], show_sources=False, title=bot["name"])
            else:
                res = await _run_rag_answer(bot, text, sender_id=evt.get("sender_id") or "unknown")
                card = adapters.feishu_build_card(
                    res["answer"], res["sources"],
                    show_sources=bool(bot.get("show_sources")),
                    title=bot["name"],
                    insufficient=res["insufficient"],
                    log_id=res.get("logId") or "",
                )
        await adapters.feishu_reply_card(evt["message_id"], card, creds)
    except Exception:
        logger.exception("feishu async reply failed for bot %s", bot.get("id"))


@router.post("/feishu/{bot_id}/webhook")
async def feishu_webhook(bot_id: str, request: Request, background: BackgroundTasks):
    bot, creds = _load_active_bot(bot_id, "feishu")
    raw_body = await request.json()

    encrypt_key = (creds.get("encrypt_key") or "").strip()
    if "encrypt" in raw_body:
        if not encrypt_key:
            raise HTTPException(400, "收到加密事件但未配置 Encrypt Key")
        try:
            payload = adapters.feishu_decrypt(raw_body["encrypt"], encrypt_key)
        except Exception:
            raise HTTPException(400, "飞书事件解密失败")
    else:
        payload = raw_body

    if not adapters.feishu_verify_token(payload, (creds.get("verification_token") or "").strip()):
        raise HTTPException(401, "Verification Token 校验失败")

    if payload.get("type") == "url_verification":
        return {"challenge": payload.get("challenge", "")}

    fb = adapters.feishu_extract_card_feedback(payload)
    if fb:
        row = db.query_one("SELECT id, user_id FROM query_logs WHERE id = ?", (fb["log_id"],))
        if not row or not str(row.get("user_id") or "").startswith(f"im:feishu:{bot['id']}:"):
            raise HTTPException(404, "对应问答记录不存在")
        db.execute("UPDATE query_logs SET feedback = ? WHERE id = ?", (fb["rating"], fb["log_id"]))
        tip = "感谢反馈：有帮助" if fb["rating"] == 1 else "感谢反馈，我们会持续优化答案"
        return {"toast": {"type": "success", "content": tip}}

    ratelimit.check(f"imbot:{bot['id']}", int(bot.get("rate_limit") or 60), 60, "飞书机器人")
    evt = adapters.feishu_extract_event(payload)
    if evt["kind"] != "message":
        return {"ok": True, "ignored": evt["kind"]}

    if not _dedup_claim(evt.get("event_id") or evt.get("message_id"), "feishu"):
        return {"ok": True, "duplicate": True}

    bot_tid = (bot.get("tenant_id") or tenant.current_tenant_id()).strip() or tenant.DEFAULT_TENANT_ID
    background.add_task(_feishu_process_and_reply, bot, creds, evt, bot_tid)
    return {"ok": True, "accepted": True}


# ---------- 钉钉 Webhook ----------

async def _dingtalk_send_reply(session_webhook: str, body: dict):
    try:
        await adapters.dingtalk_reply_webhook(session_webhook, body)
    except Exception:
        logger.exception("dingtalk async reply failed")


@router.post("/dingtalk/{bot_id}/webhook")
async def dingtalk_webhook(bot_id: str, request: Request, background: BackgroundTasks):
    bot, creds = _load_active_bot(bot_id, "dingtalk")
    app_secret = (creds.get("app_secret") or "").strip()
    timestamp = request.headers.get("timestamp") or ""
    sign = request.headers.get("sign") or ""
    if app_secret and not adapters.dingtalk_verify_sign(timestamp, sign, app_secret):
        raise HTTPException(401, "钉钉签名校验失败")

    payload = await request.json()
    ratelimit.check(f"imbot:{bot['id']}", int(bot.get("rate_limit") or 60), 60, "钉钉机器人")
    evt = adapters.dingtalk_extract_event(payload)
    if evt["kind"] != "message":
        return {"ok": True, "ignored": evt["kind"]}

    if not _dedup_claim(evt.get("event_id"), "dingtalk"):
        return {"ok": True, "duplicate": True}

    text = evt.get("text") or ""
    if not text or text in ("帮助", "help", "/help"):
        greeting = (bot.get("greeting") or "您好！@我并输入问题即可查询企业知识库，回答会附带可核查来源。").strip()
        reply = adapters.dingtalk_build_markdown(greeting, [], show_sources=False, title=bot["name"])
    else:
        res = await _run_rag_answer(bot, text, sender_id=evt.get("sender_id") or "unknown")
        reply = adapters.dingtalk_build_markdown(
            res["answer"], res["sources"],
            show_sources=bool(bot.get("show_sources")),
            title=bot["name"],
        )

    session_webhook = evt.get("session_webhook") or ""
    if session_webhook:
        background.add_task(_dingtalk_send_reply, session_webhook, reply)
    return reply


# ---------- 管理接口（Admin CRUD & 在线测试） ----------

@admin_router.get("")
def list_bots(user: dict = Depends(auth.require_admin)):
    rows = db.query("SELECT * FROM im_bots ORDER BY created_at DESC")
    return {"bots": [_public_bot(r) for r in rows]}


@admin_router.post("")
def create_bot(body: ImBotCreate, user: dict = Depends(auth.require_admin)):
    name = (body.name or "").strip()
    if not name:
        raise HTTPException(400, "请填写机器人名称")
    provider = (body.provider or "").strip().lower()
    if provider not in VALID_PROVIDERS:
        raise HTTPException(400, "provider 仅支持 feishu / dingtalk")
    kb_ids = _validate_kbs(body.kbIds)
    rate_limit = min(600, max(1, int(body.rateLimit or 60)))
    clean_creds = {str(k): str(v).strip() for k, v in (body.credentials or {}).items() if str(v or "").strip()}
    now = db.now_iso()
    bid = db.uid("bot")
    db.execute(
        """INSERT INTO im_bots
           (id, name, provider, kb_ids, credentials_enc, enabled, rate_limit, greeting, show_sources,
            use_count, created_by, created_at, updated_at)
           VALUES (?,?,?,?,?,?,?,?,?,0,?,?,?)""",
        (bid, name, provider, db.json_dump(kb_ids), crypto.encrypt_credentials(clean_creds),
         1 if body.enabled else 0, rate_limit, (body.greeting or "")[:500],
         1 if body.showSources else 0, user["id"], now, now),
    )
    _audit("im_bot_created", user, f"{provider}:{name} ({bid})")
    return {"bot": _public_bot(db.query_one("SELECT * FROM im_bots WHERE id = ?", (bid,)))}


@admin_router.patch("/{bot_id}")
def update_bot(bot_id: str, body: ImBotPatch, user: dict = Depends(auth.require_admin)):
    row = db.query_one("SELECT * FROM im_bots WHERE id = ?", (bot_id,))
    if not row:
        raise HTTPException(404, "机器人不存在")
    fields, params = [], []
    if body.name is not None:
        if not body.name.strip():
            raise HTTPException(400, "名称不能为空")
        fields.append("name = ?"); params.append(body.name.strip())
    if body.kbIds is not None:
        fields.append("kb_ids = ?"); params.append(db.json_dump(_validate_kbs(body.kbIds)))
    if body.credentials is not None:
        existing = crypto.decrypt_credentials(row.get("credentials_enc") or "")
        for k, v in body.credentials.items():
            sv = str(v or "").strip()
            if sv:
                existing[str(k)] = sv
        fields.append("credentials_enc = ?"); params.append(crypto.encrypt_credentials(existing))
    if body.enabled is not None:
        fields.append("enabled = ?"); params.append(1 if body.enabled else 0)
    if body.rateLimit is not None:
        fields.append("rate_limit = ?"); params.append(min(600, max(1, int(body.rateLimit))))
    if body.greeting is not None:
        fields.append("greeting = ?"); params.append(body.greeting[:500])
    if body.showSources is not None:
        fields.append("show_sources = ?"); params.append(1 if body.showSources else 0)
    if fields:
        fields.append("updated_at = ?"); params.append(db.now_iso()); params.append(bot_id)
        db.execute(f"UPDATE im_bots SET {', '.join(fields)} WHERE id = ?", params)
        _audit("im_bot_updated", user, f"{row['provider']}:{row['name']} ({bot_id})")
    return {"bot": _public_bot(db.query_one("SELECT * FROM im_bots WHERE id = ?", (bot_id,)))}


@admin_router.delete("/{bot_id}")
def delete_bot(bot_id: str, user: dict = Depends(auth.require_admin)):
    row = db.query_one("SELECT * FROM im_bots WHERE id = ?", (bot_id,))
    if not row:
        raise HTTPException(404, "机器人不存在")
    db.execute("DELETE FROM im_bots WHERE id = ?", (bot_id,))
    _audit("im_bot_deleted", user, f"{row['provider']}:{row['name']} ({bot_id})")
    return {"ok": True}


@admin_router.post("/{bot_id}/test")
async def test_bot(bot_id: str, body: ImBotTestRequest, user: dict = Depends(auth.require_admin)):
    """管理员模拟测试机器人问答并预览飞书卡片 / 钉钉 Markdown 报文。"""
    row = db.query_one("SELECT * FROM im_bots WHERE id = ?", (bot_id,))
    if not row:
        raise HTTPException(404, "机器人不存在")
    q = (body.message or "").strip()
    if not q:
        raise HTTPException(400, "请输入测试问题")
    res = await _run_rag_answer(row, q, sender_id=f"admin:{user['username']}", record_log=False)
    if row["provider"] == "feishu":
        card = adapters.feishu_build_card(
            res["answer"], res["sources"],
            show_sources=bool(row.get("show_sources")),
            title=row["name"],
            insufficient=res["insufficient"],
        )
    else:
        card = adapters.dingtalk_build_markdown(
            res["answer"], res["sources"],
            show_sources=bool(row.get("show_sources")),
            title=row["name"],
        )
    return {**res, "provider": row["provider"], "payload": card}
