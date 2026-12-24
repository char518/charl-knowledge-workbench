import json
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException

from . import auth, config, db, db_dialect, ingest, llm
from .vector_store import SqliteVectorStore


def doc_events(doc_id):
    return db.query("SELECT * FROM ingest_events WHERE doc_id = ? ORDER BY created_at ASC", (doc_id,))


def root_services():
    store = ingest.get_vector_store()
    vec_stat = store.stats() if store else {"id": "vector", "name": "本地向量索引", "ok": True, "meta": "unavailable"}
    ocr_ok = config.OCR_BIN.exists() or config.OCR_ENGINE in ("rapidocr", "tesseract")
    return [
        {"id": "sqlite", "name": "SQLite 文档库", "ok": True, "meta": "WAL · 主数据 + FTS5"},
        vec_stat,
        {"id": "bm25", "name": "BM25 / FTS5", "ok": True, "meta": f"{db.query_one('SELECT COUNT(*) AS n FROM chunks')['n']} chunks"},
        {"id": "ocr", "name": "OCR", "ok": ocr_ok, "meta": "Vision / RapidOCR" if ocr_ok else "待配置"},
        {"id": "llm", "name": "LLM", "ok": llm.llm_enabled(), "meta": llm.llm_model() if llm.llm_enabled() else "未配置 · 本地抽取"},
    ]


def compute_stats():
    docs = db.query_one(
        """SELECT COUNT(*) AS n, COALESCE(SUM(size),0) AS bytes, COALESCE(SUM(chunk_count),0) AS chunks,
                  COALESCE(SUM(token_count),0) AS tokens,
                  COALESCE(SUM(CASE WHEN status='ready' THEN 1 ELSE 0 END),0) AS ready,
                  COALESCE(SUM(CASE WHEN parse_mode='ocr' THEN 1 ELSE 0 END),0) AS ocr,
                  COALESCE(SUM(table_count),0) AS tables FROM documents"""
    )
    sessions = db.query_one("SELECT COUNT(*) AS n FROM sessions")["n"]
    messages = db.query_one("SELECT COUNT(*) AS n FROM messages")["n"]
    logs = db.query_one(
        """SELECT COUNT(*) AS n, COALESCE(AVG(latency_ms),0) AS latency, COALESCE(AVG(top_score),0) AS score,
                  COALESCE(AVG(source_count),0) AS sources,
                  COALESCE(SUM(CASE WHEN insufficient=1 THEN 1 ELSE 0 END),0) AS insufficient
           FROM query_logs WHERE session_id IN (SELECT id FROM sessions)"""
    )
    table_chunks = db.query_one("SELECT COUNT(*) AS n FROM chunks WHERE protected = 1")["n"]
    avg_tokens = db.query_one("SELECT COALESCE(AVG(tokens),0) AS n FROM chunks")["n"]
    recent_docs = db.query(
        """SELECT id, name, ext, kb, kb_id, status, parse_mode, chunk_count, size, source_type, updated_at
           FROM documents ORDER BY updated_at DESC LIMIT 6"""
    )
    recent_sessions = db.query(
        """SELECT s.id, s.title, s.message_count, s.updated_at,
                  (SELECT content FROM messages m WHERE m.session_id = s.id AND m.role='assistant'
                   ORDER BY m.created_at DESC LIMIT 1) AS last_answer
           FROM sessions s ORDER BY s.updated_at DESC LIMIT 5"""
    )
    activity = []
    today = datetime.now(timezone.utc).date()
    day_col = db_dialect.day_expr("created_at")
    for i in range(6, -1, -1):
        d = today - timedelta(days=i)
        day = d.isoformat()
        queries = db.query_one(
            f"SELECT COUNT(*) AS n FROM query_logs WHERE {day_col} = ? AND session_id IN (SELECT id FROM sessions)",
            (day,),
        )["n"]
        ingests = db.query_one(f"SELECT COUNT(*) AS n FROM documents WHERE {day_col} = ?", (day,))["n"]
        activity.append({"day": day, "label": f"{d.month}/{d.day}", "queries": queries, "ingests": ingests})

    # 运营 KPI 聚合（看板直达待办）
    since_7d = (datetime.now(timezone.utc) - timedelta(days=7)).isoformat()
    q7 = db.query_one(
        """SELECT COUNT(*) AS n,
                  COALESCE(SUM(CASE WHEN insufficient=1 THEN 1 ELSE 0 END),0) AS ins
           FROM query_logs WHERE created_at >= ? AND session_id IN (SELECT id FROM sessions)""",
        (since_7d,),
    ) or {"n": 0, "ins": 0}
    failed_docs = db.query_one("SELECT COUNT(*) AS n FROM documents WHERE status='failed'")["n"]
    stale_docs = 0
    try:
        stale_docs = db.query_one(
            "SELECT COUNT(*) AS n FROM documents WHERE status='ready' AND error IS NOT NULL AND error != ''"
        )["n"]
    except Exception:
        stale_docs = 0
    pending_bad = 0
    try:
        pending_bad = db.query_one(
            """SELECT COUNT(DISTINCT mf.message_id) AS n
               FROM message_feedback mf
               LEFT JOIN answer_corrections ac ON ac.message_id = mf.message_id
               WHERE mf.rating = -1 AND ac.id IS NULL"""
        )["n"]
    except Exception:
        pending_bad = 0
    fb_pos = 0
    fb_neg = 0
    try:
        fb_row = db.query_one(
            """SELECT COALESCE(SUM(CASE WHEN rating=1 THEN 1 ELSE 0 END),0) AS pos,
                      COALESCE(SUM(CASE WHEN rating=-1 THEN 1 ELSE 0 END),0) AS neg
               FROM message_feedback"""
        ) or {}
        fb_pos = fb_row.get("pos", 0)
        fb_neg = fb_row.get("neg", 0)
    except Exception:
        pass
    latest_recall = None
    try:
        latest_recall = db.query_one(
            "SELECT id, kb_id, hit_rate, hit_count, total, created_at FROM recall_runs ORDER BY created_at DESC LIMIT 1"
        )
    except Exception:
        latest_recall = None
    sources_total = 0
    sources_failed = 0
    try:
        src_row = db.query_one(
            """SELECT COUNT(*) AS n,
                      COALESCE(SUM(CASE WHEN last_sync_status='failed' THEN 1 ELSE 0 END),0) AS failed
               FROM data_sources"""
        ) or {}
        sources_total = src_row.get("n", 0)
        sources_failed = src_row.get("failed", 0)
    except Exception:
        pass

    ops = {
        "queries7d": q7["n"],
        "insufficient7d": q7["ins"],
        "insufficientRate7d": round(q7["ins"] / q7["n"], 4) if q7["n"] else 0.0,
        "pendingBadFeedback": pending_bad,
        "feedbackPos": fb_pos,
        "feedbackNeg": fb_neg,
        "failedDocs": failed_docs,
        "staleDocs": stale_docs,
        "latestRecall": latest_recall,
        "sourcesTotal": sources_total,
        "sourcesFailed": sources_failed,
    }
    return {
        "documents": docs,
        "sessions": sessions,
        "messages": messages,
        "queryLogs": logs,
        "ops": ops,
        "tableChunks": table_chunks,
        "avgChunkTokens": round(avg_tokens),
        "storageBytes": docs["bytes"],
        "recentDocs": recent_docs,
        "recentSessions": recent_sessions,
        "activity": activity,
        "knowledgeBases": db.query_one("SELECT COUNT(*) AS n FROM knowledge_bases")["n"],
        "users": db.query_one("SELECT COUNT(*) AS n FROM users")["n"],
        "services": root_services(),
    }


