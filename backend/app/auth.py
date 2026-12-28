import base64
import hashlib
import hmac
import json
import logging
import re
import secrets
import time
from typing import Optional

from fastapi import Depends, HTTPException, Request

from . import config, db, tenant

logger = logging.getLogger("ragagent.auth")
PBKDF2_ITERATIONS = 200_000
TOKEN_COOKIE = "rag_token"


def _b64e(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64d(s: str) -> bytes:
    pad = "=" * (-len(s) % 4)
    return base64.urlsafe_b64decode(s + pad)


def hash_password(password: str, iterations: int = PBKDF2_ITERATIONS) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    return f"pbkdf2_sha256${iterations}${_b64e(salt)}${_b64e(digest)}"


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, iters, salt_b64, hash_b64 = stored.split("$")
        if scheme != "pbkdf2_sha256":
            return False
        salt = _b64d(salt_b64)
        expected = _b64d(hash_b64)
        digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, int(iters))
        return hmac.compare_digest(digest, expected)
    except Exception:
        return False


def _auth_secret() -> bytes:
    if config.AUTH_SECRET:
        return config.AUTH_SECRET.encode("utf-8")
    secret = db.get_meta("auth_secret")
    if not secret:
        secret = secrets.token_urlsafe(48)
        db.set_meta("auth_secret", secret)
    return secret.encode("utf-8")


