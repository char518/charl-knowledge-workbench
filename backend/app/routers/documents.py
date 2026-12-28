import base64
import hashlib
import re
import tempfile
import urllib.parse
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

from .. import auth, config, db, ingest, jobs, ratelimit, services, storage
from ..errors import public_error_message

router = APIRouter(prefix="/api", tags=["documents"])


class LegacyUploadRequest(BaseModel):
    filename: str
    data: str
    kb: str = "default"
    kb_id: Optional[str] = None
    strategy: str = "auto"


class TextIngestRequest(BaseModel):
    title: str = "未命名文本"
    content: str
    kb: str = "default"
    kb_id: Optional[str] = None
    strategy: str = "auto"


class ReindexRequest(BaseModel):
    strategy: Optional[str] = None


class DocumentPatch(BaseModel):
    name: Optional[str] = None
    kb_id: Optional[str] = None
    tags: Optional[list[str]] = None
    metadata: Optional[dict] = None


class BatchDocRequest(BaseModel):
    ids: list[str]
    action: str  # move | add_tags | delete
    kb_id: Optional[str] = None
    tags: Optional[list[str]] = None


def _normalize_tags(tags) -> list[str]:
    if not isinstance(tags, list) or len(tags) > 20:
        raise HTTPException(400, "tags 必须是数组且不超过 20 个")
    out = []
    for t in tags:
        t = str(t).strip()
        if not (1 <= len(t) <= 20):
            raise HTTPException(400, "单个标签长度 1~20 字")
        if t not in out:
            out.append(t)
    return out


def _normalize_metadata(meta) -> dict:
    if not isinstance(meta, dict) or len(meta) > 20:
        raise HTTPException(400, "metadata 必须是对象且不超过 20 个键")
    out = {}
    for k, v in meta.items():
        k = str(k).strip()
        if not (1 <= len(k) <= 40):
            raise HTTPException(400, "metadata 键长度 1~40 字")
        if not isinstance(v, (str, int, float, bool)) or len(str(v)) > 200:
            raise HTTPException(400, "metadata 值仅支持标量且不超过 200 字")
        out[k] = v
    return out


def _serialize_doc(row):
    return ingest.serialize_document(row)


@router.get("/documents")
def documents(q: str = "", status: str = "", kb: str = "", kb_id: str = "",
              page: int = 0, pageSize: int = 0, user: dict = Depends(auth.require_admin)):
    where, params = [], []
    if q:
        where.append("(name LIKE ? OR kb LIKE ?)")
        params.extend([f"%{q}%", f"%{q}%"])
    if status:
        where.append("status = ?"); params.append(status)
    if kb:
        where.append("kb = ?"); params.append(kb)
    if kb_id:
        where.append("kb_id = ?"); params.append(kb_id)
    clause = ("WHERE " + " AND ".join(where)) if where else ""
    total = db.query_one(f"SELECT COUNT(*) AS n FROM documents {clause}", params)["n"]
    if page and pageSize:
        page = max(1, page); pageSize = min(200, max(1, pageSize))
        rows = db.query(f"SELECT * FROM documents {clause} ORDER BY updated_at DESC LIMIT ? OFFSET ?",
                        params + [pageSize, (page - 1) * pageSize])
    else:
        rows = db.query(f"SELECT * FROM documents {clause} ORDER BY updated_at DESC", params)
    docs = [_serialize_doc(r) for r in rows]
    return {"documents": docs, "total": total, "page": page or 1, "pageSize": pageSize or total}


