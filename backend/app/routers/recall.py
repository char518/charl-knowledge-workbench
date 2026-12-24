"""召回测试集与运行报表（G-04 调优闭环，对标 Dify 召回测试 / FastGPT 反馈修正）。"""
import time
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from .. import auth, db, retrieval

router = APIRouter(prefix="/api", tags=["recall"])


class RecallTestCreate(BaseModel):
    query: str
    expectedDocId: Optional[str] = None
    expectedChunkId: Optional[str] = None
    expectedTerms: list[str] = Field(default_factory=list)
    note: str = ""


class RecallTestPatch(BaseModel):
    query: Optional[str] = None
    expectedDocId: Optional[str] = None
    expectedChunkId: Optional[str] = None
    expectedTerms: Optional[list[str]] = None
    note: Optional[str] = None


class RecallRunRequest(BaseModel):
    ids: list[str] = Field(default_factory=list)


def _kb_or_404(kb_id):
    kb = db.query_one("SELECT * FROM knowledge_bases WHERE id = ?", (kb_id,))
    if not kb:
        raise HTTPException(404, "知识库不存在")
    return kb


def _validate_expectations(query, doc_id, chunk_id, terms):
    query = (query or "").strip()
    if not (2 <= len(query) <= 500):
        raise HTTPException(400, "query 长度 2~500 字")
    terms = [str(t).strip() for t in (terms or []) if str(t).strip()][:10]
    if not doc_id and not chunk_id and not terms:
        raise HTTPException(400, "至少设置一个期望：文档 / Chunk / 关键词")
    if doc_id and not db.query_one("SELECT id FROM documents WHERE id = ?", (doc_id,)):
        raise HTTPException(400, "期望文档不存在")
    if chunk_id and not db.query_one("SELECT id FROM chunks WHERE id = ?", (chunk_id,)):
        raise HTTPException(400, "期望 Chunk 不存在")
    return query, doc_id, chunk_id, terms


def _serialize_case(r):
    out = dict(r)
    out["expected_terms"] = db.json_load(out.get("expected_terms"), []) or []
    return out


@router.get("/kbs/{kb_id}/recall-tests")
def list_cases(kb_id: str, user: dict = Depends(auth.require_admin)):
    _kb_or_404(kb_id)
    rows = db.query("SELECT * FROM recall_tests WHERE kb_id = ? ORDER BY created_at ASC", (kb_id,))
    return {"cases": [_serialize_case(r) for r in rows]}


@router.post("/kbs/{kb_id}/recall-tests")
def create_case(kb_id: str, body: RecallTestCreate, user: dict = Depends(auth.require_admin)):
    _kb_or_404(kb_id)
    query, doc_id, chunk_id, terms = _validate_expectations(body.query, body.expectedDocId, body.expectedChunkId, body.expectedTerms)
    now = db.now_iso()
    tid = db.uid("rct")
    db.execute(
        """INSERT INTO recall_tests (id, kb_id, query, expected_doc_id, expected_chunk_id, expected_terms, note, created_at, updated_at)
           VALUES (?,?,?,?,?,?,?,?,?)""",
        (tid, kb_id, query, doc_id, chunk_id, db.json_dump(terms), (body.note or "")[:200], now, now),
    )
    return {"case": _serialize_case(db.query_one("SELECT * FROM recall_tests WHERE id = ?", (tid,)))}


@router.patch("/recall-tests/{tid}")
def patch_case(tid: str, body: RecallTestPatch, user: dict = Depends(auth.require_admin)):
    row = db.query_one("SELECT * FROM recall_tests WHERE id = ?", (tid,))
    if not row:
        raise HTTPException(404, "用例不存在")
    query = body.query if body.query is not None else row["query"]
    doc_id = body.expectedDocId if body.expectedDocId is not None else row["expected_doc_id"]
    chunk_id = body.expectedChunkId if body.expectedChunkId is not None else row["expected_chunk_id"]
    terms = body.expectedTerms if body.expectedTerms is not None else db.json_load(row["expected_terms"], [])
    query, doc_id, chunk_id, terms = _validate_expectations(query, doc_id, chunk_id, terms)
    note = body.note if body.note is not None else row["note"]
    db.execute(
        "UPDATE recall_tests SET query=?, expected_doc_id=?, expected_chunk_id=?, expected_terms=?, note=?, updated_at=? WHERE id=?",
        (query, doc_id, chunk_id, db.json_dump(terms), (note or "")[:200], db.now_iso(), tid),
    )
    return {"case": _serialize_case(db.query_one("SELECT * FROM recall_tests WHERE id = ?", (tid,)))}


