from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from .. import agent, auth, config, db, db_dialect, model_config, readiness, retrieval, services

router = APIRouter(prefix="/api", tags=["admin"])


class RetrievalRequest(BaseModel):
    query: str
    topK: Optional[int] = None   # None = 跟随 per-KB 检索配置（G-04）
    mode: Optional[str] = None
    docIds: list[str] = Field(default_factory=list)
    kbIds: list[str] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)


@router.get("/health")
def health():
    from ..embeddings import get_embedding_provider
    from ..ingest import get_vector_store
    provider = get_embedding_provider()
    store = get_vector_store()
    checks = [
        {"id": "db", "ok": bool(db.query_one("SELECT 1 AS x")), "detail": "PostgreSQL 可读" if db_dialect.is_pg() else "SQLite 可读"},
        {"id": "fts", "ok": db.fts_available(), "detail": "PG tsvector 全文索引" if db_dialect.is_pg() else "FTS5 全文索引"},
        {"id": "vector", "ok": store is not None, "detail": getattr(store, "backend", "unavailable")},
        {"id": "embedding", "ok": not provider.degraded, "detail": provider.signature()},
        {"id": "uploads", "ok": config.STORAGE_BACKEND == "s3" or config.UPLOAD_DIR.exists(), "detail": f"s3://{config.S3_BUCKET}" if config.STORAGE_BACKEND == "s3" else str(config.UPLOAD_DIR)},
    ]
    return {
        "status": "online" if all(c["ok"] for c in checks) else "degraded",
        "time": db.now_iso(),
        "runtime": model_config.runtime_info(),
        "checks": checks,
        "services": services.root_services(),
    }


@router.get("/admin/readiness")
def admin_readiness(user: dict = Depends(auth.require_admin)):
    return readiness.report()


def _logs_where(insufficient: Optional[str] = None, q: str = "", channel: str = "", feedback: str = ""):
    where = ["1=1"]
    params = []
    if insufficient in ("0", "1"):
        where.append("l.insufficient = ?"); params.append(int(insufficient))
    if q and q.strip():
        like = f"%{q.strip()}%"
        where.append("(l.question LIKE ? OR l.answer LIKE ?)")
        params.extend([like, like])
    if channel == "im":
        where.append("l.user_id LIKE 'im:%'")
    elif channel == "api":
        where.append("l.user_id LIKE 'apikey:%'")
    elif channel == "web":
        where.append("COALESCE(l.user_id, '') NOT LIKE 'im:%' AND COALESCE(l.user_id, '') NOT LIKE 'apikey:%'")
    if feedback in ("1", "-1"):
        where.append("l.feedback = ?"); params.append(int(feedback))
    elif feedback == "0":
        where.append("(l.feedback IS NULL OR l.feedback = 0)")
    return " AND ".join(where), params


def _channel_actor_maps():
    bot_names = {}
    key_names = {}
    try:
        for b in db.query("SELECT id, name, provider FROM im_bots"):
            bot_names[b["id"]] = (b.get("provider") or "", b.get("name") or "")
    except Exception:
        pass
    try:
        for k in db.query("SELECT id, name FROM api_keys"):
            key_names[k["id"]] = k.get("name") or ""
    except Exception:
        pass
    return bot_names, key_names


def _describe_actor(user_id: str, user_name: str, username: str, bot_names: dict, key_names: dict):
    uid = user_id or ""
    if uid.startswith("im:"):
        parts = uid.split(":", 3)
        prov = parts[1] if len(parts) > 1 else ""
        bid = parts[2] if len(parts) > 2 else ""
        prov_label = {"feishu": "飞书", "dingtalk": "钉钉"}.get(prov, "IM")
        _, bname = bot_names.get(bid, (prov, ""))
        return "im", f"{prov_label} · {bname}" if bname else f"{prov_label}机器人"
    if uid.startswith("apikey:"):
        kid = uid.split(":", 1)[1]
        kname = key_names.get(kid, "")
        return "api", f"API · {kname}" if kname else "开放 API"
    return "web", user_name or username or "—"