@router.post("/documents/upload")
async def upload_documents(
    files: list[UploadFile] = File(...),
    kb_id: str = Form("kb_default"),
    strategy: str = Form("auto"),
    user: dict = Depends(auth.require_admin),
):
    ratelimit.check(f"upload:{user['id']}", ratelimit.UPLOAD_RATE, ratelimit.UPLOAD_WINDOW, "上传")
    kb = db.query_one("SELECT * FROM knowledge_bases WHERE id = ?", (kb_id,))
    if not kb:
        raise HTTPException(404, "知识库不存在")
    if len(files) > 10:
        raise HTTPException(400, "单次最多上传 10 个文件")
    strategy = strategy if strategy in ingest.ALLOWED_STRATEGIES else (kb.get("default_strategy") or "auto")
    # 扩展名白名单前置校验：不合规文件直接 400，不再先建异步任务再失败（P2 上传校验）
    allowed_exts = ", ".join(sorted(ingest.ALLOWED_EXTS))
    for f in files:
        _filename = Path(str(f.filename or "document")).name
        _ext = ingest.ext_of(_filename)
        if _ext not in ingest.ALLOWED_EXTS:
            raise HTTPException(400, f"不支持的文件类型：{_filename}（支持 {allowed_exts}）")
    job_ids = []
    duplicates = []
    total = 0
    empty_files = 0
    for f in files:
        filename = Path(str(f.filename or "document")).name
        # 流式落盘到 spool 文件，避免大文件整份进内存（R-16）
        spool = tempfile.NamedTemporaryFile(delete=False, dir=str(config.DATA_DIR), suffix=".upload")
        spool_path = Path(spool.name)
        h = hashlib.sha256()
        size = 0
        try:
            while True:
                chunk = await f.read(1024 * 1024)
                if not chunk:
                    break
                size += len(chunk)
                if size > 30 * 1024 * 1024:
                    raise HTTPException(413, f"{filename} 超过 30MB 限制")
                total += len(chunk)
                if total > 64 * 1024 * 1024:
                    raise HTTPException(413, "单次上传总量超过 64MB 限制")
                h.update(chunk)
                spool.write(chunk)
        finally:
            spool.close()
        if not size:
            spool_path.unlink(missing_ok=True)
            empty_files += 1
            continue
        dup = db.query_one(
            "SELECT id, name FROM documents WHERE kb_id = ? AND content_hash = ? AND status != 'failed' LIMIT 1",
            (kb_id, h.hexdigest()),
        )
        if dup:
            spool_path.unlink(missing_ok=True)
            duplicates.append({"filename": filename, "documentId": dup["id"], "name": dup["name"]})
            continue

        def worker(jid, _name=filename, _path=spool_path, _kb=kb, _strategy=strategy):
            def progress(stage, pct, detail=""):
                jobs.update_job(jid, stage=stage, progress=max(0, min(99, int(pct))), detail=str(detail)[:500])
            try:
                doc = ingest.ingest_buffer(
                    _name, kb=_kb["slug"], strategy=_strategy, source="upload",
                    kb_id=_kb["id"], progress=progress, src_path=_path,
                )
            except Exception:
                _path.unlink(missing_ok=True)
                raise
            jobs.update_job(jid, doc_id=doc["id"], stage="ready", progress=95, detail="入库完成")
            return doc

        job_ids.append(jobs.submit_job(
            "upload", worker, kb_id=kb_id, created_by=user["id"], detail=filename
        ))
    if not job_ids and not duplicates:
        if empty_files:
            raise HTTPException(400, "文件内容为空，请重新选择文件后上传")
        raise HTTPException(400, "没有可上传的文件")
    if not job_ids:
        return JSONResponse(status_code=200, content={"jobIds": [], "jobs": [], "duplicates": duplicates})
    return JSONResponse(status_code=202, content={"jobIds": job_ids, "jobs": [jobs.get_job(j) for j in job_ids], "duplicates": duplicates})


@router.post("/documents")
async def upload_legacy(body: LegacyUploadRequest, user: dict = Depends(auth.require_admin)):
    raw = re.sub(r"^data:[^,]+,", "", body.data or "")
    try:
        buf = base64.b64decode(raw)
    except Exception:
        raise HTTPException(400, "无效的 base64 文件内容")
    if not buf:
        raise HTTPException(400, "文件内容为空")
    if len(buf) > 30 * 1024 * 1024:
        raise HTTPException(413, "文件超过 30MB 限制")
    strategy = body.strategy if body.strategy in ingest.ALLOWED_STRATEGIES else "auto"
    try:
        doc = await run_in_threadpool(
            lambda: ingest.ingest_buffer(
                body.filename, buf, kb=body.kb, strategy=strategy, source="upload", kb_id=body.kb_id,
            )
        )
        return JSONResponse(status_code=201, content={"document": doc, "events": services.doc_events(doc["id"])})
    except Exception as exc:
        raise HTTPException(422, public_error_message(exc))


@router.post("/ingest/text")
async def ingest_text(body: TextIngestRequest, user: dict = Depends(auth.require_admin)):
    if not body.content or len(body.content.strip()) < 10:
        raise HTTPException(400, "文本内容太短")
    name = re.sub(r"\.(md|txt)$", "", body.title or "未命名文本", flags=re.I) + ".md"
    strategy = body.strategy if body.strategy in ingest.ALLOWED_STRATEGIES else "auto"
    try:
        doc = await run_in_threadpool(
            lambda: ingest.ingest_buffer(
                name, body.content.encode("utf-8"), kb=body.kb, strategy=strategy, source="paste", kb_id=body.kb_id,
            )
        )
        return JSONResponse(status_code=201, content={"document": doc, "events": services.doc_events(doc["id"])})
    except Exception as exc:
        raise HTTPException(422, public_error_message(exc))


