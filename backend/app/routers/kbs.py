from typing import Optional
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from .. import auth, db, retrieval

router = APIRouter(prefix="/api/kbs", tags=["knowledge-bases"])


class KBCreate(BaseModel):
    slug: str
    name: str
    description: str = ""
    visibility: str = "public"
    classification: str = "L2"
    allow_external_llm: Optional[bool] = None
    default_strategy: str = "auto"
    sample_questions: list[str] = Field(default_factory=list)
    retrievalConfig: dict = Field(default_factory=dict)
    fallbackText: str = ""


class KBPatch(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    visibility: Optional[str] = None
    classification: Optional[str] = None
    allow_external_llm: Optional[bool] = None
    default_strategy: Optional[str] = None
    sample_questions: Optional[list[str]] = None
    retrievalConfig: Optional[dict] = None
    fallbackText: Optional[str] = None


class PermissionsPut(BaseModel):
    permissions: list[dict] = Field(default_factory=list)


def _kb_public(kb: dict):
    out = dict(kb)
    out["sample_questions"] = db.json_load(out.get("sample_questions"), []) or []
    out["retrieval_config"] = db.json_load(out.get("retrieval_config"), {}) or {}
    out["fallback_text"] = out.get("fallback_text") or ""
    out["doc_count"] = db.query_one("SELECT COUNT(*) AS n FROM documents WHERE kb_id = ?", (out["id"],))["n"]
    out["chunk_count"] = db.query_one(
        "SELECT COUNT(*) AS n FROM chunks c JOIN documents d ON d.id=c.doc_id WHERE d.kb_id = ?", (out["id"],)
    )["n"]
    out["member_count"] = db.query_one("SELECT COUNT(*) AS n FROM kb_permissions WHERE kb_id = ?", (out["id"],))["n"]
    return out


@router.get("")
def list_kbs(user: dict = Depends(auth.get_current_user)):
    return {"knowledgeBases": auth.kb_summaries(user)}


@router.get("/tags")
def list_kb_tags(kbIds: str = "", user: dict = Depends(auth.get_current_user)):
    """返回当前用户可访问知识库下的文档标签统计，供问答端标签筛选使用。"""
    allowed = auth.allowed_kb_ids(user)
    if not allowed:
        return {"tags": []}
    allowed_set = set(allowed)
    req = [k.strip() for k in kbIds.split(",") if k.strip()] if kbIds else []
    scope = [k for k in req if k in allowed_set] if req else allowed
    if not scope:
        return {"tags": []}
    placeholders = ",".join("?" for _ in scope)
    rows = db.query(
        f"SELECT tags FROM documents WHERE status='ready' AND kb_id IN ({placeholders}) AND tags IS NOT NULL AND tags != '[]'",
        scope,
    )
    counts: dict[str, int] = {}
    for r in rows:
        for t in (db.json_load(r.get("tags"), []) or []):
            t = str(t).strip()
            if t:
                counts[t] = counts.get(t, 0) + 1
    items = [{"tag": k, "count": v} for k, v in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))]
    return {"tags": items[:60]}


