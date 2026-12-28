import asyncio
import logging
import re
import time
from functools import partial
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from .. import agent, auth, config, db, ingest, llm, ratelimit, research, services

logger = logging.getLogger("ragagent.chat")
router = APIRouter(prefix="/api", tags=["chat"])


class ChatRequest(BaseModel):
    sessionId: Optional[str] = None
    message: str
    topK: Optional[int] = None   # None = 跟随 per-KB 检索配置（G-04）
    mode: Optional[str] = None
    docIds: list[str] = Field(default_factory=list)
    kbIds: list[str] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)
    useMemory: bool = True


class SessionCreate(BaseModel):
    title: str = "新的对话"
    kbIds: list[str] = Field(default_factory=list)


class SessionPatch(BaseModel):
    title: Optional[str] = None
    kbIds: Optional[list[str]] = None


class FeedbackRequest(BaseModel):
    rating: int
    reason: str = ""


def _session_owned(session_id: str, user: dict):
    s = db.query_one("SELECT * FROM sessions WHERE id = ?", (session_id,))
    if not s:
        raise HTTPException(404, "会话不存在")
    if s.get("user_id") != user["id"]:
        raise HTTPException(403, "无权访问该会话")
    return s


def _scope_kbs(user: dict, requested: Optional[list[str]], session=None):
    allowed = auth.allowed_kb_ids(user)
    allowed_set = set(allowed)
    req = [k for k in (requested or []) if k]
    if requested:
        invalid = [k for k in req if k not in allowed_set]
        if invalid:
            raise HTTPException(403, "无权访问部分知识库")
    if not req and session:
        req = [k for k in (db.json_load(session.get("kb_ids"), []) or []) if k in allowed_set]
    scope = req if req else allowed
    if not scope:
        raise HTTPException(403, "当前账号没有可访问的知识库")
    return scope


def _cited_numbers(answer: str, total: int):
    nums = []
    for m in re.finditer(r"\[(\d+)\]", answer or ""):
        n = int(m.group(1))
        if 1 <= n <= total and n not in nums:
            nums.append(n)
    return sorted(nums)


def _sanitize_citations(answer: str, total: int):
    """Drop citation markers that point outside the injected sources (shared with research)."""
    return agent.sanitize_citations(answer, total)


@router.get("/sessions")
def sessions_list(q: str = "", page: int = 1, pageSize: int = 50,
                  user: dict = Depends(auth.get_current_user)):
    page = max(1, page)
    pageSize = min(200, max(1, pageSize))
    where = ["s.user_id = ?"]
    params = [user["id"]]
    if q.strip():
        where.append("s.title LIKE ?")
        params.append("%" + q.strip() + "%")
    clause = " AND ".join(where)
    total = db.query_one("SELECT COUNT(*) AS n FROM sessions s WHERE " + clause, params)["n"]
    rows = db.query(
        """SELECT s.*,
                  (SELECT content FROM messages m WHERE m.session_id = s.id ORDER BY m.created_at DESC LIMIT 1) AS last_message,
                  (SELECT content FROM messages m WHERE m.session_id = s.id AND m.role='user' ORDER BY created_at ASC LIMIT 1) AS first_question
           FROM sessions s WHERE """ + clause + " ORDER BY s.updated_at DESC LIMIT ? OFFSET ?",
        params + [pageSize, (page - 1) * pageSize],
    )
    for r in rows:
        r["kb_ids"] = db.json_load(r.get("kb_ids"), []) or []
    return {"sessions": rows, "total": total, "page": page, "pageSize": pageSize,
            "hasMore": page * pageSize < total}


@router.post("/sessions")
def session_create(body: SessionCreate, user: dict = Depends(auth.get_current_user)):
    scope = _scope_kbs(user, body.kbIds)
    sid = agent.create_session(body.title, user_id=user["id"], kb_ids=scope)
    return {"session": services.load_session(sid)}


@router.get("/sessions/{session_id}")
def session_detail(session_id: str, user: dict = Depends(auth.get_current_user)):
    _session_owned(session_id, user)
    return {"session": services.load_session(session_id)}