@router.get("/logs/export")
def logs_export(limit: int = 1000, insufficient: Optional[str] = None, q: str = "",
                channel: str = "", feedback: str = "", user: dict = Depends(auth.require_admin)):
    import csv
    import io
    from fastapi.responses import StreamingResponse
    limit = min(10000, max(1, limit))
    clause, params = _logs_where(insufficient=insufficient, q=q, channel=channel, feedback=feedback)
    rows = db.query(
        """SELECT l.created_at, l.user_id, u.username, u.display_name, l.question, l.answer, l.mode, l.latency_ms, l.top_score,
                  l.source_count, l.insufficient, l.feedback, l.research
           FROM query_logs l LEFT JOIN users u ON u.id = l.user_id
           WHERE """ + clause + " ORDER BY l.created_at DESC LIMIT ?",
        params + [limit],
    )
    bot_names, key_names = _channel_actor_maps()
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["时间", "渠道", "用户", "问题", "回答", "模式", "耗时ms", "top分", "来源数", "证据不足", "反馈", "深度研究"])
    for r in rows:
        ch, actor = _describe_actor(r.get("user_id"), r.get("display_name"), r.get("username"), bot_names, key_names)
        w.writerow([r["created_at"], ch, actor, r["question"], r["answer"], r["mode"],
                    r["latency_ms"], r["top_score"], r["source_count"], r["insufficient"], r["feedback"],
                    r["research"] or 0])
    buf.seek(0)
    return StreamingResponse(
        iter([buf.getvalue().encode("utf-8-sig")]),
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=query-logs.csv"},
    )


@router.post("/admin/purge-logs")
def purge_logs(days: int = 0, user: dict = Depends(auth.require_admin)):
    n = db.purge_query_logs(days or config.LOG_RETENTION_DAYS)
    return {"ok": True, "purged": n}


_METRICS = {"requests_total": 0, "requests_5xx": 0, "requests_4xx": 0}


def bump_metrics(status: int):
    _METRICS["requests_total"] += 1
    if status >= 500:
        _METRICS["requests_5xx"] += 1
    elif status >= 400:
        _METRICS["requests_4xx"] += 1


@router.get("/metrics")
def metrics():
    from fastapi.responses import PlainTextResponse
    from ..ingest import get_vector_store
    store = get_vector_store()
    docs = db.query_one("SELECT COUNT(*) AS n FROM documents")["n"]
    chunks = db.query_one("SELECT COUNT(*) AS n FROM chunks")["n"]
    sessions = db.query_one("SELECT COUNT(*) AS n FROM sessions")["n"]
    logs = db.query_one("SELECT COUNT(*) AS n FROM query_logs")["n"]
    queued = db.query_one("SELECT COUNT(*) AS n FROM ingest_jobs WHERE status IN ('queued','running')")["n"]
    lines = [
        "# HELP rag_requests_total Total HTTP requests", "# TYPE rag_requests_total counter",
        f"rag_requests_total {_METRICS['requests_total']}",
        f"rag_requests_4xx_total {_METRICS['requests_4xx']}",
        f"rag_requests_5xx_total {_METRICS['requests_5xx']}",
        "# HELP rag_documents Documents", "# TYPE rag_documents gauge", f"rag_documents {docs}",
        f"rag_chunks {chunks}", f"rag_sessions {sessions}", f"rag_query_logs {logs}",
        f"rag_jobs_active {queued}",
        f"rag_uptime_seconds {int(readiness.report()['uptimeSeconds'])}",
        'rag_vector_backend{backend="' + str(getattr(store, "backend", "none")) + '"} 1',
    ]
    return PlainTextResponse("\n".join(lines) + "\n")


# ---------- SaaS 白标品牌配置 ----------

DEFAULT_BRANDING = {
    "mark": "CK",
    "name": "charl 的知识工作台",
    "adminName": "charl 的知识工作台",
    "adminSub": "企业知识治理与智能问答后台",
    "portalName": "charl 的知识助手",
    "portalSub": "企业知识库 · 智能问答",
    "primaryColor": "#4f5ae8",
}


class BrandingPatch(BaseModel):
    mark: Optional[str] = None
    name: Optional[str] = None
    adminName: Optional[str] = None
    adminSub: Optional[str] = None
    portalName: Optional[str] = None
    portalSub: Optional[str] = None
    primaryColor: Optional[str] = None


def _current_branding() -> dict:
    saved = db.json_load(db.get_meta("branding"), {}) or {}
    return {**DEFAULT_BRANDING, **{k: v for k, v in saved.items() if k in DEFAULT_BRANDING and v}}


@router.get("/branding")
def get_branding():
    """公开读取当前租户品牌配置（用于登录页、门户与后台动态白标）。"""
    return {"branding": _current_branding()}


