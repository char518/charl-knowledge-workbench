import json
import secrets
import urllib.parse
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field

from .. import auth, config, db, jobs, services
from ..connectors import sync_engine
from ..connectors.crypto import decrypt_credentials, encrypt_credentials, mask_credentials

router = APIRouter(prefix="/api/sources", tags=["sources"])
integrations_router = APIRouter(prefix="/api/ingest", tags=["ingest"])


class SourceCreate(BaseModel):
    kb_id: str
    provider: str
    name: str
    credentials: dict = Field(default_factory=dict)
    config: dict = Field(default_factory=dict)
    sync_cron: str = ""
    enabled: bool = True


class SourcePatch(BaseModel):
    kb_id: Optional[str] = None
    name: Optional[str] = None
    credentials: Optional[dict] = None
    config: Optional[dict] = None
    sync_cron: Optional[str] = None
    enabled: Optional[bool] = None


class UrlImportRequest(BaseModel):
    url: str
    kb_id: str
    strategy: str = "auto"
    source_id: Optional[str] = None


def _serialize(row: dict):
    cfg = db.json_load(row.get("config_json"), {}) or {}
    creds = decrypt_credentials(row.get("credentials_enc") or "")
    cred_error = bool(row.get("credentials_enc")) and not creds
    kb = db.query_one("SELECT name FROM knowledge_bases WHERE id = ?", (row.get("kb_id"),)) or {}
    return {
        "id": row["id"], "kb_id": row["kb_id"], "kb_name": kb.get("name") or "",
        "provider": row["provider"], "name": row["name"], "config": cfg,
        "credentials_masked": mask_credentials(creds), "has_credentials": bool(creds),
        "credentials_error": cred_error,
        "credential_fields": sorted(creds.keys()),
        "sync_cron": row.get("sync_cron") or "", "enabled": bool(row.get("enabled")),
        "last_sync_at": row.get("last_sync_at"), "last_sync_status": row.get("last_sync_status"),
        "last_sync_error": row.get("last_sync_error"), "next_sync_at": row.get("next_sync_at"),
        "created_at": row["created_at"], "updated_at": row["updated_at"],
    }


@router.get("")
def list_sources(user: dict = Depends(auth.require_admin)):
    rows = db.query("SELECT * FROM data_sources ORDER BY created_at DESC")
    return {"sources": [_serialize(r) for r in rows]}


