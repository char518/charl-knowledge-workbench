import hashlib
import logging
import os
import re

from .. import config, db, ingest, jobs
from .base import RemoteDocMeta
from .crypto import decrypt_credentials
from .feishu import FeishuConnector
from .tencent_docs import TencentDocsConnector
from .url_parser import parse_source_url
from .yuque import YuqueConnector

logger = logging.getLogger("ragagent.sync")
CONNECTORS = {"yuque": YuqueConnector, "feishu": FeishuConnector, "tencent_docs": TencentDocsConnector}


def make_connector(provider: str, credentials: dict, cfg: dict):
    cls = CONNECTORS.get(provider)
    if not cls:
        raise ValueError(f"不支持的数据源类型: {provider}")
    return cls(credentials, cfg)


def get_source(source_id: str):
    return db.query_one("SELECT * FROM data_sources WHERE id = ?", (source_id,))


def source_connector(source: dict):
    creds = decrypt_credentials(source.get("credentials_enc") or "")
    cfg = db.json_load(source.get("config_json"), {}) or {}
    return make_connector(source["provider"], creds, cfg)


def test_source(source_id: str):
    source = get_source(source_id)
    if not source:
        raise ValueError("数据源不存在")
    connector = source_connector(source)
    result = connector.test_connection()
    if result.get("ok"):
        try:
            spaces = connector.list_spaces()
            result["spaces"] = [{"space_id": s.space_id, "name": s.name, "url": s.url} for s in spaces[:50]]
        except Exception as exc:
            result["spaces_error"] = str(exc)
    return result


def _ext_for(name: str, fallback: str = "md") -> str:
    ext = os.path.splitext(name or "")[1].lstrip(".").lower()
    return ext if ext in ingest.ALLOWED_EXTS else fallback


def _hash(buf: bytes) -> str:
    return hashlib.sha256(buf).hexdigest()


def _doc_buffer(remote, meta: RemoteDocMeta):
    if remote.raw_bytes:
        ext = _ext_for("x." + (remote.raw_ext or "md"), "md")
        return f"{meta.title}.{ext}", remote.raw_bytes, ext
    md = remote.markdown or ""
    return f"{meta.title}.md", md.encode("utf-8"), "md"


def _env_credentials(provider: str) -> dict:
    env = os.environ
    if provider == "yuque":
        return {"token": env.get("YUQUE_TOKEN", "")}
    if provider == "feishu":
        return {"app_id": env.get("FEISHU_APP_ID", ""), "app_secret": env.get("FEISHU_APP_SECRET", "")}
    if provider == "tencent_docs":
        return {
            "client_id": env.get("TENCENT_CLIENT_ID", ""), "client_secret": env.get("TENCENT_CLIENT_SECRET", ""),
            "access_token": env.get("TENCENT_ACCESS_TOKEN", ""), "cookie": env.get("TENCENT_COOKIE", ""),
        }
    return {}


def _find_source_for_provider(provider: str, kb_id: str | None = None):
    rows = db.query("SELECT * FROM data_sources WHERE provider = ? AND enabled = 1 ORDER BY updated_at DESC", (provider,))
    if kb_id:
        matched = [r for r in rows if r["kb_id"] == kb_id]
        if matched:
            return matched[0]
    if len(rows) == 1:
        return rows[0]
    if len(rows) > 1:
        raise ValueError(f"存在 {len(rows)} 个启用的 {provider} 数据源，请显式指定 source_id")
    return None


def _next_sync_iso(expr: str):
    if not expr:
        return None
    return jobs.next_run_time(expr)