def create_token(user: dict) -> str:
    payload = {
        "sub": user["id"],
        "role": user["role"],
        "tid": user.get("tenant_id") or tenant.current_tenant_id(),
        "ver": int(user.get("token_version") or 0),
        "exp": int(time.time()) + config.AUTH_TOKEN_DAYS * 86400,
    }
    body = _b64e(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    sig = _b64e(hmac.new(_auth_secret(), body.encode("ascii"), hashlib.sha256).digest())
    return f"{body}.{sig}"


def verify_token(token: str) -> Optional[dict]:
    try:
        body, sig = token.split(".", 1)
        expected = _b64e(hmac.new(_auth_secret(), body.encode("ascii"), hashlib.sha256).digest())
        if not hmac.compare_digest(sig, expected):
            return None
        payload = json.loads(_b64d(body).decode("utf-8"))
        if int(payload.get("exp", 0)) < int(time.time()):
            return None
        return payload
    except Exception:
        return None


WEAK_PASSWORDS = {"password123", "admin12345", "1234567890", "qwerty1234", "staff12345"}


def validate_password(password: str) -> tuple[bool, str]:
    pw = password or ""
    if len(pw) < 10:
        return False, "密码至少 10 位"
    if pw.lower() in WEAK_PASSWORDS:
        return False, "密码过于常见，请更换"
    if not re.search(r"[A-Za-z]", pw) or not re.search(r"\d", pw):
        return False, "密码需同时包含字母与数字"
    return True, ""


def bump_token_version(user_id: str) -> int:
    row = db.query_one("SELECT token_version FROM users WHERE id = ?", (user_id,))
    ver = int((row or {}).get("token_version") or 0) + 1
    db.execute("UPDATE users SET token_version=?, updated_at=? WHERE id=?", (ver, db.now_iso(), user_id))
    return ver


def audit(event: str, username: str = "", user_id: str = "", ip: str = "", detail: str = ""):
    try:
        db.execute(
            "INSERT INTO auth_audit (id, username, user_id, event, ip, detail, created_at) VALUES (?,?,?,?,?,?,?)",
            (db.uid("aud"), username, user_id, event, ip, str(detail)[:500], db.now_iso()),
        )
    except Exception:
        logger.warning("auth audit write failed: %s", event)


def sign_blob(data: dict, ttl: int = 600) -> str:
    payload = dict(data)
    payload["exp"] = int(time.time()) + ttl
    body = _b64e(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    sig = _b64e(hmac.new(_auth_secret(), body.encode("ascii"), hashlib.sha256).digest())
    return f"{body}.{sig}"


def verify_blob(token: str) -> Optional[dict]:
    try:
        body, sig = token.split(".", 1)
        expected = _b64e(hmac.new(_auth_secret(), body.encode("ascii"), hashlib.sha256).digest())
        if not hmac.compare_digest(sig, expected):
            return None
        payload = json.loads(_b64d(body).decode("utf-8"))
        if int(payload.get("exp", 0)) < int(time.time()):
            return None
        return payload
    except Exception:
        return None


def public_user(row: dict) -> dict:
    return {
        "id": row["id"],
        "username": row["username"],
        "display_name": row["display_name"],
        "role": row["role"],
        "department": row.get("department") or "",
        "status": row["status"],
        "last_login_at": row.get("last_login_at"),
        "created_at": row.get("created_at"),
    }


def ensure_bootstrap_users():
    count = db.query_one("SELECT COUNT(*) AS n FROM users")["n"]
    admin = None
    if count == 0:
        username = config.ADMIN_USERNAME or "admin"
        password = config.ADMIN_PASSWORD
        if not password:
            password = secrets.token_urlsafe(12)
            logger.warning("================================================================")
            logger.warning("初始管理员账号: %s   密码: %s", username, password)
            logger.warning("请立即登录并修改密码（或通过 ADMIN_PASSWORD 环境变量固定）")
            logger.warning("================================================================")
        now = db.now_iso()
        db.execute(
            """INSERT INTO users (id, username, display_name, password_hash, role, department, status, created_at, updated_at)
               VALUES (?,?,?,?,?,?,?,?,?)""",
            (db.uid("usr"), username, "系统管理员", hash_password(password), "admin", "信息中心", "active", now, now),
        )
    admin = db.query_one("SELECT * FROM users WHERE role = 'admin' AND status = 'active' ORDER BY created_at ASC LIMIT 1")
    if config.SEED_DEMO_USERS:
        if not db.query_one("SELECT id FROM users WHERE username = 'staff'"):
            now = db.now_iso()
            db.execute(
                """INSERT INTO users (id, username, display_name, password_hash, role, department, status, created_at, updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?)""",
                (db.uid("usr"), "staff", "演示员工", hash_password("StaffDemo123!"), "member", "产品部", "active", now, now),
            )
    if admin:
        # Legacy sessions / logs belong to the initial admin.
        db.execute("UPDATE sessions SET user_id = ? WHERE user_id IS NULL OR user_id = ''", (admin["id"],))
        db.execute("UPDATE query_logs SET user_id = ? WHERE user_id IS NULL OR user_id = ''", (admin["id"],))
    return admin


def _token_from_request(request: Request) -> Optional[str]:
    auth_header = request.headers.get("authorization") or request.headers.get("Authorization")
    if auth_header and auth_header.lower().startswith("bearer "):
        return auth_header[7:].strip()
    cookie = request.cookies.get(TOKEN_COOKIE)
    if cookie:
        return cookie
    return None


def _enforce_tenant_binding(request: Request, bound_tenant_id: Optional[str]):
    """校验客户端显式传入的 X-Tenant-Id / ?tenant= 必须与凭证所属租户一致，防改头跨租户越权。"""
    expected = (bound_tenant_id or "").strip() or tenant.DEFAULT_TENANT_ID
    explicit = bool(getattr(request.state, "tenant_explicit", False))
    current = (getattr(request.state, "tenant_id", None) or tenant.current_tenant_id()).strip()
    if explicit and current != expected:
        logger.warning("blocked cross-tenant attempt: header=%s expected=%s path=%s", current, expected, request.url.path)
        raise HTTPException(403, "禁止跨租户访问")
    request.state.tenant_id = expected
    return expected


def get_current_user(request: Request) -> dict:
    token = _token_from_request(request)
    if not token:
        raise HTTPException(401, "未登录或登录已过期")
    payload = verify_token(token)
    if not payload:
        raise HTTPException(401, "登录凭证无效或已过期")
    token_tid = (payload.get("tid") or tenant.DEFAULT_TENANT_ID).strip()
    _enforce_tenant_binding(request, token_tid)
    user = db.query_one("SELECT * FROM users WHERE id = ?", (payload.get("sub"),))
    if not user or user.get("status") != "active":
        raise HTTPException(401, "账号不存在或已停用")
    user_tid = (user.get("tenant_id") or token_tid or tenant.DEFAULT_TENANT_ID).strip()
    if user_tid != token_tid:
        raise HTTPException(403, "登录凭证租户不匹配，请重新登录")
    _enforce_tenant_binding(request, user_tid)
    if int(payload.get("ver") or 0) != int(user.get("token_version") or 0):
        raise HTTPException(401, "登录凭证已失效，请重新登录")
    out = public_user(user)
    out["tenant_id"] = user_tid
    return out


def get_optional_user(request: Request) -> Optional[dict]:
    try:
        return get_current_user(request)
    except HTTPException:
        return None


def require_admin(user: dict = Depends(get_current_user)) -> dict:
    if user.get("role") != "admin":
        raise HTTPException(403, "需要管理员权限")
    return user


def allowed_kb_ids(user: dict) -> list[str]:
    if user.get("role") == "admin":
        return [r["id"] for r in db.query("SELECT id FROM knowledge_bases ORDER BY created_at ASC")]
    rows = db.query(
        """SELECT DISTINCT kb.id FROM knowledge_bases kb
           LEFT JOIN kb_permissions p ON p.kb_id = kb.id AND p.user_id = ?
           WHERE kb.visibility = 'public' OR p.user_id IS NOT NULL
           ORDER BY kb.created_at ASC""",
        (user["id"],),
    )
    return [r["id"] for r in rows]


def resolve_kb_scope(user: dict, requested: Optional[list[str]] = None) -> list[str]:
    allowed = allowed_kb_ids(user)
    if not requested:
        return allowed
    allowed_set = set(allowed)
    return [kb for kb in requested if kb in allowed_set]


def ensure_kb_access(user: dict, kb_id: str, manage: bool = False):
    if user.get("role") == "admin":
        return
    if manage:
        raise HTTPException(403, "需要管理员权限")
    if kb_id not in allowed_kb_ids(user):
        raise HTTPException(403, "无权访问该知识库")


def kb_summaries(user: dict) -> list[dict]:
    kb_ids = allowed_kb_ids(user)
    if not kb_ids:
        return []
    marks = ",".join("?" for _ in kb_ids)
    rows = db.query(
        f"""SELECT kb.*, (SELECT COUNT(*) FROM documents d WHERE d.kb_id = kb.id) AS doc_count,
                   (SELECT COUNT(*) FROM chunks c JOIN documents d ON d.id = c.doc_id WHERE d.kb_id = kb.id) AS chunk_count,
                   (SELECT COUNT(*) FROM kb_permissions p WHERE p.kb_id = kb.id) AS member_count
            FROM knowledge_bases kb WHERE kb.id IN ({marks}) ORDER BY kb.created_at ASC""",
        kb_ids,
    )
    for r in rows:
        r["sample_questions"] = db.json_load(r.get("sample_questions"), []) or []
        r["retrieval_config"] = db.json_load(r.get("retrieval_config"), {}) or {}
    return rows


# ---------------------------------------------------------------- 开放 API Key（G-01）

def hash_api_key(raw: str) -> str:
    return hashlib.sha256((raw or "").encode()).hexdigest()


def get_api_key(request: Request) -> dict:
    authz = request.headers.get("authorization") or ""
    raw = authz[7:].strip() if authz.lower().startswith("bearer ") else ""
    if not raw:
        raw = (request.headers.get("x-api-key") or "").strip()
    if not raw.startswith("rk-"):
        raise HTTPException(401, "缺少或非法 API Key（Authorization: Bearer rk-…）")
    row = db.query_one("SELECT * FROM api_keys WHERE key_hash = ?", (hash_api_key(raw),))
    if not row or not row.get("enabled"):
        raise HTTPException(401, "API Key 不存在或已停用")
    if row.get("expires_at") and row["expires_at"] < db.now_iso():
        raise HTTPException(401, "API Key 已过期")
    _enforce_tenant_binding(request, row.get("tenant_id") or tenant.current_tenant_id())
    row["scopes"] = db.json_load(row.get("scopes"), []) or []
    row["kb_ids"] = db.json_load(row.get("kb_ids"), []) or []
    db.execute("UPDATE api_keys SET last_used_at = ?, use_count = use_count + 1 WHERE id = ?", (db.now_iso(), row["id"]))
    return row


def api_key_allowed_kbs(key: dict) -> list[str]:
    """显式授权列表 = 精确范围（可含 restricted）；空 = 全部 public 库。"""
    if key.get("kb_ids"):
        marks = ",".join("?" for _ in key["kb_ids"])
        rows = db.query(f"SELECT id FROM knowledge_bases WHERE id IN ({marks})", key["kb_ids"])
        found = {r["id"] for r in rows}
        return [k for k in key["kb_ids"] if k in found]
    return [r["id"] for r in db.query("SELECT id FROM knowledge_bases WHERE visibility = 'public' ORDER BY created_at ASC")]


def require_api_scope(scope: str):
    def dep(key: dict = Depends(get_api_key)) -> dict:
        if scope not in key.get("scopes", []):
            raise HTTPException(403, f"API Key 缺少 {scope} 权限")
        return key
    return dep