@router.patch("/sessions/{session_id}")
def session_patch(session_id: str, body: SessionPatch, user: dict = Depends(auth.get_current_user)):
    _session_owned(session_id, user)
    fields, params = [], []
    if body.title is not None:
        fields.append("title = ?"); params.append((body.title or "未命名会话")[:60])
    if body.kbIds is not None:
        scope = _scope_kbs(user, body.kbIds)
        fields.append("kb_ids = ?"); params.append(db.json_dump(scope))
    if fields:
        fields.append("updated_at = ?"); params.append(db.now_iso()); params.append(session_id)
        db.execute(f"UPDATE sessions SET {', '.join(fields)} WHERE id = ?", params)
    return {"session": services.load_session(session_id)}


@router.delete("/sessions/{session_id}")
def session_delete(session_id: str, user: dict = Depends(auth.get_current_user)):
    _session_owned(session_id, user)
    db.execute("DELETE FROM sessions WHERE id = ?", (session_id,))
    return {"ok": True}


@router.post("/chat")
async def chat(request: Request, body: ChatRequest, user: dict = Depends(auth.get_current_user)):
    message = (body.message or "").strip()
    if not message:
        raise HTTPException(400, "消息不能为空")
    if len(message) > 4000:
        raise HTTPException(400, "问题过长（上限 4000 字）")
    ratelimit.check(f"chat:{user['id']}", ratelimit.CHAT_RATE, ratelimit.CHAT_WINDOW, "提问")
    chat_started = time.perf_counter()
    session = None
    if body.sessionId:
        session = _session_owned(body.sessionId, user)
    scope_kb_ids = _scope_kbs(user, body.kbIds, session=session)
    if session:
        sid = session["id"]
        if body.kbIds:
            db.execute("UPDATE sessions SET kb_ids=?, updated_at=? WHERE id=?", (db.json_dump(scope_kb_ids), db.now_iso(), sid))
    else:
        sid = agent.create_session(message[:40], user_id=user["id"], kb_ids=scope_kb_ids)

    top_k = min(12, body.topK) if body.topK else None
    mode = body.mode if body.mode in ("hybrid", "vector", "bm25") else None
    prepared = await run_in_threadpool(partial(
        agent.prepare_answer, message, session_id=sid, top_k=top_k, mode=mode,
        doc_ids=body.docIds or [], use_memory=body.useMemory, kb_ids=scope_kb_ids, tags=body.tags or None,
    ))
    prepared["sessionId"] = sid
    headers = {"Cache-Control": "no-cache, no-transform", "Connection": "keep-alive", "X-Accel-Buffering": "no"}
    return StreamingResponse(
        _answer_events(request, prepared, sid, message, user, scope_kb_ids, chat_started),
        media_type="text/event-stream", headers=headers,
    )


