"""G-01 开放 API + API Key 测试。"""
import json

import pytest

from app import auth, config, db, ingest, ratelimit
from .conftest import auth_headers


def _seed(name, content):
    return ingest.ingest_buffer(name, content.encode(), kb="default", strategy="structure")


def _create_key(client, admin_token, **kw):
    payload = {"name": kw.pop("name", "测试 Key"), "scopes": kw.pop("scopes", ["retrieval", "chat"]), **kw}
    r = client.post("/api/admin/api-keys", headers=auth_headers(admin_token), json=payload)
    assert r.status_code == 200, r.text
    return r.json()


def _bearer(secret):
    return {"Authorization": f"Bearer {secret}"}


def test_key_lifecycle_and_masking(client, admin_token):
    created = _create_key(client, admin_token, name="生命周期", rateLimit=30)
    kid, secret = created["key"]["id"], created["secret"]
    assert secret.startswith("rk-") and len(secret) == 35
    try:
        keys = client.get("/api/admin/api-keys", headers=auth_headers(admin_token)).json()["keys"]
        row = next(k for k in keys if k["id"] == kid)
        assert "key_hash" not in row and secret not in json.dumps(row)
        assert row["masked"].startswith("rk-") and row["rate_limit"] == 30
        # 轮换：旧 key 失效，新 key 可用
        doc = _seed("open-lifecycle.md", "# 开放接口\n\n开放接口专用条款：麒麟系统每周巡检。")
        try:
            rotated = client.post(f"/api/admin/api-keys/{kid}/rotate", headers=auth_headers(admin_token)).json()
            new_secret = rotated["secret"]
            assert client.post("/api/v1/retrieval", headers=_bearer(secret), json={"query": "麒麟巡检"}).status_code == 401
            r = client.post("/api/v1/retrieval", headers=_bearer(new_secret), json={"query": "麒麟系统巡检"})
            assert r.status_code == 200 and r.json()["hits"]
            # 停用
            client.patch(f"/api/admin/api-keys/{kid}", headers=auth_headers(admin_token), json={"enabled": False})
            assert client.post("/api/v1/retrieval", headers=_bearer(new_secret), json={"query": "x"}).status_code == 401
        finally:
            ingest.delete_document(doc["id"])
    finally:
        client.delete(f"/api/admin/api-keys/{kid}", headers=auth_headers(admin_token))


def test_key_validation(client, admin_token):
    for bad in ({"scopes": ["admin"]}, {"scopes": []}, {"rateLimit": 9999}, {"kbIds": ["kb_nope"]}, {"name": ""}):
        r = client.post("/api/admin/api-keys", headers=auth_headers(admin_token),
                        json={"name": "非法", "scopes": ["retrieval"], **bad})
        assert r.status_code == 400, bad


def test_scope_and_kb_enforcement(client, admin_token):
    doc = _seed("open-scope.md", "# 范围测试\n\n范围测试专用条款：白泽对账每日一次。")
    restricted = client.post("/api/kbs", headers=auth_headers(admin_token), json={
        "slug": "open-restricted", "name": "受限库", "visibility": "restricted", "classification": "L2"}).json()["knowledgeBase"]
    created = _create_key(client, admin_token, scopes=["retrieval"], kbIds=["kb_default"])
    kid, secret = created["key"]["id"], created["secret"]
    try:
        # scope：retrieval-only 不能 chat
        assert client.post("/api/v1/chat", headers=_bearer(secret), json={"message": "白泽对账"}).status_code == 403
        # KB 范围：请求受限库 403
        assert client.post("/api/v1/retrieval", headers=_bearer(secret),
                           json={"query": "白泽", "kbIds": [restricted["id"]]}).status_code == 403
        # 默认范围 = 授权库
        r = client.post("/api/v1/retrieval", headers=_bearer(secret), json={"query": "白泽对账频率"})
        assert r.status_code == 200 and r.json()["hits"]
        kbs = client.get("/api/v1/kbs", headers=_bearer(secret)).json()["knowledgeBases"]
        assert [k["id"] for k in kbs] == ["kb_default"]
        docs = client.get("/api/v1/documents", headers=_bearer(secret)).json()["documents"]
        assert any(d["id"] == doc["id"] for d in docs)
        # 空 kbIds 的 key = 全部 public（不含 restricted）
        pub = _create_key(client, admin_token, name="公共范围", scopes=["read"])
        try:
            kbs2 = client.get("/api/v1/kbs", headers=_bearer(pub["secret"])).json()["knowledgeBases"]
            assert restricted["id"] not in [k["id"] for k in kbs2]
        finally:
            client.delete(f"/api/admin/api-keys/{pub['key']['id']}", headers=auth_headers(admin_token))
    finally:
        ingest.delete_document(doc["id"])
        client.delete(f"/api/admin/api-keys/{kid}", headers=auth_headers(admin_token))
        client.delete(f"/api/kbs/{restricted['id']}", headers=auth_headers(admin_token))