def load_session(session_id: str):
    s = db.query_one("SELECT * FROM sessions WHERE id = ?", (session_id,))
    if not s:
        return None
    msgs = db.query("SELECT * FROM messages WHERE session_id = ? ORDER BY created_at ASC", (session_id,))
    for m in msgs:
        m["meta"] = db.json_load(m.get("meta"), {})
        m["feedback"] = db.query_one(
            "SELECT rating, reason FROM message_feedback WHERE message_id = ? ORDER BY created_at DESC LIMIT 1",
            (m["id"],),
        )
    return {**s, "kb_ids": db.json_load(s.get("kb_ids"), []) or [], "messages": msgs}


def get_session_for_user(session_id: str, user: dict):
    s = db.query_one("SELECT * FROM sessions WHERE id = ? AND user_id = ?", (session_id, user["id"]))
    if not s:
        raise HTTPException(404, "会话不存在")
    return s


def get_document_for_user(doc_id: str, user: dict):
    doc = db.query_one("SELECT * FROM documents WHERE id = ?", (doc_id,))
    if not doc:
        raise HTTPException(404, "文档不存在")
    if user.get("role") != "admin":
        auth.ensure_kb_access(user, doc.get("kb_id") or "kb_default")
    return doc


def get_kb_or_404(kb_id: str):
    kb = db.query_one("SELECT * FROM knowledge_bases WHERE id = ?", (kb_id,))
    if not kb:
        raise HTTPException(404, "知识库不存在")
    return kb


def sse(event: str, data) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
