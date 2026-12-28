import json
import sys
from pathlib import Path

from . import config, db, ingest
from .agent import persist_turn, prepare_answer

SAMPLE_DOCS_PATH = Path(__file__).resolve().parent / "sample_docs.json"
SAMPLE_TURNS = [
    {"q": "专业版一年多少钱？包含多少知识库容量？", "title": "专业版价格与容量咨询"},
    {"q": "客户 P1 故障多久内要恢复？", "title": "P1 故障响应时效", "follow": "那 P2 呢？"},
    {"q": "一线城市普通员工住宿标准是多少？", "title": "差旅住宿标准查询"},
    {"q": "访客的临时通行卡可以带进研发区吗？", "title": "访客通行与会议室规范"},
]


def wipe():
    with db.transaction() as conn:
        for table in ("query_logs", "message_feedback", "messages", "sessions", "chunks", "sections",
                      "ingest_events", "ingest_jobs", "documents"):
            conn.execute(f"DELETE FROM {table}")
        if not db.db_dialect.is_pg():
            try:
                conn.execute("DELETE FROM chunks_fts")
            except Exception:
                pass


def seed_database(force: bool = False, quiet: bool = False):
    count = db.query_one("SELECT COUNT(*) AS n FROM documents")["n"]
    if count > 0 and not force:
        return {"skipped": True}
    if force:
        wipe()
    say = (lambda *a: None) if quiet else print
    ingest.ensure_tools()
    artifacts = ingest.make_sample_artifacts()

    files = []
    if SAMPLE_DOCS_PATH.exists():
        for d in json.loads(SAMPLE_DOCS_PATH.read_text(encoding="utf-8")):
            files.append((d["name"], d["content"].encode("utf-8"), "auto"))
    if artifacts["price"].exists():
        files.append(("2026 年产品价格与折扣政策.pdf", artifacts["price"].read_bytes(), "auto"))
    if artifacts["scan"].exists():
        files.append(("访客接待与会议室使用规范（扫描件）.png", artifacts["scan"].read_bytes(), "structure"))

    say(f"[seed] ingesting {len(files)} documents…")
    for name, buf, strategy in files:
        try:
            doc = ingest.ingest_buffer(name, buf, kb="default", strategy=strategy, source="seed")
            say(f"  ✓ {name} · {doc['chunk_count']} chunks · {doc['parse_mode']}")
        except Exception as exc:
            say(f"  ✗ {name}: {exc}")

    for turn in SAMPLE_TURNS:
        try:
            p = prepare_answer(turn["q"], top_k=8)
            res = persist_turn(None, turn["q"], p)
            if turn.get("follow"):
                p2 = prepare_answer(turn["follow"], session_id=res["sessionId"], top_k=8, use_memory=True)
                persist_turn(res["sessionId"], turn["follow"], p2)
            db.execute("UPDATE sessions SET title = ? WHERE id = ?", (turn["title"], res["sessionId"]))
        except Exception as exc:
            say("  sample session failed:", exc)
    total_docs = db.query_one("SELECT COUNT(*) AS n FROM documents")["n"]
    total_chunks = db.query_one("SELECT COUNT(*) AS n FROM chunks")["n"]
    say(f"[seed] done: {total_docs} docs, {total_chunks} chunks")
    return {"seeded": True}


if __name__ == "__main__":
    seed_database(force="--force" in sys.argv)
