from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

import re

from .. import auth, db, ingest
from ..embeddings import get_embedding_provider
from ..text import blob_to_vector, count_tokens, keywords_of, tokenize_fts, vector_to_blob

router = APIRouter(prefix="/api/chunks", tags=["chunks"])


class ChunkPatch(BaseModel):
    content: Optional[str] = None
    enabled: Optional[bool] = None


def _chunk_with_doc(chunk_id: str):
    row = db.query_one(
        """SELECT c.*, d.name AS doc_name, d.ext AS doc_ext, d.parse_mode, d.kb_id AS doc_kb_id, d.source_url,
                  d.source_type, d.external_id, kb.name AS kb_name, kb.classification, kb.allow_external_llm,
                  s.title AS section_title, s.path AS section_path
           FROM chunks c JOIN documents d ON d.id = c.doc_id
           LEFT JOIN knowledge_bases kb ON kb.id = d.kb_id
           LEFT JOIN sections s ON s.id = c.section_id WHERE c.id = ?""",
        (chunk_id,),
    )
    return ingest.row_to_chunk(row) if row else None


@router.get("")
def list_chunks(doc: str = "", q: str = "", page: int = 1, pageSize: int = 20, enabled: str = "", type: str = "",
                kb_id: str = "", user: dict = Depends(auth.require_admin)):
    page = max(1, page)
    page_size = min(50, max(1, pageSize))
    where, params = [], []
    if doc:
        where.append("c.doc_id = ?"); params.append(doc)
    if q:
        where.append("c.content LIKE ?"); params.append(f"%{q}%")
    if enabled == "0":
        where.append("c.enabled = 0")
    if type == "table":
        where.append("c.chunk_type = 'table'")
    if kb_id:
        where.append("d.kb_id = ?"); params.append(kb_id)
    clause = ("WHERE " + " AND ".join(where)) if where else ""
    total = db.query_one(f"SELECT COUNT(*) AS n FROM chunks c JOIN documents d ON d.id=c.doc_id {clause}", params)["n"]
    rows = db.query(
        f"""SELECT c.*, d.name AS doc_name, d.ext AS doc_ext, d.parse_mode, d.kb_id AS doc_kb_id, d.source_url,
                   d.source_type, d.external_id, kb.name AS kb_name, kb.classification, kb.allow_external_llm,
                   s.title AS section_title, s.path AS section_path
            FROM chunks c JOIN documents d ON d.id = c.doc_id
            LEFT JOIN knowledge_bases kb ON kb.id = d.kb_id
            LEFT JOIN sections s ON s.id = c.section_id
            {clause} ORDER BY d.updated_at DESC, c.idx ASC LIMIT ? OFFSET ?""",
        params + [page_size, (page - 1) * page_size],
    )
    return {"chunks": [ingest.row_to_chunk(r) for r in rows], "total": total, "page": page, "pageSize": page_size}


# ---------------------------------------------------------------- 切分干预（G-07，对标 RAGFlow 切片手动调整）

EDITABLE_TYPES = ("text", "code")  # qa 原子 / parent 上下文 / table 结构保护，禁止拆合


def _check_editable(c, action):
    t = c.get("chunk_type")
    if t == "qa":
        raise HTTPException(400, f"QA 问答对是原子块，不能{action}；可直接编辑内容")
    if t == "parent":
        raise HTTPException(400, f"父块只作上下文不参与检索，不能{action}；请编辑内容或对其子块操作")
    if t == "table":
        raise HTTPException(400, f"表格保护块不能{action}，避免破坏表格结构；可直接编辑内容")
    if t not in EDITABLE_TYPES:
        raise HTTPException(400, f"该块类型（{t}）不支持{action}")