@router.get("/documents/{doc_id}")
def document_detail(doc_id: str, user: dict = Depends(auth.require_admin)):
    doc = ingest.get_document(doc_id)
    if not doc:
        raise HTTPException(404, "文档不存在")
    sections = db.query("SELECT * FROM sections WHERE doc_id = ? ORDER BY idx", (doc_id,))
    chunks = [ingest.row_to_chunk(r) for r in db.query("SELECT * FROM chunks WHERE doc_id = ? ORDER BY idx", (doc_id,))]
    return {"document": doc, "sections": sections, "chunks": chunks, "events": services.doc_events(doc_id)}


@router.get("/documents/{doc_id}/file")
def document_file(doc_id: str, user: dict = Depends(auth.get_current_user)):
    doc = services.get_document_for_user(doc_id, user)
    key = doc.get("path") or ""
    if not key:
        raise HTTPException(404, "源文件不存在")
    store = storage.get_storage()
    ext = Path(doc["name"]).suffix.lower()
    inline_ok = {".pdf", ".png", ".jpg", ".jpeg", ".webp", ".tiff", ".bmp", ".txt", ".md"}
    disp = "inline" if ext in inline_ok else "attachment"
    headers = {
        "Content-Disposition": f"{disp}; filename*=UTF-8''{urllib.parse.quote(doc['name'])}",
        "Cache-Control": "private, max-age=60",
        "X-Content-Type-Options": "nosniff",
    }
    mime = {
        ".pdf": "application/pdf", ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
        ".webp": "image/webp", ".txt": "text/plain; charset=utf-8", ".md": "text/markdown; charset=utf-8",
        ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    }.get(ext, "application/octet-stream")
    local = store.local_path(key) if hasattr(store, "local_path") else None
    if local is not None:
        return FileResponse(str(local), media_type=mime, headers=headers)
    if not store.exists(key):
        raise HTTPException(404, "源文件不存在")
    signed = store.presign_url(key, expires_s=300)
    if signed:
        return RedirectResponse(url=signed, status_code=302)
    return Response(content=store.read_bytes(key), media_type=mime, headers=headers)


@router.get("/documents/{doc_id}/preview")
def document_preview(doc_id: str, user: dict = Depends(auth.get_current_user)):
    doc = services.get_document_for_user(doc_id, user)
    ext = (doc.get("ext") or "").lower()
    if doc.get("source_url") and str(doc.get("source_type")) in ("yuque", "feishu", "tencent_docs"):
        return {"id": doc["id"], "name": doc["name"], "ext": ext, "previewType": "online",
                "sourceUrl": doc["source_url"], "sourceType": doc.get("source_type")}
    if ext == "pdf":
        return {"id": doc["id"], "name": doc["name"], "ext": ext, "previewType": "pdf", "fileUrl": f"/api/documents/{doc_id}/file"}
    if ext in ("png", "jpg", "jpeg", "webp", "tiff", "bmp"):
        return {"id": doc["id"], "name": doc["name"], "ext": ext, "previewType": "image", "fileUrl": f"/api/documents/{doc_id}/file"}
    chunks = db.query("SELECT content FROM chunks WHERE doc_id = ? ORDER BY idx", (doc_id,))
    text = "\n\n".join(c["content"] for c in chunks)
    return {"id": doc["id"], "name": doc["name"], "ext": ext, "previewType": "text", "text": text[:30000]}


@router.patch("/documents/{doc_id}")
def patch_document(doc_id: str, body: DocumentPatch, user: dict = Depends(auth.require_admin)):
    doc = db.query_one("SELECT * FROM documents WHERE id = ?", (doc_id,))
    if not doc:
        raise HTTPException(404, "文档不存在")
    fields, params = [], []
    if body.name is not None:
        name = Path(body.name.strip()).name
        if not name:
            raise HTTPException(400, "文件名不能为空")
        if ingest.ext_of(name) != (doc.get("ext") or ""):
            raise HTTPException(400, "不允许通过重命名修改扩展名")
        fields.append("name = ?"); params.append(name)
    if body.kb_id is not None and body.kb_id != (doc.get("kb_id") or "kb_default"):
        kb = db.query_one("SELECT * FROM knowledge_bases WHERE id = ?", (body.kb_id,))
        if not kb:
            raise HTTPException(404, "目标知识库不存在")
        fields.append("kb_id = ?"); params.append(body.kb_id)
        fields.append("kb = ?"); params.append(kb["slug"])
    if body.tags is not None:
        fields.append("tags = ?"); params.append(db.json_dump(_normalize_tags(body.tags)))
    if body.metadata is not None:
        fields.append("metadata = ?"); params.append(db.json_dump(_normalize_metadata(body.metadata)))
    if not fields:
        return {"document": _serialize_doc(doc)}
    fields.append("updated_at = ?"); params.append(db.now_iso()); params.append(doc_id)
    db.execute(f"UPDATE documents SET {', '.join(fields)} WHERE id = ?", params)
    if body.kb_id is not None:
        new_kb = db.query_one("SELECT slug FROM knowledge_bases WHERE id = ?", (body.kb_id,))["slug"]
        if not db.db_dialect.is_pg():
            with db.transaction() as conn:
                conn.execute("UPDATE chunks_fts SET kb_id = ? WHERE doc_id = ?", (body.kb_id, doc_id))
        store = ingest.get_vector_store()
        if store is not None:
            try:
                store.rebuild_doc(doc_id)
            except Exception as exc:
                import logging
                logging.getLogger("ragagent.documents").warning("vector rebuild after move failed: %s", exc)
    return {"document": _serialize_doc(db.query_one("SELECT * FROM documents WHERE id = ?", (doc_id,)))}