def test_open_chat_sync_and_logging(client, admin_token):
    doc = _seed("open-chat.md", "# 开放问答\n\n开放问答专用条款：玄武备份每日一次，保留三十天。")
    created = _create_key(client, admin_token, scopes=["chat"])
    kid, secret = created["key"]["id"], created["secret"]
    try:
        r = client.post("/api/v1/chat", headers=_bearer(secret), json={"message": "玄武备份频率和保留期"})
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["answer"] and body["sources"] and body["generator"] == "extractive"
        assert body["latencyMs"] >= 0
        # 日志归属 apikey
        logs = client.get("/api/logs?limit=5", headers=auth_headers(admin_token)).json()["logs"]
        assert any(l.get("user_id") == f"apikey:{kid}" for l in logs)
        # 空消息 / 超长
        assert client.post("/api/v1/chat", headers=_bearer(secret), json={"message": ""}).status_code == 400
        assert client.post("/api/v1/chat", headers=_bearer(secret), json={"message": "x" * 4001}).status_code == 400
    finally:
        ingest.delete_document(doc["id"])
        client.delete(f"/api/admin/api-keys/{kid}", headers=auth_headers(admin_token))


def test_open_api_auth_failures(client, admin_token):
    assert client.post("/api/v1/retrieval", json={"query": "x"}).status_code == 401
    assert client.post("/api/v1/retrieval", headers=_bearer("rk-" + "0" * 32), json={"query": "x"}).status_code == 401
    assert client.post("/api/v1/retrieval", headers={"X-API-Key": "bad"}, json={"query": "x"}).status_code == 401
    # 过期 key
    created = _create_key(client, admin_token, name="过期", expiresDays=1)
    kid = created["key"]["id"]
    try:
        db.execute("UPDATE api_keys SET expires_at = '2000-01-01T00:00:00.000Z' WHERE id = ?", (kid,))
        assert client.post("/api/v1/retrieval", headers=_bearer(created["secret"]), json={"query": "x"}).status_code == 401
    finally:
        client.delete(f"/api/admin/api-keys/{kid}", headers=auth_headers(admin_token))


def test_open_api_rate_limit(client, admin_token):
    created = _create_key(client, admin_token, name="限流", rateLimit=1)
    kid, secret = created["key"]["id"], created["secret"]
    was = ratelimit.ENABLED
    ratelimit.ENABLED = True
    try:
        assert client.post("/api/v1/retrieval", headers=_bearer(secret), json={"query": "第一次"}).status_code == 200
        r = client.post("/api/v1/retrieval", headers=_bearer(secret), json={"query": "第二次"})
        assert r.status_code == 429
    finally:
        ratelimit.ENABLED = was
        client.delete(f"/api/admin/api-keys/{kid}", headers=auth_headers(admin_token))


def test_key_admin_requires_admin(client, admin_token):
    client.post("/api/users", headers=auth_headers(admin_token), json={
        "username": "open_member", "display_name": "开放测试", "password": "MemberPass123!", "role": "member", "department": "测试部"})
    mt = client.post("/api/auth/login", json={"username": "open_member", "password": "MemberPass123!"}).json()["token"]
    assert client.get("/api/admin/api-keys", headers=auth_headers(mt)).status_code == 403
    assert client.post("/api/admin/api-keys", headers=auth_headers(mt), json={"name": "x", "scopes": ["retrieval"]}).status_code == 403
