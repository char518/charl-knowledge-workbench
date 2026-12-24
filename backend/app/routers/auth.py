from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel

from .. import auth, config, db, ratelimit

router = APIRouter(prefix="/api/auth", tags=["auth"])


class LoginRequest(BaseModel):
    username: str
    password: str


def _client_ip(request: Request) -> str:
    fwd = request.headers.get("x-forwarded-for") or ""
    return (fwd.split(",")[0].strip() or (request.client.host if request.client else ""))[:64]


@router.post("/login")
def login(body: LoginRequest, request: Request, response: Response):
    ip = _client_ip(request)
    username = (body.username or "").strip()
    ratelimit.check(f"login:{ip}", ratelimit.LOGIN_RATE, ratelimit.LOGIN_WINDOW, "登录")
    lock_key = f"login-lock:{username.lower()}"
    remain = ratelimit.login_locked(lock_key)
    if remain:
        auth.audit("login_locked", username=username, ip=ip, detail=f"remain={remain}s")
        raise HTTPException(429, f"失败次数过多，账号已临时锁定，请 {remain} 秒后再试")
    user = db.query_one("SELECT * FROM users WHERE username = ?", (username,))
    if not user or not auth.verify_password(body.password, user["password_hash"]):
        n = ratelimit.login_failure(lock_key)
        auth.audit("login_failed", username=username, ip=ip, detail=f"consecutive={n}")
        raise HTTPException(401, "用户名或密码错误")
    if user.get("status") != "active":
        auth.audit("login_disabled", username=username, user_id=user["id"], ip=ip)
        raise HTTPException(403, "账号已停用，请联系管理员")
    ratelimit.login_success(lock_key)
    db.execute("UPDATE users SET last_login_at=?, updated_at=? WHERE id=?", (db.now_iso(), db.now_iso(), user["id"]))
    user = db.query_one("SELECT * FROM users WHERE id = ?", (user["id"],))
    token = auth.create_token(user)
    pu = auth.public_user(user)
    auth.audit("login_success", username=username, user_id=user["id"], ip=ip)
    response.set_cookie(
        key=auth.TOKEN_COOKIE, value=token, httponly=True, samesite="lax", path="/",
        max_age=config.AUTH_TOKEN_DAYS * 86400, secure=config.COOKIE_SECURE,
    )
    return {"user": pu, "token": token, "knowledgeBases": auth.kb_summaries(pu)}


@router.post("/logout")
def logout(request: Request, response: Response):
    user = auth.get_optional_user(request)
    if user:
        auth.bump_token_version(user["id"])
        auth.audit("logout", username=user["username"], user_id=user["id"], ip=_client_ip(request))
    response.delete_cookie(auth.TOKEN_COOKIE, path="/")
    return {"ok": True}


class PasswordChange(BaseModel):
    old_password: str
    new_password: str


@router.post("/password")
def change_password(body: PasswordChange, request: Request, user: dict = Depends(auth.get_current_user)):
    row = db.query_one("SELECT * FROM users WHERE id = ?", (user["id"],))
    if not row or not auth.verify_password(body.old_password, row["password_hash"]):
        auth.audit("password_change_failed", username=user["username"], user_id=user["id"], ip=_client_ip(request))
        raise HTTPException(400, "原密码不正确")
    ok, msg = auth.validate_password(body.new_password)
    if not ok:
        raise HTTPException(400, msg)
    db.execute("UPDATE users SET password_hash=?, updated_at=? WHERE id=?",
               (auth.hash_password(body.new_password), db.now_iso(), user["id"]))
    auth.bump_token_version(user["id"])
    auth.audit("password_changed", username=user["username"], user_id=user["id"], ip=_client_ip(request))
    return {"ok": True, "relogin": True}


@router.get("/me")
def me(user: dict = Depends(auth.get_current_user)):
    return {"user": user, "knowledgeBases": auth.kb_summaries(user)}


@router.get("/session")
def session(request: Request):
    """公开的会话探测接口：未登录返回 200 + authenticated=false，避免登录页控制台出现 401（P2）。"""
    user = auth.get_optional_user(request)
    if not user:
        return {"authenticated": False, "user": None, "knowledgeBases": []}
    return {"authenticated": True, "user": user, "knowledgeBases": auth.kb_summaries(user)}