@router.put("/admin/branding")
def put_branding(body: BrandingPatch, user: dict = Depends(auth.require_admin)):
    import re
    cur = _current_branding()
    limits = {"mark": 4, "name": 32, "adminName": 32, "adminSub": 60, "portalName": 32, "portalSub": 60}
    for k, max_len in limits.items():
        val = getattr(body, k)
        if val is not None:
            s = val.strip()
            if s and len(s) > max_len:
                raise HTTPException(400, f"{k} 长度不能超过 {max_len} 字")
            cur[k] = s or DEFAULT_BRANDING[k]
    if body.primaryColor is not None:
        c = body.primaryColor.strip()
        if not re.fullmatch(r"#[0-9a-fA-F]{6}", c):
            raise HTTPException(400, "主色必须是 6 位十六进制颜色，例如 #4f5ae8")
        cur["primaryColor"] = c.lower()
    db.set_meta("branding", db.json_dump(cur))
    try:
        db.execute(
            "INSERT INTO auth_audit (id, user_id, username, event, ip, detail, created_at) VALUES (?,?,?,?,?,?,?)",
            (db.uid("aud"), user.get("id"), user.get("username"), "branding_updated", "",
             f"{cur['name']} ({cur['primaryColor']})", db.now_iso()),
        )
    except Exception:
        pass
    return {"branding": cur}


@router.get("/stats")
def stats(user: dict = Depends(auth.require_admin)):
    return services.compute_stats()


@router.post("/retrieval")
def retrieval_search(body: RetrievalRequest, user: dict = Depends(auth.require_admin)):
    if not (body.query or "").strip():
        raise HTTPException(400, "请输入检索问题")
    from ..ingest import get_vector_store
    store = get_vector_store()
    res = retrieval.search(
        body.query, top_k=min(30, body.topK) if body.topK else None, mode=body.mode or None,
        doc_ids=body.docIds or None, kb_ids=body.kbIds or None, vector_store=store, tags=body.tags or None,
    )
    intent = agent.detect_intent(body.query)
    # 证据门控诊断（P1-2）：解释「为什么拒答 / 为什么放行」，便于管理员在检索调试页定位
    try:
        selection = agent._select_evidence(res, body.query, intent, int(res.get("topK") or 8))
        evidence_gate = selection.get("diagnostics") or {
            "sufficient": bool(selection.get("sufficient")), "keyTerms": [], "matchedKeyTerms": [],
            "reason": "通过" if selection.get("sufficient") else "证据不足",
        }
    except Exception:
        evidence_gate = None
    return {**res, "intent": intent, "evidenceGate": evidence_gate}


@router.get("/logs")
def logs(limit: int = 50, page: int = 1, pageSize: int = 0, insufficient: Optional[str] = None,
         q: str = "", channel: str = "", feedback: str = "", user: dict = Depends(auth.require_admin)):
    size = min(200, max(1, pageSize or limit))
    page = max(1, page)
    offset = (page - 1) * size if pageSize else 0
    clause, params = _logs_where(insufficient=insufficient, q=q, channel=channel, feedback=feedback)
    total = db.query_one("SELECT COUNT(*) AS n FROM query_logs l WHERE " + clause, params)["n"]
    rows = db.query(
        """SELECT l.*, s.title AS session_title, u.display_name AS user_name, u.username,
                  (SELECT corrected_answer FROM answer_corrections ac
                    WHERE ac.message_id = COALESCE(NULLIF(l.message_id, ''), 'log:' || l.id)
                    ORDER BY ac.created_at DESC LIMIT 1) AS corrected_answer,
                  (SELECT chunk_id FROM answer_corrections ac
                    WHERE ac.message_id = COALESCE(NULLIF(l.message_id, ''), 'log:' || l.id)
                    ORDER BY ac.created_at DESC LIMIT 1) AS correction_chunk_id
           FROM query_logs l
           LEFT JOIN sessions s ON s.id = l.session_id
           LEFT JOIN users u ON u.id = l.user_id
           WHERE """ + clause + " ORDER BY l.created_at DESC LIMIT ? OFFSET ?",
        params + [size, offset],
    )
    bot_names, key_names = _channel_actor_maps()
    for r in rows:
        ch, actor = _describe_actor(r.get("user_id"), r.get("user_name"), r.get("username"), bot_names, key_names)
        r["channel"] = ch
        r["actor_label"] = actor
    return {"logs": rows, "total": total, "page": page, "pageSize": size}


@router.get("/events")
def events(user: dict = Depends(auth.require_admin)):
    rows = db.query(
        """SELECT e.*, d.name AS doc_name FROM ingest_events e
           LEFT JOIN documents d ON d.id = e.doc_id ORDER BY e.created_at DESC LIMIT 80"""
    )
    return {"events": rows}


