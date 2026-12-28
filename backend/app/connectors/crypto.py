import base64
import json
import logging
import secrets

from .. import config, db, tenant

logger = logging.getLogger(__name__)
TENANT_PREFIX = "tntv1:"


def _fernet():
    from cryptography.fernet import Fernet
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF

    raw = config.APP_SECRET_KEY or db.get_meta("app_secret_key")
    if not raw:
        raw = secrets.token_urlsafe(48)
        db.set_meta("app_secret_key", raw)
        logger.warning(
            "APP_SECRET_KEY 未设置：已生成随机主密钥并存入数据库（与密文同库，仅防明文列泄露）。"
            "生产请通过环境变量或 KMS 提供 APP_SECRET_KEY（R-13）。")
    hkdf = HKDF(algorithm=hashes.SHA256(), length=32, salt=b"rag-studio-v3", info=b"credentials")
    key = base64.urlsafe_b64encode(hkdf.derive(raw.encode("utf-8")))
    return Fernet(key)


def encrypt_credentials(data: dict, tenant_id: str | None = None) -> str:
    """默认按当前租户派生 HKDF 子密钥加密（前缀 `tntv1:`），实现租户间密文隔离。"""
    if not data:
        return ""
    tid = (tenant_id or tenant.current_tenant_id()).strip() or tenant.DEFAULT_TENANT_ID
    try:
        return TENANT_PREFIX + encrypt_for_tenant(data, tid)
    except Exception as exc:
        logger.error("credential encryption failed: %s", exc)
        raise


def decrypt_credentials(token: str, tenant_id: str | None = None) -> dict:
    """优先识别 `tntv1:` 租户密文并校验租户子密钥；无前缀密文平滑回退存量全局密钥解密。"""
    if not token:
        return {}
    if token.startswith(TENANT_PREFIX):
        tid = (tenant_id or tenant.current_tenant_id()).strip() or tenant.DEFAULT_TENANT_ID
        return decrypt_for_tenant(token[len(TENANT_PREFIX):], tid)
    try:
        raw = _fernet().decrypt(token.encode("ascii"))
        return json.loads(raw.decode("utf-8"))
    except Exception as exc:
        logger.warning("credential decryption failed: %s", exc)
        return {}


def _fernet_for_tenant(tenant_id: str):
    """按租户通过 HKDF 派生独立 Fernet 子密钥，避免单租户泄露波及全局。"""
    from cryptography.fernet import Fernet
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF

    raw = config.APP_SECRET_KEY or db.get_meta("app_secret_key")
    if not raw:
        raw = secrets.token_urlsafe(48)
        db.set_meta("app_secret_key", raw)
    info = f"tenant:{tenant_id or 'tnt_default'}".encode("utf-8")
    hkdf = HKDF(algorithm=hashes.SHA256(), length=32, salt=b"rag-studio-tenant", info=info)
    key = base64.urlsafe_b64encode(hkdf.derive(raw.encode("utf-8")))
    return Fernet(key)


def encrypt_for_tenant(data: dict, tenant_id: str) -> str:
    if not data:
        return ""
    raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
    return _fernet_for_tenant(tenant_id).encrypt(raw).decode("ascii")


def decrypt_for_tenant(token: str, tenant_id: str) -> dict:
    if not token:
        return {}
    try:
        raw = _fernet_for_tenant(tenant_id).decrypt(token.encode("ascii"))
        return json.loads(raw.decode("utf-8"))
    except Exception as exc:
        logger.warning("tenant credential decryption failed (tenant=%s): %s", tenant_id, exc)
        return {}


def mask_credentials(data: dict) -> str:
    if not data:
        return "未配置"
    first_key = next(iter(data.keys()))
    val = str(data.get(first_key) or "")
    tail = val[-4:] if len(val) > 4 else "****"
    return f"{first_key}: ****{tail}"


def rotate_master_key(new_raw: str) -> dict:
    """用新主密钥重加密存量凭证与模型配置（R-13，兼容历史全局密文与 `tntv1:` 租户密文）。"""
    if not new_raw:
        raise ValueError("new_raw 不能为空")
    old_global = _fernet()
    rows = db.query("SELECT id, credentials_enc FROM data_sources")
    tid = tenant.current_tenant_id()
    old_tenant = _fernet_for_tenant(tid)

    def _decrypt_old(tok: str) -> dict:
        if tok.startswith(TENANT_PREFIX):
            raw = old_tenant.decrypt(tok[len(TENANT_PREFIX):].encode("ascii"))
        else:
            raw = old_global.decrypt(tok.encode("ascii"))
        return json.loads(raw.decode("utf-8"))

    config.APP_SECRET_KEY = new_raw
    db.set_meta("app_secret_key", new_raw)
    n = 0
    for r in rows:
        if not r["credentials_enc"]:
            continue
        data = _decrypt_old(r["credentials_enc"])
        db.execute("UPDATE data_sources SET credentials_enc=? WHERE id=?", (encrypt_credentials(data, tid), r["id"]))
        n += 1
    from .. import model_config
    tok = db.get_meta(model_config.META_KEY)
    if tok:
        data = _decrypt_old(tok)
        db.set_meta(model_config.META_KEY, encrypt_credentials(data, tid))
    return {"sources": n, "model_config": bool(tok)}
