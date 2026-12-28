import json

import pytest
import respx
import httpx

from app import auth, config, db, ingest, agent
from app.connectors import url_parser
from app.connectors.crypto import encrypt_credentials, decrypt_credentials, mask_credentials
from app.connectors.feishu import FeishuConnector
from app.connectors.tencent_docs import TencentDocsConnector
from app.connectors.yuque import YuqueConnector
from .conftest import auth_headers, ADMIN_PASSWORD


def _login_member(client, admin_token, username="member1", password="MemberPass123!"):
    r = client.post("/api/users", headers=auth_headers(admin_token), json={
        "username": username, "display_name": "测试员工", "password": password, "role": "member", "department": "测试部",
    })
    assert r.status_code == 200, r.text
    user = r.json()["user"]
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return user, r.json()["token"]


def test_health_requires_no_auth(client):
    r = client.get("/api/health")
    assert r.status_code == 200
    assert r.json()["status"] == "online"


def test_auth_and_rbac(client, admin_token):
    client.cookies.clear()
    assert client.get("/api/stats").status_code == 401
    assert client.post("/api/auth/login", json={"username": "admin", "password": "wrong"}).status_code == 401
    me = client.get("/api/auth/me", headers=auth_headers(admin_token))
    assert me.status_code == 200 and me.json()["user"]["role"] == "admin"

    user, mt = _login_member(client, admin_token, username="rbac_user", password="MemberPass123!")
    assert client.get("/api/stats", headers=auth_headers(mt)).status_code == 403
    assert client.get("/api/chunks", headers=auth_headers(mt)).status_code == 403
    assert client.post("/api/retrieval", headers=auth_headers(mt), json={"query": "test"}).status_code == 403

    kb = client.post("/api/kbs", headers=auth_headers(admin_token), json={
        "slug": "rbac-secret-kb", "name": "机密库", "visibility": "restricted",
        "classification": "L3", "allow_external_llm": False,
    })
    assert kb.status_code == 200
    kb = kb.json()["knowledgeBase"]
    assert kb["allow_external_llm"] == 0
    kbs_member = [k["slug"] for k in client.get("/api/kbs", headers=auth_headers(mt)).json()["knowledgeBases"]]
    assert "rbac-secret-kb" not in kbs_member

    r = client.post("/api/chat", headers=auth_headers(mt), json={"message": "机密问题", "kbIds": [kb["id"]]})
    assert r.status_code == 403

    put = client.put(f"/api/kbs/{kb['id']}/permissions", headers=auth_headers(admin_token), json={
        "permissions": [{"user_id": user["id"], "permission": "read"}]
    })
    assert put.status_code == 200
    kbs_member = [k["slug"] for k in client.get("/api/kbs", headers=auth_headers(mt)).json()["knowledgeBases"]]
    assert "rbac-secret-kb" in kbs_member

    # session isolation: member session cannot be read by admin (own sessions only)
    s = client.post("/api/sessions", headers=auth_headers(mt), json={"title": "成员会话", "kbIds": ["kb_default"]})
    assert s.status_code == 200
    sid = s.json()["session"]["id"]
    assert client.get(f"/api/sessions/{sid}", headers=auth_headers(admin_token)).status_code == 403
    assert client.get(f"/api/sessions/{sid}", headers=auth_headers(mt)).status_code == 200
    client.delete(f"/api/sessions/{sid}", headers=auth_headers(mt))