async def _answer_events(request, prepared, sid, message, user, scope_kb_ids, chat_started, existing_message_id=None):
    """chat 与 regenerate 共用的 SSE 生成器（R-20/R-21）。"""
    disconnected = False
    persisted = False
    answer_text = ""
    generator = prepared.get("generator", "extractive")
    usage = dict(prepared.get("usage") or {})
    trace = list(prepared.get("trace") or [])
    sources = list(prepared.get("sources") or [])

    async def finish(final_answer, gen, use):
        nonlocal persisted
        if persisted:
            return None
        persisted = True
        total_ms = int((time.perf_counter() - chat_started) * 1000)
        meta = dict(prepared)
        meta["trace"] = trace
        meta["sources"] = sources
        meta["retrievalMs"] = prepared.get("latencyMs", 0)
        meta["latencyMs"] = total_ms
        if existing_message_id:
            turn = await run_in_threadpool(
                partial(_persist_regenerated, existing_message_id, sid, final_answer, meta, gen, use)
            )
        else:
            turn = await run_in_threadpool(
                partial(agent.persist_turn, sid, message, meta, answer=final_answer, generator=gen,
                        usage_override=use, user_id=user["id"], kb_ids=scope_kb_ids)
            )
        return turn

    try:
        yield services.sse("session", {"sessionId": sid})
        for item in trace:
            if await request.is_disconnected():
                disconnected = True
                break
            yield services.sse("trace", item)
        if not disconnected:
            yield services.sse("sources", {
                "sources": sources,
                "confidence": prepared.get("confidence", 0.0),
                "rewrittenQuery": prepared.get("rewrittenQuery"),
                "intent": prepared.get("intent"),
                "terms": (prepared.get("searchResult") or {}).get("terms", []),
                "kbConfig": prepared.get("kbConfig"),
            })

        if not disconnected and prepared.get("use_llm") and prepared.get("llm_messages"):
            usage_sink = {}
            llm_text = ""
            try:
                async for chunk in llm.stream_answer(prepared["llm_messages"], usage_sink):
                    if await request.is_disconnected():
                        disconnected = True
                        break
                    llm_text += chunk
                    answer_text += chunk
                    yield services.sse("delta", {"text": chunk})
                if llm_text.strip():
                    generator = "llm"
                    usage = {
                        "promptTokens": usage_sink.get("prompt_tokens") or prepared.get("usage", {}).get("promptTokens", 0),
                        "completionTokens": usage_sink.get("completion_tokens") or len(llm_text) // 2,
                        "totalTokens": usage_sink.get("total_tokens") or 0,
                    }
                    if not usage["totalTokens"]:
                        usage["totalTokens"] = usage["promptTokens"] + usage["completionTokens"]
                    answer_text, invalid_refs = _sanitize_citations(answer_text, len(sources))
                    if invalid_refs:
                        trace.append({
                            "kind": "stage", "id": "citation_guard", "label": "引用校验", "status": "done", "ms": 0,
                            "detail": f"已移除无效引用编号 {invalid_refs}",
                        })
                else:
                    raise RuntimeError("LLM returned empty response")
            except Exception as exc:
                if not llm_text:
                    fallback_answer, fallback_sources, fallback_conf = agent.compose_fallback_from_prepared(prepared)
                    sources = fallback_sources
                    prepared["sources"] = fallback_sources
                    prepared["confidence"] = fallback_conf
                    fallback_item = {
                        "kind": "stage", "id": "fallback", "label": "LLM 暂不可用，已切换本地抽取回答",
                        "status": "done", "ms": 0, "detail": str(exc)[:160],
                    }
                    trace.append(fallback_item)
                    if not disconnected:
                        yield services.sse("trace", fallback_item)
                        yield services.sse("sources", {
                            "sources": sources, "confidence": fallback_conf,
                            "rewrittenQuery": prepared.get("rewrittenQuery"), "intent": prepared.get("intent"),
                        })
                    fallback = fallback_answer or ""
                    for i in range(0, len(fallback), 24):
                        if await request.is_disconnected():
                            disconnected = True
                            break
                        piece = fallback[i:i + 24]
                        answer_text += piece
                        yield services.sse("delta", {"text": piece})
                    generator = "extractive"
                    usage = dict(prepared.get("usage") or {})
                else:
                    generator = "llm"
                    note = "\n\n> LLM 流式生成中断，已保留已生成内容。"
                    answer_text += note
                    yield services.sse("delta", {"text": note})
                    yield services.sse("error", {"error": "流式生成中断，已保留已生成内容", "partial": True})
        elif not disconnected:
            fallback = prepared.get("answer") or ""
            for i in range(0, len(fallback), 24):
                if await request.is_disconnected():
                    disconnected = True
                    break
                piece = fallback[i:i + 24]
                answer_text += piece
                yield services.sse("delta", {"text": piece})
            generator = prepared.get("generator", "extractive")  # 保留 qa_direct 等本地生成器标记（G-09）
            usage = dict(prepared.get("usage") or {})

        if disconnected:
            partial_text = answer_text + ("> 已停止生成。" if not answer_text else "\n\n> 已停止生成。")
            await finish(partial_text, generator, usage)
            return

        suggestions = []
        if config.CHAT_SUGGESTIONS and generator == "llm" and sources and answer_text.strip():
            try:
                suggestions = await llm.suggest_followups(message, answer_text, sources)
            except Exception as exc:
                logger.warning("follow-up suggestions failed: %s", exc)
            if suggestions:
                prepared["suggestions"] = suggestions
                yield services.sse("suggestions", {"suggestions": suggestions})

        turn = await finish(answer_text or prepared.get("answer") or "", generator, usage)
        if not turn:
            return
        total_ms = int((time.perf_counter() - chat_started) * 1000)
        yield services.sse("done", {
            "sessionId": sid,
            "messageId": turn["messageId"],
            "usage": usage,
            "latencyMs": total_ms,
            "retrievalMs": prepared.get("latencyMs", 0),
            "confidence": prepared.get("confidence", 0.0),
            "sources": sources,
            "trace": trace,
            "generator": generator,
            "model": llm.llm_model() if generator == "llm" else None,
            "answer": answer_text,
            "citedNumbers": _cited_numbers(answer_text, len(sources)),
            "suggestions": suggestions,
            "highlightTerms": (prepared.get("searchResult") or {}).get("terms", []),
            "kbConfig": prepared.get("kbConfig"),
        })
    except Exception:
        logger.exception("chat stream failed")
        if not persisted:
            stub = answer_text or prepared.get("answer") or ""
            stub = (stub + "\n\n> 生成中断：服务异常。") if stub else "> 生成失败：服务异常，请稍后重试。"
            await finish(stub, generator, usage)
        yield services.sse("error", {"error": "回答生成中断，请稍后重试"})
        return
    except asyncio.CancelledError:
        if not persisted:
            partial_text = answer_text + ("> 已停止生成。" if not answer_text else "\n\n> 已停止生成。")
            await finish(partial_text, generator, usage)
        raise