def _refresh_index(c, content):
    """内容变更后重建向量 + FTS + 向量库同步。"""
    vec = get_embedding_provider().embed(content)
    now = db.now_iso()
    with db.transaction() as conn:
        conn.execute(
            "UPDATE chunks SET content=?, tokens=?, keywords=?, vector=?, updated_at=? WHERE id=?",
            (content, count_tokens(content), db.json_dump(keywords_of(content)), vector_to_blob(vec), now, c["id"]),
        )
        if db.fts_available():
            try:
                conn.execute("DELETE FROM chunks_fts WHERE chunk_id = ?", (c["id"],))
                conn.execute(
                    "INSERT INTO chunks_fts (chunk_id, doc_id, kb_id, tokens_text) VALUES (?,?,?,?)",
                    (c["id"], c["doc_id"], c.get("kb_id") or "kb_default", tokenize_fts(content)),
                )
            except Exception:
                pass
    store = ingest.get_vector_store()
    if store is not None:
        try:
            store.upsert([(c["id"], c["doc_id"], c.get("kb_id") or "kb_default", vec, bool(c.get("enabled", 1)))])
        except Exception:
            pass


def _renumber(doc_id):
    rows = db.query("SELECT id FROM chunks WHERE doc_id = ? ORDER BY idx, created_at", (doc_id,))
    with db.transaction() as conn:
        for i, r in enumerate(rows):
            conn.execute("UPDATE chunks SET idx = ? WHERE id = ?", (i, r["id"]))


def _sync_doc_counts(doc_id):
    db.execute(
        """UPDATE documents SET chunk_count = (SELECT COUNT(*) FROM chunks WHERE doc_id = ?),
               token_count = (SELECT COALESCE(SUM(tokens), 0) FROM chunks WHERE doc_id = ?),
               updated_at = ? WHERE id = ?""",
        (doc_id, doc_id, db.now_iso(), doc_id),
    )


def _adjacent_or_400(left, right):
    if left["doc_id"] != right["doc_id"]:
        raise HTTPException(400, "只能操作同一文档内的相邻 Chunk")
    rows = db.query("SELECT id FROM chunks WHERE doc_id = ? ORDER BY idx, created_at", (left["doc_id"],))
    ids = [r["id"] for r in rows]
    if abs(ids.index(left["id"]) - ids.index(right["id"])) != 1:
        raise HTTPException(400, "两个 Chunk 不相邻，无法合并/移动边界")
    if ids.index(left["id"]) > ids.index(right["id"]):
        return right, left
    return left, right


def _load_chunk_or_404(chunk_id):
    c = db.query_one(
        "SELECT c.*, COALESCE(d.kb_id, 'kb_default') AS kb_id FROM chunks c JOIN documents d ON d.id = c.doc_id WHERE c.id = ?",
        (chunk_id,),
    )
    if not c:
        raise HTTPException(404, "Chunk 不存在")
    return c


@router.get("/boundary-view")
def boundary_view(doc: str, user: dict = Depends(auth.require_admin)):
    """文档切分边界视图：按 idx 顺序返回全部块（含停用/父块）与完整内容。"""
    d = db.query_one("SELECT * FROM documents WHERE id = ?", (doc,))
    if not d:
        raise HTTPException(404, "文档不存在")
    rows = db.query(
        """SELECT c.*, s.title AS section_title FROM chunks c
           LEFT JOIN sections s ON s.id = c.section_id WHERE c.doc_id = ? ORDER BY c.idx, c.created_at""",
        (doc,),
    )
    chunks = []
    for r in rows:
        item = ingest.row_to_chunk(r)
        item["section_title"] = r.get("section_title")
        chunks.append(item)
    meta = db.json_load(d.get("meta"), {}) or {}
    return {"document": {"id": d["id"], "name": d["name"], "strategy": meta.get("strategy"),
                         "strategyLabel": meta.get("strategyLabel")}, "chunks": chunks}


class SplitRequest(BaseModel):
    at: int  # 字符偏移；服务端吸附到不大于 at 的最近句末边界