@router.post("/admin/rebuild-fts")
def rebuild_fts(user: dict = Depends(auth.require_admin)):
    db.rebuild_fts()
    ok = db.fts_available()
    return {"ok": ok, "ftsAvailable": ok}


@router.get("/admin/audit")
def admin_audit(event: str = "", page: int = 1, pageSize: int = 50,
                user: dict = Depends(auth.require_admin)):
    """登录/改密等安全审计（G-08）。"""
    page = max(1, page)
    pageSize = min(200, max(1, pageSize))
    where, params = ["1=1"], []
    if event:
        where.append("event = ?"); params.append(event)
    clause = " AND ".join(where)
    total = db.query_one("SELECT COUNT(*) AS n FROM auth_audit WHERE " + clause, params)["n"]
    rows = db.query(
        "SELECT * FROM auth_audit WHERE " + clause + " ORDER BY created_at DESC LIMIT ? OFFSET ?",
        params + [pageSize, (page - 1) * pageSize],
    )
    events = [r["event"] for r in db.query("SELECT DISTINCT event FROM auth_audit ORDER BY event")]
    return {"audit": rows, "total": total, "page": page, "pageSize": pageSize, "events": events}


@router.get("/admin/usage")
def admin_usage(days: int = 30, user: dict = Depends(auth.require_admin)):
    """用量看板（G-08）：按日问题量/拒答率/token/估算成本 + 按用户聚合。"""
    from datetime import datetime, timedelta, timezone
    days = min(90, max(1, days))
    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    day_col = db_dialect.day_expr("created_at")
    tok_expr = db_dialect.json_int_expr("meta", ("usage", "totalTokens"))
    tok_expr_m = db_dialect.json_int_expr("m.meta", ("usage", "totalTokens"))
    daily_logs = db.query(
        f"""SELECT {day_col} AS d, COUNT(*) AS n, SUM(insufficient) AS refused,
                  ROUND(AVG(latency_ms)) AS avg_ms
           FROM query_logs WHERE created_at >= ? GROUP BY d ORDER BY d""", (cutoff,),
    )
    daily_tokens = db.query(
        f"""SELECT {day_col} AS d,
                  SUM({tok_expr}) AS tokens
           FROM messages WHERE role = 'assistant' AND created_at >= ? GROUP BY d""", (cutoff,),
    )
    tok_by_day = {r["d"]: int(r["tokens"] or 0) for r in daily_tokens}
    daily = []
    for r in daily_logs:
        n = int(r["n"] or 0)
        refused = int(r["refused"] or 0)
        daily.append({"date": r["d"], "questions": n, "refused": refused,
                      "refusalRate": round(refused / n, 4) if n else 0,
                      "avgMs": int(r["avg_ms"] or 0), "tokens": tok_by_day.get(r["d"], 0)})
    users = db.query(
        """SELECT l.user_id, u.username, u.display_name, COUNT(*) AS n, SUM(l.insufficient) AS refused
           FROM query_logs l
           LEFT JOIN users u ON u.id = l.user_id
           WHERE l.created_at >= ? GROUP BY l.user_id ORDER BY n DESC LIMIT 20""", (cutoff,),
    )
    # token 按会话归属聚合（开放 API 日志无 message_id，经 message 直连会漏计）
    tok_rows = db.query(
        f"""SELECT s.user_id, SUM({tok_expr_m}) AS tokens
           FROM messages m JOIN sessions s ON s.id = m.session_id
           WHERE m.role = 'assistant' AND m.created_at >= ? GROUP BY s.user_id""", (cutoff,),
    )
    tok_by_user = {r["user_id"]: int(r["tokens"] or 0) for r in tok_rows}
    bot_names, key_names = _channel_actor_maps()
    for u in users:
        u["refused"] = int(u["refused"] or 0)
        u["tokens"] = tok_by_user.get(u["user_id"], 0)
        if not u.get("display_name") and not u.get("username"):
            _, actor = _describe_actor(u.get("user_id"), "", "", bot_names, key_names)
            u["display_name"] = actor
    total_q = sum(d["questions"] for d in daily)
    total_refused = sum(d["refused"] for d in daily)
    total_tokens = sum(d["tokens"] for d in daily)
    price = config.USAGE_PRICE_PER_1K
    return {
        "days": days, "daily": daily, "users": users,
        "totals": {"questions": total_q, "refused": total_refused,
                   "refusalRate": round(total_refused / total_q, 4) if total_q else 0,
                   "tokens": total_tokens, "pricePer1k": price,
                   "estimatedCost": round(total_tokens / 1000 * price, 2) if price else None},
    }