def _persist_regenerated(message_id, session_id, answer, meta, generator, usage):
    meta = dict(meta)
    meta["generator"] = generator
    meta["model"] = llm.llm_model() if generator == "llm" else None
    meta["regenerated"] = True
    meta["usage"] = usage
    meta["citedNumbers"] = _cited_numbers(answer or "", len(meta.get("sources") or []))
    db.execute("UPDATE messages SET content=?, meta=? WHERE id=?", (answer, db.json_dump(meta), message_id))
    db.execute("UPDATE sessions SET summary=?, updated_at=? WHERE id=?",
               (re.sub(r"[#>*\n\-]", " ", answer or "")[:90], db.now_iso(), session_id))
    return {"sessionId": session_id, "messageId": message_id}




@router.post("/messages/{message_id}/feedback")
def message_feedback(message_id: str, body: FeedbackRequest, user: dict = Depends(auth.get_current_user)):
    if body.rating not in (1, -1):
        raise HTTPException(400, "rating 仅支持 1 或 -1")
    msg = db.query_one("SELECT * FROM messages WHERE id = ?", (message_id,))
    if not msg:
        raise HTTPException(404, "消息不存在")
    session = _session_owned(msg["session_id"], user)
    now = db.now_iso()
    db.execute(
        """INSERT INTO message_feedback (id, message_id, session_id, user_id, rating, reason, created_at)
           VALUES (?,?,?,?,?,?,?)
           ON CONFLICT(message_id, user_id) DO UPDATE SET rating=excluded.rating, reason=excluded.reason, created_at=excluded.created_at""",
        (db.uid("fbk"), message_id, session["id"], user["id"], body.rating, (body.reason or "")[:500], now),
    )
    prev_q = db.query_one(
        "SELECT content FROM messages WHERE session_id=? AND role='user' AND created_at <= ? ORDER BY created_at DESC LIMIT 1",
        (session["id"], msg["created_at"]),
    )
    log = db.query_one("SELECT id FROM query_logs WHERE message_id=?", (message_id,))
    if not log and prev_q:
        log = db.query_one(
            "SELECT id FROM query_logs WHERE session_id=? AND question=? ORDER BY created_at DESC LIMIT 1",
            (session["id"], prev_q["content"]),
        )
    if log:
        db.execute("UPDATE query_logs SET feedback=? WHERE id=?", (body.rating, log["id"]))
    return {"ok": True, "feedback": {"rating": body.rating, "reason": body.reason or ""}}