def test_path_traversal_and_error_sanitizing(client, admin_token):
    with pytest.raises(ValueError):
        ingest.ingest_buffer("../../evil.exe", b"abc", kb="default", strategy="auto")
    # direct path traversal name is reduced to basename and stored safely
    doc = ingest.ingest_buffer("../../safe.md", b"# Safe\n\ncontent for safe path test", kb="default", strategy="structure")
    assert doc["name"] == "safe.md"
    assert doc["path"] == f"tenants/tnt_default/uploads/{doc['id']}.md"
    assert ".." not in doc["path"].split("/")
    ingest.delete_document(doc["id"])

    from app.main import app
    from fastapi import HTTPException

    def boom():
        raise RuntimeError("secret internal details")

    app.add_api_route("/api/_boom_test", boom)
    r = client.get("/api/_boom_test")
    assert r.status_code == 500
    body = r.json()
    assert body["error"].startswith("服务器内部错误 (参考码:")
    assert "secret internal details" not in body["error"]


def test_rag_fts5_chat_and_evidence_guard(client, admin_token):
    content = "# 玄武运维制度\n\n## 一、巡检\n\n玄武巡检规定每周五进行全量备份，负责人为赵宁。\n\n| 项目 | 值 |\n| --- | --- |\n| 周期 | 每周五 |\n| 负责人 | 赵宁 |"
    r = client.post("/api/documents/upload", headers=auth_headers(admin_token), data={"kb_id": "kb_default", "strategy": "auto"},
                    files=[("files", ("xuanwu.md", content.encode(), "text/markdown"))])
    assert r.status_code == 202
    jid = r.json()["jobIds"][0]
    import time
    job = {}
    for _ in range(60):
        job = client.get(f"/api/jobs/{jid}", headers=auth_headers(admin_token)).json()["job"]
        if job.get("status") in ("succeeded", "failed"):
            break
        time.sleep(0.1)
    assert job["status"] == "succeeded" and job["doc_id"]
    doc_id = job["doc_id"]
    try:
        # FTS5 BM25 query
        ret = client.post("/api/retrieval", headers=auth_headers(admin_token), json={"query": "玄武巡检什么时候备份", "topK": 5, "kbIds": ["kb_default"]})
        assert ret.status_code == 200
        body = ret.json()
        assert body["bm25Engine"] == "fts5"
        assert body["hits"][0]["docId"] == doc_id
        assert body["hits"][0]["kbName"] == "默认知识库"

        # chat SSE and citation
        r = client.post("/api/chat", headers=auth_headers(admin_token), json={"message": "玄武巡检负责人是谁？", "kbIds": ["kb_default"]})
        assert r.status_code == 200
        text = r.text
        assert "event: session" in text and "event: done" in text
        done_block = [b for b in text.split("\n\n") if b.startswith("event: done")][0]
        done = json.loads(done_block.split("data: ", 1)[1])
        assert done["sources"]
        assert done["generator"] == "extractive"
        assert done["citedNumbers"]

        # evidence guard: unrelated question refused and no sources exposed
        r2 = client.post("/api/chat", headers=auth_headers(admin_token), json={"message": "今天上海天气怎么样？", "kbIds": ["kb_default"]})
        assert "今天上海天气" in r2.text
        blocks = [b for b in r2.text.split("\n\n") if b.startswith("event: done")]
        done2 = json.loads(blocks[0].split("data: ", 1)[1])
        assert done2["sources"] == []

        # disable chunk -> excluded from retrieval
        chunks = client.get(f"/api/chunks?doc={doc_id}&pageSize=50", headers=auth_headers(admin_token)).json()["chunks"]
        cid = chunks[0]["id"]
        old_content = chunks[0]["content"]
        p = client.patch(f"/api/chunks/{cid}", headers=auth_headers(admin_token), json={"enabled": False})
        assert p.status_code == 200
        assert p.json()["chunk"]["content"] == old_content
        ret2 = client.post("/api/retrieval", headers=auth_headers(admin_token), json={"query": "玄武巡检", "topK": 5, "kbIds": ["kb_default"]})
        assert all(h["chunkId"] != cid for h in ret2.json()["hits"])
        # editing content re-embeds and updates FTS5
        p2 = client.patch(f"/api/chunks/{cid}", headers=auth_headers(admin_token), json={"content": "朱雀巡检规定每周六执行，负责人为林雪。", "enabled": True})
        assert p2.status_code == 200
        ret3 = client.post("/api/retrieval", headers=auth_headers(admin_token), json={"query": "朱雀巡检负责人", "topK": 5, "kbIds": ["kb_default"]})
        assert any(h["chunkId"] == cid for h in ret3.json()["hits"])
    finally:
        client.delete(f"/api/documents/{doc_id}", headers=auth_headers(admin_token))