def sync_source(source_id: str, job_id: str | None = None, force: bool = False):
    source = get_source(source_id)
    if not source:
        raise ValueError("数据源不存在")
    provider = source["provider"]
    cfg = db.json_load(source.get("config_json"), {}) or {}
    kb = db.query_one("SELECT * FROM knowledge_bases WHERE id = ?", (source["kb_id"],))
    strategy = (kb or {}).get("default_strategy") or "auto"
    connector = source_connector(source)
    now = db.now_iso()
    db.execute("UPDATE data_sources SET last_sync_status='running', last_sync_error=NULL, updated_at=? WHERE id=?", (now, source_id))
    if job_id:
        jobs.update_job(job_id, stage="fetch", progress=5, detail="拉取远端文档列表")
    try:
        space_id = cfg.get("space_id") or cfg.get("repo_slug") or "root"
        metas = connector.list_documents(space_id, cfg)
        if not metas and cfg.get("document_id"):
            metas = [RemoteDocMeta(external_id=str(cfg["document_id"]), title=str(cfg.get("title") or cfg["document_id"]),
                                   url=cfg.get("url") or "", space_id=space_id)]
        total = max(1, len(metas))
        if job_id:
            jobs.update_job(job_id, total_items=total, progress=10, detail=f"发现 {len(metas)} 篇远端文档")
        done = 0
        errors = []
        for meta in metas:
            done += 1
            if job_id:
                jobs.update_job(job_id, done_items=done, progress=10 + int(done / total * 80),
                                stage="parse", detail=f"处理 {meta.title}")
            existing = db.query_one(
                "SELECT * FROM documents WHERE source_id = ? AND external_id = ?", (source_id, meta.external_id)
            )
            if existing and not force and meta.version and existing.get("external_version") == meta.version:
                db.execute("UPDATE documents SET last_synced_at=? WHERE id=?", (db.now_iso(), existing["id"]))
                continue
            try:
                remote = connector.fetch_document(meta.external_id, meta)
                name, buf, ext = _doc_buffer(remote, meta)
                digest = _hash(buf)
                if existing and not force and existing.get("content_hash") == digest:
                    db.execute(
                        "UPDATE documents SET last_synced_at=?, external_version=?, source_url=? WHERE id=?",
                        (db.now_iso(), meta.version or meta.updated_at or "", meta.url or "", existing["id"]),
                    )
                    continue
                doc = ingest.ingest_buffer(
                    name, buf, kb=(kb or {}).get("slug") or "default", strategy=strategy, source=provider,
                    doc_id=(existing or {}).get("id"), kb_id=source["kb_id"], source_id=source_id,
                    source_type=provider, external_id=meta.external_id, source_url=meta.url or "",
                    external_version=meta.version or meta.updated_at or "", content_hash=digest,
                    last_synced_at=db.now_iso(),
                )
                if job_id:
                    jobs.update_job(job_id, doc_id=doc["id"])
            except Exception as exc:
                logger.warning("sync doc failed (%s/%s): %s", provider, meta.title, exc)
                errors.append(f"{meta.title}: {exc}")
        status = "succeeded" if not errors else "failed"
        err_text = "\n".join(errors[:10]) if errors else None
        next_at = _next_sync_iso(source.get("sync_cron") or "")
        db.execute(
            "UPDATE data_sources SET last_sync_at=?, last_sync_status=?, last_sync_error=?, next_sync_at=?, updated_at=? WHERE id=?",
            (db.now_iso(), status, err_text, next_at, db.now_iso(), source_id),
        )
        if job_id:
            jobs.update_job(job_id, stage="ready", progress=95, detail=f"同步完成：{done}/{total}，失败 {len(errors)}")
        return {"total": len(metas), "done": done, "errors": errors}
    except Exception as exc:
        db.execute(
            "UPDATE data_sources SET last_sync_status='failed', last_sync_error=?, updated_at=? WHERE id=?",
            (str(exc)[:1000], db.now_iso(), source_id),
        )
        raise


def import_url(url: str, kb_id: str, strategy: str = "auto", source_id: str | None = None, job_id: str | None = None):
    parsed = parse_source_url(url)
    if not parsed:
        raise ValueError("无法识别的在线文档链接（支持语雀 / 飞书 / 腾讯文档）")
    provider = parsed["provider"]
    source = get_source(source_id) if source_id else _find_source_for_provider(provider, kb_id)
    cfg = db.json_load((source or {}).get("config_json"), {}) or {}
    if source:
        creds = decrypt_credentials(source.get("credentials_enc") or "")
        kb_id = kb_id or source.get("kb_id")
    else:
        creds = _env_credentials(provider)
    if not any(creds.values()):
        raise ValueError(f"未配置 {provider} 连接凭证，请先在「数据源管理」添加数据源")
    connector = make_connector(provider, creds, {**cfg, **parsed})
    kb = db.query_one("SELECT * FROM knowledge_bases WHERE id = ?", (kb_id,))
    if not kb:
        raise ValueError("知识库不存在")
    strategy = strategy if strategy in ingest.ALLOWED_STRATEGIES else (kb.get("default_strategy") or "auto")
    if job_id:
        jobs.update_job(job_id, stage="fetch", progress=15, detail="解析在线文档链接")
    if provider == "yuque":
        space_id = parsed.get("space_id") or cfg.get("space_id")
        connector.config["space_id"] = space_id
        meta = RemoteDocMeta(external_id=parsed.get("slug"), title=parsed.get("slug") or "yuque", url=url, space_id=space_id)
        remote = connector.fetch_document(parsed.get("slug"), meta)
    elif provider == "feishu":
        kind = parsed.get("kind") or "docx"
        meta = RemoteDocMeta(external_id=parsed.get("token"), title=parsed.get("token"), url=url, doc_type="docx" if kind == "wiki" else kind)
        if kind == "wiki":
            meta.doc_type = "wiki"
        remote = connector.fetch_document(parsed.get("token"), meta)
    else:
        meta = RemoteDocMeta(external_id=parsed.get("doc_id"), title=parsed.get("doc_id"), url=url, doc_type=parsed.get("doc_type") or "doc")
        remote = connector.fetch_document(parsed.get("doc_id"), meta)
    if job_id:
        jobs.update_job(job_id, stage="parse", progress=45, detail="文档已拉取，开始解析入库")
    name, buf, ext = _doc_buffer(remote, remote.meta)
    digest = _hash(buf)
    existing = db.query_one(
        "SELECT * FROM documents WHERE source_id = ? AND external_id = ?",
        (source["id"] if source else None, remote.meta.external_id),
    ) if source else None
    doc = ingest.ingest_buffer(
        name, buf, kb=kb["slug"], strategy=strategy, source=provider, doc_id=(existing or {}).get("id"),
        kb_id=kb_id, source_id=source["id"] if source else None, source_type=provider,
        external_id=remote.meta.external_id, source_url=remote.meta.url or url,
        external_version=remote.meta.version or remote.meta.updated_at or "", content_hash=digest,
        last_synced_at=db.now_iso(), progress=jobs.progress_callback(job_id) if job_id else None,
    )
    if job_id:
        jobs.update_job(job_id, doc_id=doc["id"], stage="ready", progress=95, detail="在线文档导入完成")
    return doc