@router.post("/messages/{message_id}/regenerate")
async def regenerate(message_id: str, request: Request, user: dict = Depends(auth.get_current_user)):
    regen_started = time.perf_counter()
    msg = db.query_one("SELECT * FROM messages WHERE id = ?", (message_id,))
    if not msg:
        raise HTTPException(404, "消息不存在")
    session = _session_owned(msg["session_id"], user)
    if msg["role"] != "assistant":
        raise HTTPException(400, "只能重新生成助手回答")
    if (db.json_load(msg.get("meta"), {}) or {}).get("research"):
        raise HTTPException(400, "深度研究回答不支持普通重新生成，请使用深度研究模式重新提问")
    prev_q = db.query_one(
        "SELECT content FROM messages WHERE session_id=? AND role='user' AND created_at <= ? ORDER BY created_at DESC LIMIT 1",
        (session["id"], msg["created_at"]),
    )
    if not prev_q:
        raise HTTPException(400, "找不到对应的用户问题")
    scope = _scope_kbs(user, None, session=session)
    # 重新生成必须沿用该会话知识库的检索配置（topK / mode / minScore / qaDirectReply），
    # 不能硬编码 top_k=8, mode="hybrid" 绕过 KB 配置（P1-1）。
    prepared = await run_in_threadpool(partial(
        agent.prepare_answer, prev_q["content"], session_id=session["id"], top_k=None,
        mode=None, doc_ids=[], use_memory=True, kb_ids=scope,
    ))
    prepared["sessionId"] = session["id"]
    headers = {"Cache-Control": "no-cache, no-transform", "Connection": "keep-alive", "X-Accel-Buffering": "no"}
    return StreamingResponse(
        _answer_events(request, prepared, session["id"], prev_q["content"], user, scope, regen_started,
                       existing_message_id=message_id),
        media_type="text/event-stream", headers=headers,
    )


class ResearchRequest(ChatRequest):
    maxRounds: Optional[int] = None


@router.post("/research")
async def research_chat(request: Request, body: ResearchRequest, user: dict = Depends(auth.get_current_user)):
    """DeepResearch / Agentic RAG：多轮自主检索 + 报告级回答（G-11）。"""
    if not config.RESEARCH_ENABLED:
        raise HTTPException(403, "深度研究功能未启用")
    message = (body.message or "").strip()
    if not message:
        raise HTTPException(400, "消息不能为空")
    if len(message) > 4000:
        raise HTTPException(400, "问题过长（上限 4000 字）")
    ratelimit.check(f"research:{user['id']}", ratelimit.RESEARCH_RATE, ratelimit.RESEARCH_WINDOW, "深度研究")
    started = time.perf_counter()
    session = None
    if body.sessionId:
        session = _session_owned(body.sessionId, user)
    scope_kb_ids = _scope_kbs(user, body.kbIds, session=session)
    if session:
        sid = session["id"]
        if body.kbIds:
            db.execute("UPDATE sessions SET kb_ids=?, updated_at=? WHERE id=?", (db.json_dump(scope_kb_ids), db.now_iso(), sid))
    else:
        sid = agent.create_session(message[:40], user_id=user["id"], kb_ids=scope_kb_ids)
    top_k = min(12, body.topK) if body.topK else None
    mode = body.mode if body.mode in ("hybrid", "vector", "bm25") else None
    gen = research.run_research(
        message, session_id=sid, kb_ids=scope_kb_ids, doc_ids=body.docIds or [],
        top_k=top_k, mode=mode, use_memory=body.useMemory, max_rounds=body.maxRounds, tags=body.tags or None,
    )
    headers = {"Cache-Control": "no-cache, no-transform", "Connection": "keep-alive", "X-Accel-Buffering": "no"}
    return StreamingResponse(
        _research_events(request, gen, sid, message, user, scope_kb_ids, started),
        media_type="text/event-stream", headers=headers,
    )