@router.post("/{chunk_id}/split")
def split_chunk(chunk_id: str, body: SplitRequest, user: dict = Depends(auth.require_admin)):
    c = _load_chunk_or_404(chunk_id)
    _check_editable(c, "拆分")
    content = c["content"] or ""
    bounds = [m.end() for m in re.finditer(r"[。！？；\n]", content)]
    candidates = [b for b in bounds if 8 <= b <= len(content) - 8 and b <= max(1, body.at)]
    if not candidates:
        raise HTTPException(400, "该位置之前没有可拆分的句末边界（两部分各需至少 8 字）")
    cut = max(candidates)
    left, right = content[:cut].strip(), content[cut:].strip()
    if len(left) < 8 or len(right) < 8:
        raise HTTPException(400, "拆分后两部分各需至少 8 字")
    now = db.now_iso()
    new_id = db.uid("chk")
    vec = get_embedding_provider().embed(right)
    with db.transaction() as conn:
        conn.execute(
            """INSERT INTO chunks
               (id, doc_id, section_id, idx, content, chunk_type, protected, tokens, start_offset, end_offset,
                page, enabled, vector, keywords, parent_id, created_at, updated_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (new_id, c["doc_id"], c.get("section_id"), c["idx"] + 1, right, c["chunk_type"],
             c.get("protected", 0), count_tokens(right), c.get("end_offset", 0), c.get("end_offset", 0),
             c.get("page", 1), 1, vector_to_blob(vec), db.json_dump(keywords_of(right)), c.get("parent_id"), now, now),
        )
        if db.fts_available():
            try:
                conn.execute(
                    "INSERT INTO chunks_fts (chunk_id, doc_id, kb_id, tokens_text) VALUES (?,?,?,?)",
                    (new_id, c["doc_id"], c.get("kb_id") or "kb_default", tokenize_fts(right)),
                )
            except Exception:
                pass
    _refresh_index(c, left)
    _renumber(c["doc_id"])
    _sync_doc_counts(c["doc_id"])
    store = ingest.get_vector_store()
    if store is not None:
        try:
            store.rebuild_doc(c["doc_id"])
        except Exception:
            pass
    db.log_event(c["doc_id"], "chunk_edit", "done", f"拆分 Chunk：{chunk_id} → 2 块（句末边界 {cut}）", 0)
    return {"chunks": [_chunk_with_doc(chunk_id), _chunk_with_doc(new_id)]}


class MergeRequest(BaseModel):
    ids: list[str]


@router.post("/merge")
def merge_chunks(body: MergeRequest, user: dict = Depends(auth.require_admin)):
    if len(body.ids) != 2:
        raise HTTPException(400, "合并需要恰好两个 Chunk")
    a, b = _load_chunk_or_404(body.ids[0]), _load_chunk_or_404(body.ids[1])
    left, right = _adjacent_or_400(a, b)
    _check_editable(left, "合并")
    _check_editable(right, "合并")
    if (left.get("parent_id") or None) != (right.get("parent_id") or None):
        raise HTTPException(400, "跨父块的子块不能合并")
    merged = (left["content"] or "") + "\n\n" + (right["content"] or "")
    now = db.now_iso()
    with db.transaction() as conn:
        conn.execute(
            "UPDATE chunks SET chunk_type='text', protected=?, updated_at=? WHERE id=?",
            (1 if (left.get("protected") or right.get("protected")) else 0, now, left["id"]),
        )
        conn.execute("DELETE FROM chunks WHERE id = ?", (right["id"],))
        if db.fts_available():
            try:
                conn.execute("DELETE FROM chunks_fts WHERE chunk_id = ?", (right["id"],))
            except Exception:
                pass
    _refresh_index(left, merged)
    _renumber(left["doc_id"])
    _sync_doc_counts(left["doc_id"])
    store = ingest.get_vector_store()
    if store is not None:
        try:
            store.delete([right["id"]])
            store.rebuild_doc(left["doc_id"])
        except Exception:
            pass
    db.log_event(left["doc_id"], "chunk_edit", "done", f"合并 Chunk：{left['id']} + {right['id']}", 0)
    return {"chunk": _chunk_with_doc(left["id"]), "removedId": right["id"]}


class BoundaryRequest(BaseModel):
    leftId: str
    rightId: str
    moveChars: int  # >0：左块末尾 → 右块开头；<0：右块开头 → 左块末尾


@router.post("/move-boundary")
def move_boundary(body: BoundaryRequest, user: dict = Depends(auth.require_admin)):
    if body.moveChars == 0:
        raise HTTPException(400, "移动字数不能为 0")
    a, b = _load_chunk_or_404(body.leftId), _load_chunk_or_404(body.rightId)
    left, right = _adjacent_or_400(a, b)
    _check_editable(left, "移动边界")
    _check_editable(right, "移动边界")
    lc, rc = left["content"] or "", right["content"] or ""
    n = abs(body.moveChars)
    if body.moveChars > 0:
        if n >= len(lc) - 8:
            raise HTTPException(400, "移动后左块至少保留 8 字")
        tail = lc[-n:]
        m = re.search(r"[。！？；\n]", tail)
        moved = tail[: m.end()] if m else tail  # 吸附到句末；无边界则按字数移动
        new_lc, new_rc = lc[: len(lc) - len(moved)].rstrip(), moved + "\n" + rc
    else:
        if n >= len(rc) - 8:
            raise HTTPException(400, "移动后右块至少保留 8 字")
        head = rc[:n]
        m = None
        for mm in re.finditer(r"[。！？；\n]", head):
            m = mm  # 取最后一个句末边界
        moved = head[: m.end()] if m else head
        new_rc, new_lc = rc[len(moved):].lstrip(), lc + "\n" + moved
    if len(re.sub(r"\s", "", new_lc)) < 8 or len(re.sub(r"\s", "", new_rc)) < 8:
        raise HTTPException(400, "移动后两块各需至少 8 字")
    _refresh_index(left, new_lc)
    _refresh_index(right, new_rc)
    _sync_doc_counts(left["doc_id"])
    db.log_event(left["doc_id"], "chunk_edit", "done", f"移动边界：{left['id']} | {right['id']}（{body.moveChars} 字）", 0)
    return {"left": _chunk_with_doc(left["id"]), "right": _chunk_with_doc(right["id"])}


@router.get("/{chunk_id}")
def chunk_detail(chunk_id: str, user: dict = Depends(auth.require_admin)):
    c = _chunk_with_doc(chunk_id)
    if not c:
        raise HTTPException(404, "Chunk 不存在")
    return {"chunk": c}


@router.patch("/{chunk_id}")
def patch_chunk(chunk_id: str, body: ChunkPatch, user: dict = Depends(auth.require_admin)):
    c = db.query_one("SELECT * FROM chunks WHERE id = ?", (chunk_id,))
    if not c:
        raise HTTPException(404, "Chunk 不存在")
    doc = db.query_one("SELECT * FROM documents WHERE id = ?", (c["doc_id"],)) or {}
    kb_id = doc.get("kb_id") or "kb_default"
    content_changed = body.content is not None and body.content != c["content"]
    new_content = body.content if content_changed else c["content"]
    new_enabled = (1 if body.enabled else 0) if body.enabled is not None else c["enabled"]
    vec_blob = c.get("vector")
    is_parent = c.get("chunk_type") == "parent"
    is_qa = c.get("chunk_type") == "qa"
    new_qa_question = c.get("qa_question")
    if content_changed and is_qa:
        m = re.match(r"\s*问[：:]\s*(.+)", new_content)
        if m:
            new_qa_question = m.group(1).split("\n")[0].strip()
    if content_changed and is_parent:
        # 父块只作上下文，不参与检索：更新内容即可，不重嵌/不建 FTS（G-05）
        now = db.now_iso()
        with db.transaction() as conn:
            conn.execute(
                "UPDATE chunks SET content=?, enabled=?, tokens=?, keywords=?, updated_at=? WHERE id=?",
                (new_content, new_enabled, count_tokens(new_content), db.json_dump(keywords_of(new_content)), now, chunk_id),
            )
            conn.execute(
                "UPDATE documents SET token_count=(SELECT COALESCE(SUM(tokens),0) FROM chunks WHERE doc_id=?), updated_at=? WHERE id=?",
                (c["doc_id"], now, c["doc_id"]),
            )
    elif content_changed:
        embed_text = (new_qa_question or new_content) if is_qa else new_content
        vec = get_embedding_provider().embed(embed_text)
        vec_blob = vector_to_blob(vec)
        now = db.now_iso()
        with db.transaction() as conn:
            conn.execute(
                "UPDATE chunks SET content=?, enabled=?, tokens=?, keywords=?, vector=?, qa_question=?, updated_at=? WHERE id=?",
                (new_content, new_enabled, count_tokens(new_content), db.json_dump(keywords_of(new_content)), vec_blob, new_qa_question, now, chunk_id),
            )
            if db.fts_available():
                try:
                    conn.execute("DELETE FROM chunks_fts WHERE chunk_id = ?", (chunk_id,))
                    conn.execute(
                        "INSERT INTO chunks_fts (chunk_id, doc_id, kb_id, tokens_text) VALUES (?,?,?,?)",
                        (chunk_id, c["doc_id"], kb_id, tokenize_fts(new_content)),
                    )
                except Exception:
                    pass
            conn.execute(
                "UPDATE documents SET token_count=(SELECT COALESCE(SUM(tokens),0) FROM chunks WHERE doc_id=?), updated_at=? WHERE id=?",
                (c["doc_id"], now, c["doc_id"]),
            )
        store = ingest.get_vector_store()
        if store is not None:
            try:
                store.upsert([(chunk_id, c["doc_id"], kb_id, vec, bool(new_enabled))])
            except Exception as exc:
                import logging
                logging.getLogger("ragagent.chunks").warning("vector upsert failed: %s", exc)
    elif new_enabled != c["enabled"]:
        db.execute("UPDATE chunks SET enabled=?, updated_at=? WHERE id=?", (new_enabled, db.now_iso(), chunk_id))
        store = ingest.get_vector_store()
        if store is not None and getattr(store, "backend", "sqlite") == "milvus":
            vec = blob_to_vector(c.get("vector"))
            if vec:
                try:
                    store.upsert([(chunk_id, c["doc_id"], kb_id, vec, bool(new_enabled))])
                except Exception:
                    pass
    return {"chunk": _chunk_with_doc(chunk_id)}


@router.delete("/{chunk_id}")
def delete_chunk(chunk_id: str, user: dict = Depends(auth.require_admin)):
    c = db.query_one("SELECT * FROM chunks WHERE id = ?", (chunk_id,))
    if not c:
        raise HTTPException(404, "Chunk 不存在")
    with db.transaction() as conn:
        conn.execute("DELETE FROM chunks WHERE id = ?", (chunk_id,))
        if db.fts_available():
            try:
                conn.execute("DELETE FROM chunks_fts WHERE chunk_id = ?", (chunk_id,))
            except Exception:
                pass
        conn.execute(
            """UPDATE documents SET chunk_count=(SELECT COUNT(*) FROM chunks WHERE doc_id=?),
               token_count=(SELECT COALESCE(SUM(tokens),0) FROM chunks WHERE doc_id=?), updated_at=? WHERE id=?""",
            (c["doc_id"], c["doc_id"], db.now_iso(), c["doc_id"]),
        )
    store = ingest.get_vector_store()
    if store is not None:
        try:
            store.delete([chunk_id])
        except Exception:
            pass
    return {"ok": True}