@router.delete("/recall-tests/{tid}")
def delete_case(tid: str, user: dict = Depends(auth.require_admin)):
    if not db.query_one("SELECT id FROM recall_tests WHERE id = ?", (tid,)):
        raise HTTPException(404, "用例不存在")
    db.execute("DELETE FROM recall_tests WHERE id = ?", (tid,))
    return {"ok": True}


def _evaluate(case: dict, hits: list[dict]) -> dict:
    checks = {}
    if case.get("expected_chunk_id"):
        checks["chunk"] = any(h["chunkId"] == case["expected_chunk_id"] for h in hits)
    if case.get("expected_doc_id"):
        checks["doc"] = any(h["docId"] == case["expected_doc_id"] for h in hits)
    terms = db.json_load(case.get("expected_terms"), []) or []
    if terms:
        content_all = "\n".join(h.get("content") or "" for h in hits)
        checks["terms"] = all(t in content_all for t in terms)
    return {"hit": bool(checks) and all(checks.values()), "checks": checks}


@router.post("/kbs/{kb_id}/recall-tests/run")
def run_cases(kb_id: str, body: RecallRunRequest, user: dict = Depends(auth.require_admin)):
    _kb_or_404(kb_id)
    cases = db.query("SELECT * FROM recall_tests WHERE kb_id = ? ORDER BY created_at ASC", (kb_id,))
    if body.ids:
        wanted = set(body.ids)
        cases = [c for c in cases if c["id"] in wanted]
    if not cases:
        raise HTTPException(400, "没有可运行的用例")
    results, hit_count = [], 0
    t0 = time.perf_counter()
    for c in cases:
        res = retrieval.search(c["query"], kb_ids=[kb_id])
        ev = _evaluate(c, res.get("hits", []))
        hit_count += 1 if ev["hit"] else 0
        results.append({
            "id": c["id"], "query": c["query"], "hit": ev["hit"], "checks": ev["checks"],
            "note": c.get("note") or "",
            "topHits": [{"rank": h["rank"], "chunkId": h["chunkId"], "docName": h["docName"],
                         "score": (h.get("scores") or {}).get("finalNorm", 0)} for h in res.get("hits", [])[:3]],
            "ms": res.get("took", 0),
        })
    total = len(cases)
    rate = round(hit_count / total, 4)
    run_id = db.uid("rcr")
    db.execute(
        "INSERT INTO recall_runs (id, kb_id, total, hit_count, hit_rate, results, created_at) VALUES (?,?,?,?,?,?,?)",
        (run_id, kb_id, total, hit_count, rate, db.json_dump(results), db.now_iso()),
    )
    return {"run": {"id": run_id, "kbId": kb_id, "total": total, "hitCount": hit_count, "hitRate": rate,
                    "elapsedMs": int((time.perf_counter() - t0) * 1000), "createdAt": db.now_iso()},
            "results": results}


@router.get("/kbs/{kb_id}/recall-runs")
def list_runs(kb_id: str, limit: int = 10, user: dict = Depends(auth.require_admin)):
    _kb_or_404(kb_id)
    limit = min(50, max(1, limit))
    rows = db.query(
        "SELECT id, kb_id, total, hit_count, hit_rate, created_at FROM recall_runs WHERE kb_id = ? ORDER BY created_at DESC LIMIT ?",
        (kb_id, limit),
    )
    return {"runs": rows}


@router.get("/recall-runs/{run_id}")
def run_detail(run_id: str, user: dict = Depends(auth.require_admin)):
    row = db.query_one("SELECT * FROM recall_runs WHERE id = ?", (run_id,))
    if not row:
        raise HTTPException(404, "运行记录不存在")
    row["results"] = db.json_load(row.get("results"), []) or []
    return {"run": row}