@router.post("")
def create_source(body: SourceCreate, user: dict = Depends(auth.require_admin)):
    if body.provider not in ("yuque", "feishu", "tencent_docs"):
        raise HTTPException(400, "provider 仅支持 yuque / feishu / tencent_docs")
    kb = db.query_one("SELECT id FROM knowledge_bases WHERE id = ?", (body.kb_id,))
    if not kb:
        raise HTTPException(404, "知识库不存在")
    sid = db.uid("src")
    now = db.now_iso()
    db.execute(
        """INSERT INTO data_sources (id, kb_id, provider, name, credentials_enc, config_json, sync_cron, enabled, created_at, updated_at, next_sync_at)
           VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
        (sid, body.kb_id, body.provider, body.name.strip() or body.provider, encrypt_credentials(body.credentials),
         db.json_dump(body.config), body.sync_cron, 1 if body.enabled else 0, now, now,
         jobs.next_run_time(body.sync_cron) if body.sync_cron else None),
    )
    row = db.query_one("SELECT * FROM data_sources WHERE id = ?", (sid,))
    return {"source": _serialize(row)}


def _oauth_fail(msg: str, fmt: str):
    if fmt == "json":
        raise HTTPException(400, msg)
    return RedirectResponse(f"{config.FRONTEND_URL}/admin/sources?oauth=tencent&status=error&message={urllib.parse.quote(msg)}")


@router.get("/oauth/tencent_docs/start")
def tencent_oauth_start(request: Request, source_id: str, user: dict = Depends(auth.require_admin)):
    src = db.query_one("SELECT * FROM data_sources WHERE id = ?", (source_id,))
    if not src or src["provider"] != "tencent_docs":
        raise HTTPException(404, "腾讯文档数据源不存在")
    cfg = db.json_load(src.get("config_json"), {}) or {}
    callback = cfg.get("oauth_redirect_uri") or str(request.base_url).rstrip("/") + "/api/sources/oauth/tencent_docs/callback"
    creds = decrypt_credentials(src.get("credentials_enc") or "")
    from ..connectors.tencent_docs import TencentDocsConnector
    connector = TencentDocsConnector(creds, cfg)
    # 签名 + 一次性 nonce 的 state，防止授权 CSRF / 凭证替换（R-03）
    nonce = secrets.token_urlsafe(12)
    state = auth.sign_blob({"sid": source_id, "uid": user["id"], "nonce": nonce}, ttl=600)
    db.set_meta(f"oauth_pending_{nonce}", db.json_dump({"sid": source_id, "uid": user["id"]}))
    return {
        "authorize_url": connector.oauth_authorize_url(callback, state=state),
        "redirect_uri": callback,
        "state": state,
    }


@router.get("/oauth/tencent_docs/callback")
def tencent_oauth_callback(code: str = "", state: str = "", error: str = "", format: str = ""):
    if error or not code:
        return _oauth_fail(error or "缺少授权 code", format)
    payload = auth.verify_blob(state or "")
    if not payload:
        return _oauth_fail("授权 state 无效或已过期，请重新发起授权", format)
    nonce = payload.get("nonce") or ""
    pending = db.json_load(db.get_meta(f"oauth_pending_{nonce}"), None)
    if not pending or pending.get("sid") != payload.get("sid"):
        return _oauth_fail("授权 state 已被使用或不匹配，请重新发起授权", format)
    db.execute("DELETE FROM app_meta WHERE key = ?", (f"oauth_pending_{nonce}",))
    source_id = payload.get("sid")
    src = db.query_one("SELECT * FROM data_sources WHERE id = ?", (source_id,))
    if not src or src["provider"] != "tencent_docs":
        return _oauth_fail("腾讯文档数据源不存在", format)
    cfg = db.json_load(src.get("config_json"), {}) or {}
    creds = decrypt_credentials(src.get("credentials_enc") or "")
    from ..connectors.tencent_docs import TencentDocsConnector
    connector = TencentDocsConnector(creds, cfg)
    redirect_uri = cfg.get("oauth_redirect_uri") or "http://127.0.0.1:8787/api/sources/oauth/tencent_docs/callback"
    try:
        tokens = connector.exchange_code(code, redirect_uri)
        creds.update({k: v for k, v in tokens.items() if v})
        db.execute("UPDATE data_sources SET credentials_enc=?, updated_at=? WHERE id=?", (encrypt_credentials(creds), db.now_iso(), source_id))
        auth.audit("oauth_bound", user_id=payload.get("uid") or "", detail=f"source={source_id}")
        if format == "json":
            return {"ok": True, "source_id": source_id, "tokens_saved": True}
        return RedirectResponse(f"{config.FRONTEND_URL}/admin/sources?oauth=tencent&status=ok&source_id={urllib.parse.quote(source_id)}")
    except Exception as exc:
        return _oauth_fail(str(exc), format)


@router.patch("/{source_id}")
def patch_source(source_id: str, body: SourcePatch, user: dict = Depends(auth.require_admin)):
    src = db.query_one("SELECT * FROM data_sources WHERE id = ?", (source_id,))
    if not src:
        raise HTTPException(404, "数据源不存在")
    fields, params = [], []
    if body.kb_id is not None:
        if not db.query_one("SELECT id FROM knowledge_bases WHERE id = ?", (body.kb_id,)):
            raise HTTPException(404, "知识库不存在")
        fields.append("kb_id = ?"); params.append(body.kb_id)
    if body.name is not None:
        fields.append("name = ?"); params.append(body.name.strip() or src["name"])
    if body.credentials is not None:
        old = decrypt_credentials(src.get("credentials_enc") or "")
        merged = {**old, **{k: v for k, v in body.credentials.items() if v not in (None, "")}}
        fields.append("credentials_enc = ?"); params.append(encrypt_credentials(merged))
    if body.config is not None:
        fields.append("config_json = ?"); params.append(db.json_dump(body.config))
    if body.sync_cron is not None:
        fields.append("sync_cron = ?"); params.append(body.sync_cron)
        fields.append("next_sync_at = ?"); params.append(jobs.next_run_time(body.sync_cron) if body.sync_cron else None)
    if body.enabled is not None:
        fields.append("enabled = ?"); params.append(1 if body.enabled else 0)
    if not fields:
        return {"source": _serialize(src)}
    fields.append("updated_at = ?"); params.append(db.now_iso()); params.append(source_id)
    db.execute(f"UPDATE data_sources SET {', '.join(fields)} WHERE id = ?", params)
    return {"source": _serialize(db.query_one("SELECT * FROM data_sources WHERE id = ?", (source_id,)))}


@router.delete("/{source_id}")
def delete_source(source_id: str, user: dict = Depends(auth.require_admin)):
    src = db.query_one("SELECT id FROM data_sources WHERE id = ?", (source_id,))
    if not src:
        raise HTTPException(404, "数据源不存在")
    db.execute("DELETE FROM data_sources WHERE id = ?", (source_id,))
    return {"ok": True}


@router.post("/{source_id}/test")
def test_source(source_id: str, user: dict = Depends(auth.require_admin)):
    try:
        return sync_engine.test_source(source_id)
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


@router.post("/{source_id}/sync")
def sync_source(source_id: str, body: Optional[dict] = None, user: dict = Depends(auth.require_admin)):
    src = db.query_one("SELECT * FROM data_sources WHERE id = ?", (source_id,))
    if not src:
        raise HTTPException(404, "数据源不存在")
    force = bool((body or {}).get("force"))
    job_id = jobs.submit_job(
        "source_sync",
        lambda jid: sync_engine.sync_source(source_id, jid, force=force),
        kb_id=src.get("kb_id"), source_id=source_id, created_by=user["id"], detail=f"同步 {src['name']}",
    )
    return {"jobId": job_id, "job": jobs.get_job(job_id)}


@integrations_router.post("/url")
def ingest_url(body: UrlImportRequest, user: dict = Depends(auth.require_admin)):
    if not body.url.strip():
        raise HTTPException(400, "请输入文档链接")
    if not db.query_one("SELECT id FROM knowledge_bases WHERE id = ?", (body.kb_id,)):
        raise HTTPException(404, "知识库不存在")
    job_id = jobs.submit_job(
        "url_import",
        lambda jid: sync_engine.import_url(body.url.strip(), body.kb_id, body.strategy, body.source_id, jid),
        kb_id=body.kb_id, source_id=body.source_id, created_by=user["id"], detail=body.url[:180],
    )
    return {"jobId": job_id, "job": jobs.get_job(job_id)}
