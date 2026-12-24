from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from typing import Optional

from .. import auth, db

router = APIRouter(prefix="/api/users", tags=["users"])


class UserCreate(BaseModel):
    username: str
    display_name: str = ""
    password: str
    role: str = "member"
    department: str = ""


class UserPatch(BaseModel):
    display_name: Optional[str] = None
    password: Optional[str] = None
    role: Optional[str] = None
    department: Optional[str] = None
    status: Optional[str] = None


def _last_admin_check(target_id: str, new_role: str = None, new_status: str = None):
    target = db.query_one("SELECT * FROM users WHERE id = ?", (target_id,))
    if not target:
        raise HTTPException(404, "用户不存在")
    if target["role"] == "admin" and (new_role == "member" or new_status == "disabled"):
        others = db.query_one(
            "SELECT COUNT(*) AS n FROM users WHERE role='admin' AND status='active' AND id != ?", (target_id,)
        )["n"]
        if others == 0:
            raise HTTPException(400, "至少需要保留一个启用状态的管理员")


@router.get("")
def list_users(user: dict = Depends(auth.require_admin)):
    rows = db.query("SELECT * FROM users ORDER BY created_at ASC")
    return {"users": [auth.public_user(r) for r in rows]}


@router.post("")
def create_user(body: UserCreate, user: dict = Depends(auth.require_admin)):
    username = body.username.strip()
    if not username or len(username) < 2:
        raise HTTPException(400, "用户名至少 2 个字符")
    ok, msg = auth.validate_password(body.password)
    if not ok:
        raise HTTPException(400, msg)
    if body.role not in ("admin", "member"):
        raise HTTPException(400, "角色仅支持 admin / member")
    if db.query_one("SELECT id FROM users WHERE username = ?", (username,)):
        raise HTTPException(409, "用户名已存在")
    now = db.now_iso()
    uid = db.uid("usr")
    db.execute(
        """INSERT INTO users (id, username, display_name, password_hash, role, department, status, created_at, updated_at)
           VALUES (?,?,?,?,?,?,?,?,?)""",
        (uid, username, body.display_name.strip() or username, auth.hash_password(body.password), body.role,
         body.department.strip(), "active", now, now),
    )
    return {"user": auth.public_user(db.query_one("SELECT * FROM users WHERE id = ?", (uid,)))}


@router.patch("/{user_id}")
def patch_user(user_id: str, body: UserPatch, user: dict = Depends(auth.require_admin)):
    target = db.query_one("SELECT * FROM users WHERE id = ?", (user_id,))
    if not target:
        raise HTTPException(404, "用户不存在")
    new_role = body.role if body.role in ("admin", "member") else None
    new_status = body.status if body.status in ("active", "disabled") else None
    _last_admin_check(user_id, new_role, new_status)
    fields, params = [], []
    if body.display_name is not None:
        fields.append("display_name = ?"); params.append(body.display_name.strip() or target["username"])
    if body.department is not None:
        fields.append("department = ?"); params.append(body.department.strip())
    if new_role:
        fields.append("role = ?"); params.append(new_role)
    if new_status:
        fields.append("status = ?"); params.append(new_status)
    if body.password:
        ok, msg = auth.validate_password(body.password)
        if not ok:
            raise HTTPException(400, msg)
        fields.append("password_hash = ?"); params.append(auth.hash_password(body.password))
        auth.bump_token_version(user_id)
        auth.audit("password_reset_by_admin", username=target["username"], user_id=user_id)
    if not fields:
        return {"user": auth.public_user(target)}
    fields.append("updated_at = ?"); params.append(db.now_iso()); params.append(user_id)
    db.execute(f"UPDATE users SET {', '.join(fields)} WHERE id = ?", params)
    return {"user": auth.public_user(db.query_one("SELECT * FROM users WHERE id = ?", (user_id,)))}


@router.delete("/{user_id}")
def delete_user(user_id: str, user: dict = Depends(auth.require_admin)):
    target = db.query_one("SELECT * FROM users WHERE id = ?", (user_id,))
    if not target:
        raise HTTPException(404, "用户不存在")
    _last_admin_check(user_id, new_role="member")
    db.execute("DELETE FROM users WHERE id = ?", (user_id,))
    db.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
    return {"ok": True}