@router.post("")
def create_kb(body: KBCreate, user: dict = Depends(auth.require_admin)):
    slug = body.slug.strip().lower()
    if not slug or not slug.replace("-", "").replace("_", "").isalnum():
        raise HTTPException(400, "slug 仅支持字母、数字、- 和 _")
    if db.query_one("SELECT id FROM knowledge_bases WHERE slug = ?", (slug,)):
        raise HTTPException(409, "slug 已存在")
    if body.visibility not in ("public", "restricted"):
        raise HTTPException(400, "visibility 仅支持 public / restricted")
    if body.classification not in ("L1", "L2", "L3", "L4"):
        raise HTTPException(400, "classification 仅支持 L1-L4")
    allow = body.allow_external_llm
    if allow is None:
        allow = body.classification not in ("L3", "L4")
    try:
        rcfg = retrieval.normalize_retrieval_config(body.retrievalConfig)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    now = db.now_iso()
    kid = db.uid("kb")
    db.execute(
        """INSERT INTO knowledge_bases
           (id, slug, name, description, visibility, classification, allow_external_llm, default_strategy, sample_questions, retrieval_config, fallback_text, created_at, updated_at)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (kid, slug, body.name.strip() or slug, body.description, body.visibility, body.classification,
         1 if allow else 0, body.default_strategy, db.json_dump(body.sample_questions), db.json_dump(rcfg),
         (body.fallbackText or "")[:500], now, now),
    )
    return {"knowledgeBase": _kb_public(db.query_one("SELECT * FROM knowledge_bases WHERE id = ?", (kid,)))}


@router.patch("/{kb_id}")
def patch_kb(kb_id: str, body: KBPatch, user: dict = Depends(auth.require_admin)):
    kb = db.query_one("SELECT * FROM knowledge_bases WHERE id = ?", (kb_id,))
    if not kb:
        raise HTTPException(404, "知识库不存在")
    fields, params = [], []
    if body.name is not None:
        fields.append("name = ?"); params.append(body.name.strip() or kb["name"])
    if body.description is not None:
        fields.append("description = ?"); params.append(body.description)
    if body.visibility is not None:
        if body.visibility not in ("public", "restricted"):
            raise HTTPException(400, "visibility 仅支持 public / restricted")
        fields.append("visibility = ?"); params.append(body.visibility)
    if body.classification is not None:
        if body.classification not in ("L1", "L2", "L3", "L4"):
            raise HTTPException(400, "classification 仅支持 L1-L4")
        fields.append("classification = ?"); params.append(body.classification)
    if body.allow_external_llm is not None:
        fields.append("allow_external_llm = ?"); params.append(1 if body.allow_external_llm else 0)
    elif body.classification in ("L3", "L4"):
        fields.append("allow_external_llm = ?"); params.append(0)
    if body.default_strategy is not None:
        fields.append("default_strategy = ?"); params.append(body.default_strategy)
    if body.sample_questions is not None:
        fields.append("sample_questions = ?"); params.append(db.json_dump(body.sample_questions))
    if body.retrievalConfig is not None:
        try:
            rcfg = retrieval.normalize_retrieval_config(body.retrievalConfig)
        except ValueError as exc:
            raise HTTPException(400, str(exc))
        fields.append("retrieval_config = ?"); params.append(db.json_dump(rcfg))
    if body.fallbackText is not None:
        fields.append("fallback_text = ?"); params.append(body.fallbackText[:500])
    if not fields:
        return {"knowledgeBase": _kb_public(kb)}
    fields.append("updated_at = ?"); params.append(db.now_iso()); params.append(kb_id)
    db.execute(f"UPDATE knowledge_bases SET {', '.join(fields)} WHERE id = ?", params)
    return {"knowledgeBase": _kb_public(db.query_one("SELECT * FROM knowledge_bases WHERE id = ?", (kb_id,)))}


@router.delete("/{kb_id}")
def delete_kb(kb_id: str, user: dict = Depends(auth.require_admin)):
    kb = db.query_one("SELECT * FROM knowledge_bases WHERE id = ?", (kb_id,))
    if not kb:
        raise HTTPException(404, "知识库不存在")
    if kb_id == "kb_default":
        raise HTTPException(400, "默认知识库不可删除")
    n = db.query_one("SELECT COUNT(*) AS n FROM documents WHERE kb_id = ?", (kb_id,))["n"]
    if n > 0:
        raise HTTPException(400, f"知识库下还有 {n} 份文档，请先迁移或删除文档")
    db.execute("DELETE FROM knowledge_bases WHERE id = ?", (kb_id,))
    return {"ok": True}


@router.get("/{kb_id}/permissions")
def get_permissions(kb_id: str, user: dict = Depends(auth.require_admin)):
    kb = db.query_one("SELECT * FROM knowledge_bases WHERE id = ?", (kb_id,))
    if not kb:
        raise HTTPException(404, "知识库不存在")
    users = [auth.public_user(u) for u in db.query("SELECT * FROM users ORDER BY created_at ASC")]
    perms = db.query("SELECT * FROM kb_permissions WHERE kb_id = ?", (kb_id,))
    return {"knowledgeBase": _kb_public(kb), "users": users, "permissions": perms}


@router.put("/{kb_id}/permissions")
def put_permissions(kb_id: str, body: PermissionsPut, user: dict = Depends(auth.require_admin)):
    kb = db.query_one("SELECT * FROM knowledge_bases WHERE id = ?", (kb_id,))
    if not kb:
        raise HTTPException(404, "知识库不存在")
    now = db.now_iso()
    with db.transaction() as conn:
        conn.execute("DELETE FROM kb_permissions WHERE kb_id = ?", (kb_id,))
        for p in body.permissions:
            uid = p.get("user_id")
            perm = p.get("permission") or "read"
            if perm != "read":
                raise HTTPException(400, "permission 仅支持 read（manage 语义未实现，已移除）")
            if not uid or not conn.execute("SELECT id FROM users WHERE id = ?", (uid,)).fetchone():
                continue
            conn.execute(
                """INSERT INTO kb_permissions (kb_id, user_id, permission, created_at) VALUES (?,?,?,?)
                   ON CONFLICT (kb_id, user_id) DO UPDATE SET permission = excluded.permission, created_at = excluded.created_at""",
                (kb_id, uid, perm, now),
            )
    return {"ok": True, "permissions": db.query("SELECT * FROM kb_permissions WHERE kb_id = ?", (kb_id,))}