async def _research_events(request, gen, sid, message, user, scope_kb_ids, started):
    """研究模式 SSE：转发研究阶段事件，结束后统一落库（含研究过程，可回放）。"""
    disconnected = False
    persisted = False
    answer_text = ""
    prepared: dict = {}
    sources: list = []
    trace: list = []
    generator = "extractive"
    usage: dict = {}
    partial_research: dict = {"version": 1, "subQuestions": [], "rounds": [], "reflections": [], "partial": True}

    async def finish(final_answer, gen_name, use):
        nonlocal persisted
        if persisted:
            return None
        persisted = True
        if not prepared.get("research"):
            partial_research["stats"] = {
                "rounds": len(partial_research["rounds"]),
                "queries": sum(len(r.get("queries", [])) for r in partial_research["rounds"]),
                "covered": sum(1 for q in partial_research["subQuestions"] if q.get("status") == "covered"),
                "total": len(partial_research["subQuestions"]),
            }
            prepared["research"] = partial_research
        total_ms = int((time.perf_counter() - started) * 1000)
        meta = dict(prepared)
        meta["trace"] = trace
        meta["sources"] = sources
        meta["retrievalMs"] = prepared.get("latencyMs", 0)
        meta["latencyMs"] = total_ms
        return await run_in_threadpool(partial(
            agent.persist_turn, sid, message, meta, answer=final_answer, generator=gen_name,
            usage_override=use, user_id=user["id"], kb_ids=scope_kb_ids))

    try:
        yield services.sse("session", {"sessionId": sid})
        async for ev, data in gen:
            if await request.is_disconnected():
                disconnected = True
                break
            if ev == "delta":
                answer_text += data.get("text", "")
            elif ev == "trace":
                trace.append(data)
            elif ev == "sources":
                sources = data.get("sources") or []
            elif ev == "research_plan":
                partial_research["subQuestions"] = data.get("subQuestions") or []
                partial_research["planner"] = data.get("planner")
            elif ev == "research_round":
                partial_research["rounds"].append(data)
            elif ev == "research_reflection":
                partial_research["reflections"].append(data)
            elif ev == "prepared":
                prepared = data
                sources = data.get("sources") or sources
                trace = data.get("trace") or trace
                generator = data.get("generator", "extractive")
                usage = data.get("usage") or {}
                final_answer = data.get("answer") or answer_text
                turn = await finish(final_answer, generator, usage)
                yield services.sse("done", {
                    "sessionId": sid,
                    "messageId": turn["messageId"],
                    "usage": usage,
                    "latencyMs": int((time.perf_counter() - started) * 1000),
                    "retrievalMs": prepared.get("latencyMs", 0),
                    "confidence": data.get("confidence", 0.0),
                    "sources": sources,
                    "trace": trace,
                    "generator": generator,
                    "model": llm.llm_model() if generator == "llm" else None,
                    "answer": final_answer,
                    "citedNumbers": _cited_numbers(final_answer, len(sources)),
                    "research": data.get("research"),
                })
                return
            yield services.sse(ev, data)
        if disconnected and not persisted:
            stub = (answer_text + "\n\n> 已停止生成。") if answer_text else "> 已停止生成。"
            await finish(stub, generator, usage)
    except asyncio.CancelledError:
        if not persisted:
            stub = (answer_text + "\n\n> 已停止生成。") if answer_text else "> 已停止生成。"
            await finish(stub, generator, usage)
        raise
    except Exception:
        logger.exception("research stream failed")
        if not persisted:
            stub = (answer_text + "\n\n> 生成中断：服务异常。") if answer_text else "> 生成失败：服务异常，请稍后重试。"
            await finish(stub, generator, usage)
        yield services.sse("error", {"error": "深度研究中断，请稍后重试"})
    finally:
        await gen.aclose()


class CorrectionRequest(BaseModel):
    correctedAnswer: str
    addToKb: bool = False
    kbId: Optional[str] = None


