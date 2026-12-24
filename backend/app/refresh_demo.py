import json
import re
import sys
from pathlib import Path

from . import db, ingest
from .agent import prepare_answer

SAMPLE_DOCS_PATH = Path(__file__).resolve().parent / "sample_docs.json"
SAMPLE_NAMES = set()
if SAMPLE_DOCS_PATH.exists():
    try:
        SAMPLE_NAMES = {d["name"] for d in json.loads(SAMPLE_DOCS_PATH.read_text(encoding="utf-8"))}
    except Exception:
        pass
SAMPLE_NAMES.update({"2026 年产品价格与折扣政策.pdf", "访客接待与会议室使用规范（扫描件）.png"})
SAMPLE_TITLES = {"专业版价格与容量咨询", "P1 故障响应时效", "差旅住宿标准查询", "访客通行与会议室规范"}


def main():
    docs = db.query("SELECT id, name FROM documents")
    for d in docs:
        if d["name"] not in SAMPLE_NAMES:
            continue
        print(f"[refresh] reindex {d['name']} … ", end="", flush=True)
        try:
            doc = ingest.reindex_document(d["id"])
            print(f"{doc['chunk_count']} chunks")
        except Exception as exc:
            print("failed:", exc)

    sessions = [s for s in db.query("SELECT * FROM sessions") if s["title"] in SAMPLE_TITLES]
    for s in sessions:
        msgs = db.query("SELECT * FROM messages WHERE session_id = ? ORDER BY created_at ASC", (s["id"],))
        question = None
        for m in msgs:
            if m["role"] == "user":
                question = m["content"]
                continue
            if m["role"] != "assistant" or not question:
                continue
            p = prepare_answer(question, s["id"], top_k=8, use_memory=True)
            meta = {
                "sources": p["sources"], "trace": p["trace"], "usage": p["usage"],
                "confidence": p["confidence"], "latencyMs": p["latencyMs"],
                "rewrittenQuery": p["rewrittenQuery"], "intent": p["intent"],
                "generator": p.get("generator", "extractive"),
            }
            db.execute("UPDATE messages SET content=?, meta=?, created_at=? WHERE id=?", (p["answer"], db.json_dump(meta), m["created_at"], m["id"]))
            db.execute(
                "UPDATE query_logs SET answer=?, latency_ms=?, top_score=?, source_count=? WHERE session_id=? AND question=?",
                (p["answer"], int(p["latencyMs"]), (p["sources"][0]["scores"]["finalNorm"] if p["sources"] else 0), len(p["sources"]), s["id"], question),
            )
            question = None
        last = db.query_one("SELECT content FROM messages WHERE session_id=? AND role='assistant' ORDER BY created_at DESC LIMIT 1", (s["id"],))
        summary = re.sub(r"[#>*\n\-]", " ", (last or {}).get("content", ""))[:90]
        db.execute("UPDATE sessions SET summary=?, updated_at=? WHERE id=?", (summary, db.now_iso(), s["id"]))
    print("[refresh] done")


if __name__ == "__main__":
    main()