def test_sensitive_data_not_sent_to_external_llm(monkeypatch):
    monkeypatch.setattr(config, "LLM_ALLOW_SENSITIVE_EXTERNAL", False)
    monkeypatch.setattr(config, "LLM_BASE_URL", "https://api.openai.com/v1")
    hit = {"allowExternalLlm": False, "classification": "L3"}
    assert agent._sensitive_blocked([hit]) is True
    monkeypatch.setattr(config, "LLM_BASE_URL", "http://127.0.0.1:11434/v1")
    assert agent._sensitive_blocked([hit]) is False
    monkeypatch.setattr(config, "LLM_BASE_URL", "https://api.openai.com/v1")
    monkeypatch.setattr(config, "LLM_ALLOW_SENSITIVE_EXTERNAL", True)
    assert agent._sensitive_blocked([hit]) is False


def test_crypto_url_parser_and_scheduler():
    enc = encrypt_credentials({"token": "secret-token-1234"})
    assert enc and "secret-token-1234" not in enc
    assert decrypt_credentials(enc) == {"token": "secret-token-1234"}
    assert "****1234" in mask_credentials({"token": "secret-token-1234"})

    y = url_parser.parse_source_url("https://www.yuque.com/team/repo/doc-slug")
    assert y["provider"] == "yuque" and y["slug"] == "doc-slug"
    f = url_parser.parse_source_url("https://abc.feishu.cn/wiki/wikcn123")
    assert f["provider"] == "feishu" and f["kind"] == "wiki"
    t = url_parser.parse_source_url("https://docs.qq.com/sheet/abc123")
    assert t["provider"] == "tencent_docs" and t["doc_type"] == "sheet"

    from app import jobs
    assert jobs.next_run_time("interval:120").endswith("Z")
    assert jobs.next_run_time("0 * * * *").endswith("Z")


@respx.mock
def test_yuque_connector_mock():
    base = "https://www.yuque.com/api/v2"
    respx.get(f"{base}/user").mock(return_value=httpx.Response(200, json={"data": {"login": "demo"}}))
    respx.get(f"{base}/users/demo/repos").mock(return_value=httpx.Response(200, json={"data": [{"name": "Demo", "namespace": "demo/repo", "description": "d"}]}))
    respx.get(f"{base}/repos/demo/repo/toc").mock(return_value=httpx.Response(200, json={"data": [{"uuid": "1", "title": "Doc", "slug": "doc1", "updated_at": "2026-01-01", "content_updated_at": "v1"}]}))
    respx.get(f"{base}/repos/demo/repo/docs/doc1").mock(return_value=httpx.Response(200, json={"data": {
        "title": "Doc", "body": "# Doc\n\n<!-- lake -->\n:::info\nhello\n:::\n\ntext", "updated_at": "2026-01-01", "content_updated_at": "v1"
    }}))
    conn = YuqueConnector({"token": "t"}, {"space_id": "demo/repo", "ocr_images": False})
    assert conn.test_connection()["ok"] is True
    assert conn.list_spaces()[0].space_id == "demo/repo"
    docs = conn.list_documents("demo/repo", {"ocr_images": False})
    assert docs[0].external_id == "doc1"
    remote = conn.fetch_document("doc1", docs[0])
    assert "# Doc" in remote.markdown and "hello" in remote.markdown and "lake" not in remote.markdown