@router.post("/documents/{doc_id}/reindex")
async def reindex(doc_id: str, body: Optional[ReindexRequest] = None, user: dict = Depends(auth.require_admin)):
    doc = db.query_one("SELECT * FROM documents WHERE id = ?", (doc_id,))
    if not doc:
        raise HTTPException(404, "文档不存在")
    jid = jobs.create_job("reindex", kb_id=doc.get("kb_id"), doc_id=doc_id, created_by=user["id"], detail=doc["name"])
    jobs.update_job(jid, status="running", stage="parse", progress=10, started_at=db.now_iso())
    try:
        doc = await run_in_threadpool(ingest.reindex_document, doc_id, body.strategy if body else None)
        jobs.update_job(jid, status="succeeded", stage="ready", progress=100, finished_at=db.now_iso())
        return {"document": doc, "jobId": jid}
    except Exception as exc:
        msg = public_error_message(exc)
        jobs.update_job(jid, status="failed", error=msg, finished_at=db.now_iso())
        raise HTTPException(422, msg)


@router.post("/documents/batch")
def batch_documents(body: BatchDocRequest, user: dict = Depends(auth.require_admin)):
    """批量文档操作：跨库移动、追加标签、删除（单次上限 50 篇）。"""
    ids = [i for i in dict.fromkeys(body.ids or []) if i]
    if not ids:
        raise HTTPException(400, "请选择至少一篇文档")
    if len(ids) > 50:
        raise HTTPException(400, "单次批量操作上限 50 篇文档")
    if body.action not in ("move", "add_tags", "delete"):
        raise HTTPException(400, "不支持的批量操作")

    now = db.now_iso()
    done = 0
    if body.action == "move":
        if not body.kb_id:
            raise HTTPException(400, "请指定目标知识库")
        kb = db.query_one("SELECT * FROM knowledge_bases WHERE id = ?", (body.kb_id,))
        if not kb:
            raise HTTPException(404, "目标知识库不存在")
        store = ingest.get_vector_store()
        for did in ids:
            doc = db.query_one("SELECT id, kb_id FROM documents WHERE id = ?", (did,))
            if not doc:
                continue
            if doc.get("kb_id") == body.kb_id:
                done += 1
                continue
            db.execute("UPDATE documents SET kb_id=?, kb=?, updated_at=? WHERE id=?",
                       (body.kb_id, kb["slug"], now, did))
            if not db.db_dialect.is_pg():
                with db.transaction() as conn:
                    conn.execute("UPDATE chunks_fts SET kb_id=? WHERE doc_id=?", (body.kb_id, did))
            if store is not None:
                try:
                    store.rebuild_doc(did)
                except Exception:
                    pass
            done += 1
    elif body.action == "add_tags":
        new_tags = _normalize_tags(body.tags or [])
        if not new_tags:
            raise HTTPException(400, "请填写至少一个标签")
        for did in ids:
            doc = db.query_one("SELECT id, tags FROM documents WHERE id = ?", (did,))
            if not doc:
                continue
            cur = db.json_load(doc.get("tags"), []) or []
            merged = list(dict.fromkeys([*cur, *new_tags]))[:20]
            db.execute("UPDATE documents SET tags=?, updated_at=? WHERE id=?",
                       (db.json_dump(merged), now, did))
            done += 1
    else:
        for did in ids:
            if ingest.delete_document(did):
                done += 1
    return {"ok": True, "action": body.action, "affected": done}


@router.delete("/documents/{doc_id}")
def delete_doc(doc_id: str, user: dict = Depends(auth.require_admin)):
    if not ingest.delete_document(doc_id):
        raise HTTPException(404, "文档不存在")
    return {"ok": True}