@router.post("/messages/{message_id}/correction")
def correct_message(message_id: str, body: CorrectionRequest, user: dict = Depends(auth.require_admin)):
    """赞踩纠正回流（G-04）：管理员修正回答，可选同时沉淀为 QA 知识。"""
    msg = db.query_one("SELECT * FROM messages WHERE id = ?", (message_id,))
    if not msg or msg["role"] != "assistant":
        raise HTTPException(404, "助手消息不存在")
    answer = (body.correctedAnswer or "").strip()
    if not (2 <= len(answer) <= 8000):
        raise HTTPException(400, "纠正回答长度 2~8000 字")
    prev_q = db.query_one(
        "SELECT content FROM messages WHERE session_id=? AND role='user' AND created_at <= ? ORDER BY created_at DESC LIMIT 1",
        (msg["session_id"], msg["created_at"]),
    )
    question = (prev_q or {}).get("content") or ""
    session = db.query_one("SELECT * FROM sessions WHERE id = ?", (msg["session_id"],)) or {}
    kb_id = body.kbId
    if not kb_id:
        sess_kbs = db.json_load(session.get("kb_ids"), []) or []
        kb_id = sess_kbs[0] if sess_kbs else "kb_default"
    if not db.query_one("SELECT id FROM knowledge_bases WHERE id = ?", (kb_id,)):
        raise HTTPException(400, "目标知识库不存在")
    chunk_id = None
    if body.addToKb:
        if not question:
            raise HTTPException(400, "找不到对应问题，无法沉淀为 QA 知识")
        try:
            chunk_id = ingest.append_qa_chunk(kb_id, question, answer)
        except ValueError as exc:
            raise HTTPException(400, str(exc))
    cid = db.uid("cor")
    db.execute(
        """INSERT INTO answer_corrections (id, message_id, session_id, kb_id, question, corrected_answer, add_to_kb, chunk_id, created_by, created_at)
           VALUES (?,?,?,?,?,?,?,?,?,?)""",
        (cid, message_id, msg["session_id"], kb_id, question, answer, 1 if body.addToKb else 0, chunk_id, user["id"], db.now_iso()),
    )
    return {"ok": True, "correction": {"id": cid, "messageId": message_id, "kbId": kb_id,
                                       "addToKb": bool(body.addToKb), "chunkId": chunk_id}}


@router.post("/logs/{log_id}/correction")
def correct_log(log_id: str, body: CorrectionRequest, user: dict = Depends(auth.require_admin)):
    """对无 message_id 的问答日志（飞书 / 钉钉 / 开放 API）同样支持纠错与沉淀 QA。"""
    log = db.query_one("SELECT * FROM query_logs WHERE id = ?", (log_id,))
    if not log:
        raise HTTPException(404, "问答日志不存在")
    if log.get("message_id"):
        return correct_message(log["message_id"], body, user)
    answer = (body.correctedAnswer or "").strip()
    if not (2 <= len(answer) <= 8000):
        raise HTTPException(400, "纠正回答长度 2~8000 字")
    question = (log.get("question") or "").strip()
    kb_id = body.kbId
    if not kb_id:
        log_kbs = db.json_load(log.get("kb_ids"), []) or []
        kb_id = log_kbs[0] if log_kbs else "kb_default"
    if not db.query_one("SELECT id FROM knowledge_bases WHERE id = ?", (kb_id,)):
        raise HTTPException(400, "目标知识库不存在")
    chunk_id = None
    if body.addToKb:
        if not question:
            raise HTTPException(400, "找不到对应问题，无法沉淀为 QA 知识")
        try:
            chunk_id = ingest.append_qa_chunk(kb_id, question, answer)
        except ValueError as exc:
            raise HTTPException(400, str(exc))
    synthetic_msg_id = f"log:{log_id}"
    cid = db.uid("cor")
    db.execute(
        """INSERT INTO answer_corrections (id, message_id, session_id, kb_id, question, corrected_answer, add_to_kb, chunk_id, created_by, created_at)
           VALUES (?,?,?,?,?,?,?,?,?,?)""",
        (cid, synthetic_msg_id, log.get("session_id"), kb_id, question, answer, 1 if body.addToKb else 0, chunk_id, user["id"], db.now_iso()),
    )
    return {"ok": True, "correction": {"id": cid, "messageId": synthetic_msg_id, "kbId": kb_id,
                                       "addToKb": bool(body.addToKb), "chunkId": chunk_id}}