@respx.mock
def test_feishu_connector_blocks_mock():
    base = "https://open.feishu.cn/open-apis"
    respx.post(f"{base}/auth/v3/tenant_access_token/internal").mock(return_value=httpx.Response(200, json={
        "code": 0, "tenant_access_token": "tok", "expire": 7200
    }))
    blocks = {"items": [
        {"block_id": "page", "block_type": 1, "children": ["h1", "p1", "tbl"]},
        {"block_id": "h1", "block_type": 3, "heading1": {"elements": [{"text_run": {"content": "标题"}}]}},
        {"block_id": "p1", "block_type": 2, "text": {"elements": [{"text_run": {"content": "正文"}}]}},
        {"block_id": "tbl", "block_type": 31, "table": {"cells": ["c1", "c2", "c3", "c4"], "property": {"row_size": 2, "column_size": 2}}},
        {"block_id": "c1", "block_type": 32, "children": []},
        {"block_id": "c2", "block_type": 32, "children": []},
        {"block_id": "c3", "block_type": 32, "children": []},
        {"block_id": "c4", "block_type": 32, "children": []},
    ], "has_more": False}
    respx.get(f"{base}/docx/v1/documents/doc123/blocks").mock(return_value=httpx.Response(200, json={"code": 0, "data": blocks}))
    conn = FeishuConnector({"app_id": "a", "app_secret": "b"}, {"ocr_images": False})
    remote = conn.fetch_document("doc123", None)
    assert "# 标题" in remote.markdown and "正文" in remote.markdown and "|" in remote.markdown


def test_tencent_docs_url_parse():
    conn = TencentDocsConnector({"access_token": "x"})
    space, meta = conn.parse_url("https://docs.qq.com/doc/DT123")
    assert space == "root" and meta["doc_id"] == "DT123" and meta["doc_type"] == "doc"


def test_llm_compose_keeps_all_prefetch_sources_and_sensitive_guard(monkeypatch):
    hit1 = {
        "chunkId": "c1", "docId": "d1", "docName": "制度A", "ext": "md", "kbId": "kb_default", "kbName": "默认知识库",
        "page": 1, "section": "一", "sectionPath": "一", "type": "text", "protected": False, "tokens": 10,
        "content": "内容一", "scores": {"final": 1, "finalNorm": 1, "vector": 0.9, "bm25": 10, "rrf": 0.03},
        "ranks": {"vector": 1, "bm25": 1}, "coverage": 0.5, "allowExternalLlm": True, "classification": "L2",
    }
    hit2 = {**hit1, "chunkId": "c2", "docId": "d2", "docName": "制度B", "content": "内容二"}
    state = {"question": "测试", "intent": {"id": "general", "label": "综合问答"}, "picked": [hit1, hit2], "trace": [], "history": []}
    monkeypatch.setattr(agent.llm, "llm_enabled", lambda: True)
    monkeypatch.setattr(agent.llm, "llm_model", lambda: "mock-model")
    monkeypatch.setattr(agent.llm, "build_messages", lambda q, sources, history, use_memory: [{"role": "user", "content": str(len(sources))}])
    monkeypatch.setattr(config, "LLM_ALLOW_SENSITIVE_EXTERNAL", False)
    monkeypatch.setattr(config, "LLM_BASE_URL", "http://127.0.0.1:11434/v1")
    out = agent._node_compose(state)
    assert out["use_llm"] is True and out["generator"] == "llm"
    assert len(out["sources"]) == 2 and [s["n"] for s in out["sources"]] == [1, 2]
    assert out["llm_messages"][0]["content"] == "2"

    # L3 + external LLM must be blocked and fall back to local extractive answer
    sensitive_hit = {**hit1, "allowExternalLlm": False, "classification": "L3"}
    monkeypatch.setattr(config, "LLM_BASE_URL", "https://api.openai.com/v1")
    out2 = agent._node_compose({**state, "picked": [sensitive_hit]})
    assert out2["use_llm"] is False and out2["generator"] == "extractive"
    assert "安全提示" in out2["answer"]
