"""评审修复回归用例（R-01 ~ R-42 中可自动化部分）。"""
import json
import time

import httpx
import pytest
import respx

from app import agent, auth, config, db, ingest, jobs, llm, model_config, ratelimit, retrieval, vector_store
from app.connectors.crypto import decrypt_credentials, encrypt_credentials, rotate_master_key
from .conftest import auth_headers


def _mk_kb(client, admin_token, slug, classification="L2", allow=True):
    r = client.post("/api/kbs", headers=auth_headers(admin_token), json={
        "slug": slug, "name": slug, "visibility": "public",
        "classification": classification, "allow_external_llm": allow,
    })
    assert r.status_code == 200, r.text
    return r.json()["knowledgeBase"]


def _upload(client, admin_token, kb_id, name, content):
    r = client.post("/api/documents/upload", headers=auth_headers(admin_token),
                    data={"kb_id": kb_id, "strategy": "auto"},
                    files=[("files", (name, content.encode(), "text/markdown"))])
    assert r.status_code == 202, r.text
    jid = r.json()["jobIds"][0]
    for _ in range(120):
        job = client.get(f"/api/jobs/{jid}", headers=auth_headers(admin_token)).json()["job"]
        if job["status"] in ("succeeded", "failed", "interrupted"):
            break
        time.sleep(0.05)
    assert job["status"] == "succeeded", job
    return job["doc_id"]


def test_r01_history_sensitive_scrubbed_before_external_llm(client, admin_token, monkeypatch):
    secret_kb = _mk_kb(client, admin_token, "r01-secret", "L3", False)
    _upload(client, admin_token, secret_kb["id"], "r01-secret.md", "# 机密\n\n代号 XQ-771 的预算为 900 万元。")
    open_kb = _mk_kb(client, admin_token, "r01-open", "L2", True)
    _upload(client, admin_token, open_kb["id"], "r01-open.md", "# 公开\n\n会议室预约提前 1 天。")
    monkeypatch.setattr(config, "LLM_ENABLED", True)
    monkeypatch.setattr(config, "LLM_API_KEY", "sk-test")
    monkeypatch.setattr(config, "LLM_BASE_URL", "https://api.openai.com/v1")
    monkeypatch.setattr(config, "LLM_ALLOW_SENSITIVE_EXTERNAL", False)

    p1 = agent.prepare_answer("代号 XQ-771 的预算是多少？", kb_ids=[secret_kb["id"]])
    assert p1["generator"] == "extractive"  # 密级阻断
    sid = p1.get("sessionId") or agent.create_session("r01", kb_ids=[open_kb["id"]])
    from app.agent import persist_turn
    turn = persist_turn(sid, "代号 XQ-771 的预算是多少？", p1)
    sid = turn["sessionId"]
    p2 = agent.prepare_answer("会议室预约要提前多久？", session_id=sid, kb_ids=[open_kb["id"]])
    assert p2["use_llm"] is True
    blob = json.dumps(p2["llm_messages"], ensure_ascii=False)
    assert "XQ-771" not in blob and "900 万元" not in blob
    assert "历史回答涉及受限知识库" in blob


def test_r02_login_rate_limit_and_lockout(client, admin_token, monkeypatch):
    monkeypatch.setattr(ratelimit, "ENABLED", True)
    monkeypatch.setattr(ratelimit, "LOGIN_RATE", 2)
    monkeypatch.setattr(ratelimit, "LOGIN_LOCK_FAILURES", 3)
    ratelimit.reset()
    try:
        codes = [client.post("/api/auth/login", json={"username": "admin", "password": "wrong"}).status_code for _ in range(3)]
        assert codes[-1] == 429
        ratelimit.reset()
        monkeypatch.setattr(ratelimit, "LOGIN_RATE", 100)
        for _ in range(3):
            client.post("/api/auth/login", json={"username": "admin", "password": "wrong"})
        r = client.post("/api/auth/login", json={"username": "admin", "password": "TestAdminPass123!"})
        assert r.status_code == 429  # 锁定期内正确密码也拒绝
        rows = db.query("SELECT event FROM auth_audit ORDER BY created_at DESC LIMIT 5")
        assert any(r["event"] == "login_locked" for r in rows)
    finally:
        ratelimit.reset()
        monkeypatch.setattr(ratelimit, "ENABLED", False)


def test_r03_oauth_state_signed_single_use(client, admin_token):
    r = client.post("/api/sources", headers=auth_headers(admin_token), json={
        "kb_id": "kb_default", "provider": "tencent_docs", "name": "r03", "credentials": {"client_id": "x", "client_secret": "y"},
    })
    sid = r.json()["source"]["id"]
    start = client.get(f"/api/sources/oauth/tencent_docs/start?source_id={sid}", headers=auth_headers(admin_token)).json()
    state = start["state"]
    assert state != sid and "." in state
    bad = client.get(f"/api/sources/oauth/tencent_docs/callback?code=c&state={sid}&format=json")
    assert bad.status_code == 400
    tampered = state[:-4] + ("aaaa" if not state.endswith("aaaa") else "bbbb")
    assert client.get(f"/api/sources/oauth/tencent_docs/callback?code=c&state={tampered}&format=json").status_code == 400
    with respx.mock(assert_all_called=False) as mock:
        mock.post(url__regex=r".*oauth.*token.*").mock(return_value=httpx.Response(200, json={"access_token": "t", "refresh_token": "r"}))
        mock.post(url__regex=r".*").mock(return_value=httpx.Response(200, json={"access_token": "t", "refresh_token": "r"}))
        ok = client.get(f"/api/sources/oauth/tencent_docs/callback?code=c&state={state}&format=json")
        assert ok.status_code == 200, ok.text
        replay = client.get(f"/api/sources/oauth/tencent_docs/callback?code=c&state={state}&format=json")
        assert replay.status_code == 400
    client.delete(f"/api/sources/{sid}", headers=auth_headers(admin_token))


def test_r04_reasoning_only_stream_raises():
    async def run():
        body = 'data: {"choices":[{"delta":{"reasoning_content":"思考中"}}]}\n\ndata: [DONE]\n\n'
        with respx.mock(assert_all_called=False) as mock:
            mock.post("https://api.openai.com/v1/chat/completions").mock(
                return_value=httpx.Response(200, text=body, headers={"content-type": "text/event-stream"}))
            chunks = []
            with pytest.raises(RuntimeError):
                async for c in llm.stream_answer([{"role": "user", "content": "hi"}]):
                    chunks.append(c)
            assert chunks == []
    import asyncio
    asyncio.run(run())


def test_r05_env_file_loaded_before_paths(tmp_path):
    (tmp_path / ".env").write_text(f"DATA_DIR={tmp_path / 'custom-data'}\n", encoding="utf-8")
    import os
    old = os.environ.pop("DATA_DIR", None)
    old_db = os.environ.pop("DB_PATH", None)
    try:
        data, upload, dbp = config.bootstrap(tmp_path)
        assert data == (tmp_path / "custom-data").resolve()
        assert dbp == (tmp_path / "custom-data" / "rag.db").resolve()
    finally:
        os.environ.pop("DATA_DIR", None)
        os.environ.pop("DB_PATH", None)
        if old:
            os.environ["DATA_DIR"] = old
        if old_db:
            os.environ["DB_PATH"] = old_db


def test_r06_job_recovery_and_retry(client, admin_token):
    jid = jobs.create_job("reindex", doc_id="doc_missing", detail="r06")
    jobs.update_job(jid, status="running")
    n = jobs.recover_interrupted_jobs()
    assert n >= 1
    assert jobs.get_job(jid)["status"] == "interrupted"
    r = client.post(f"/api/jobs/{jid}/retry", headers=auth_headers(admin_token))
    assert r.status_code == 200 and r.json()["jobId"] != jid
    up = jobs.create_job("upload", detail="r06-upload")
    jobs.update_job(up, status="interrupted")
    assert client.post(f"/api/jobs/{up}/retry", headers=auth_headers(admin_token)).status_code == 400


def test_r07_hybrid_does_not_full_load(monkeypatch, client, admin_token):
    _upload(client, admin_token, "kb_default", "r07.md", "# 检索\n\n混合检索避免全量回表。")
    def boom(*a, **k):
        raise AssertionError("hybrid 路径不应全量 load_chunks")
    monkeypatch.setattr(retrieval, "load_chunks", boom)
    res = retrieval.search("混合检索", top_k=5, mode="hybrid")
    assert res["hits"] and res["counts"]["chunks"] > 0


def test_r10_milvus_lock_fail_fast(monkeypatch):
    class LockErr(Exception):
        pass
    def fake_init(self, provider):
        raise LockErr("another process holds the lock on '/x/milvus.db'")
    monkeypatch.setattr(vector_store.MilvusVectorStore, "__init__", fake_init)
    monkeypatch.setattr(config, "VECTOR_BACKEND", "milvus")
    with pytest.raises(RuntimeError):
        vector_store.create_vector_store(agent.get_embedding_provider())
    monkeypatch.setattr(config, "VECTOR_BACKEND", "auto")
    store = vector_store.create_vector_store(agent.get_embedding_provider())
    assert store.backend == "sqlite"


def test_r11_r12_password_policy_and_revocation(client, admin_token):
    r = client.post("/api/users", headers=auth_headers(admin_token), json={
        "username": "r12user", "display_name": "r12", "password": "short1", "role": "member"})
    assert r.status_code == 400
    r = client.post("/api/users", headers=auth_headers(admin_token), json={
        "username": "r12user", "display_name": "r12", "password": "GoodPass123!", "role": "member"})
    assert r.status_code == 200, r.text
    login = client.post("/api/auth/login", json={"username": "r12user", "password": "GoodPass123!"}).json()
    tok = login["token"]
    me = client.get("/api/auth/me", headers=auth_headers(tok))
    assert me.status_code == 200
    ch = client.post("/api/auth/password", headers=auth_headers(tok),
                     json={"old_password": "GoodPass123!", "new_password": "NewGoodPass123!"})
    assert ch.status_code == 200
    assert client.get("/api/auth/me", headers=auth_headers(tok)).status_code == 401
    tok2 = client.post("/api/auth/login", json={"username": "r12user", "password": "NewGoodPass123!"}).json()["token"]
    assert client.post("/api/auth/logout", headers=auth_headers(tok2)).status_code == 200
    assert client.get("/api/auth/me", headers=auth_headers(tok2)).status_code == 401
    client.delete(f"/api/users/{login['user']['id']}", headers=auth_headers(admin_token))


def test_r13_key_rotation(client, admin_token):
    r = client.post("/api/sources", headers=auth_headers(admin_token), json={
        "kb_id": "kb_default", "provider": "yuque", "name": "r13", "credentials": {"token": "secret-r13"}})
    sid = r.json()["source"]["id"]
    old_key = config.APP_SECRET_KEY
    try:
        res = rotate_master_key("new-master-key-r13")
        assert res["sources"] >= 1
        row = db.query_one("SELECT credentials_enc FROM data_sources WHERE id=?", (sid,))
        assert decrypt_credentials(row["credentials_enc"])["token"] == "secret-r13"
    finally:
        config.APP_SECRET_KEY = old_key
        db.set_meta("app_secret_key", old_key or db.get_meta("app_secret_key"))
        client.delete(f"/api/sources/{sid}", headers=auth_headers(admin_token))


def test_r14_manage_permission_rejected(client, admin_token):
    kb = _mk_kb(client, admin_token, "r14-kb")
    uid = db.query_one("SELECT id FROM users WHERE username='admin'")["id"]
    r = client.put(f"/api/kbs/{kb['id']}/permissions", headers=auth_headers(admin_token),
                   json={"permissions": [{"user_id": uid, "permission": "manage"}]})
    assert r.status_code == 400
    client.delete(f"/api/kbs/{kb['id']}", headers=auth_headers(admin_token))


def test_r19_cron_weekday_range_tz():
    from datetime import datetime, timezone
    now = datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc)  # Wednesday
    nxt = jobs.next_run_time("0 9 * * 1", now)  # next Monday 09:00 UTC
    assert nxt == "2026-12-21T09:00:00Z"
    nxt2 = jobs.next_run_time("*/15 * * * *", now)
    assert nxt2 == "2026-12-16T12:15:00Z"
    nxt3 = jobs.next_run_time("0 9 * * 1", now, tz="Asia/Shanghai")
    assert nxt3 == "2026-12-21T01:00:00Z"  # 09:00 CST = 01:00 UTC
    nxt4 = jobs.next_run_time("0 0 1 * *", now)
    assert nxt4 == "2027-01-01T00:00:00Z"


def test_r20_stream_error_event_and_partial_persist(client, admin_token, monkeypatch):
    _upload(client, admin_token, "kb_default", "r20.md", "# 流式\n\n流式中断也要落库。")
    monkeypatch.setattr(config, "LLM_ENABLED", True)
    monkeypatch.setattr(config, "LLM_API_KEY", "sk-test")
    async def broken(messages, usage_sink=None):
        yield "部分回答"
        raise RuntimeError("boom")
    monkeypatch.setattr(llm, "stream_answer", broken)
    r = client.post("/api/chat", headers=auth_headers(admin_token), json={"message": "流式中断也要落库？", "kbIds": ["kb_default"]})
    assert "event: error" in r.text
    assert "部分回答" in r.text
    sid = json.loads([b for b in r.text.split("\n\n") if b.startswith("event: session")][0].split("data: ", 1)[1])["sessionId"]
    sess = client.get(f"/api/sessions/{sid}", headers=auth_headers(admin_token)).json()["session"]
    assert "部分回答" in sess["messages"][-1]["content"]


def test_r21_r22_regenerate_streams_and_feedback_links_log(client, admin_token):
    _upload(client, admin_token, "kb_default", "r21.md", "# 再生成\n\n重新生成走流式。")
    r = client.post("/api/chat", headers=auth_headers(admin_token), json={"message": "重新生成走流式？", "kbIds": ["kb_default"]})
    done = json.loads([b for b in r.text.split("\n\n") if b.startswith("event: done")][0].split("data: ", 1)[1])
    mid = done["messageId"]
    before = db.query_one("SELECT COUNT(*) AS n FROM messages")["n"]
    rg = client.post(f"/api/messages/{mid}/regenerate", headers=auth_headers(admin_token))
    assert rg.status_code == 200 and "event: delta" in rg.text and "event: done" in rg.text
    assert db.query_one("SELECT COUNT(*) AS n FROM messages")["n"] == before
    fb = client.post(f"/api/messages/{mid}/feedback", headers=auth_headers(admin_token), json={"rating": 1})
    assert fb.status_code == 200
    log = db.query_one("SELECT feedback, message_id FROM query_logs WHERE message_id=?", (mid,))
    assert log and log["feedback"] == 1


def test_r26_table_truncation_keeps_header():
    table = "| 城市 | 标准 |\n| --- | --- |\n" + "\n".join(f"| 城市{i} | {i} 元 |" for i in range(200))
    out = llm._truncate_snippet(table, 300)
    assert out.startswith("| 城市 | 标准 |")
    assert "表格已截断" in out
    assert len(out) <= 340


def test_r29_model_config_audit(client, admin_token):
    r = client.put("/api/model-config", headers=auth_headers(admin_token), json={"llm": {"model": "r29-model"}})
    assert r.status_code == 200
    audit = r.json()["audit"]
    assert audit and audit[0]["actor"] == "admin"
    assert audit[0]["after"]["llm"]["model"] == "r29-model"


def test_r30_metadata_url_blocked(client, admin_token):
    r = client.post("/api/model-config/test", headers=auth_headers(admin_token), json={
        "target": "llm", "overrides": {"base_url": "http://169.254.169.254/v1", "api_key": "x"}})
    assert r.status_code == 200 and r.json()["ok"] is False
    assert "元数据" in r.json()["error"]


def test_r32_stale_flag_on_reindex_failure(client, admin_token, monkeypatch):
    doc_id = _upload(client, admin_token, "kb_default", "r32.md", "# 过期\n\n重建失败保留旧索引。")
    def boom(path, ext):
        raise ValueError("parse broken")
    monkeypatch.setattr(ingest, "parse_file", boom)
    r = client.post(f"/api/documents/{doc_id}/reindex", headers=auth_headers(admin_token), json={})
    assert r.status_code == 422
    row = db.query_one("SELECT status, stale FROM documents WHERE id=?", (doc_id,))
    assert row["status"] == "ready" and row["stale"] == 1
    monkeypatch.undo()
    r2 = client.post(f"/api/documents/{doc_id}/reindex", headers=auth_headers(admin_token), json={})
    assert r2.status_code == 200
    assert db.query_one("SELECT stale FROM documents WHERE id=?", (doc_id,))["stale"] == 0
    client.delete(f"/api/documents/{doc_id}", headers=auth_headers(admin_token))


def test_r39_import_url_requires_explicit_source_when_ambiguous(client, admin_token):
    from app.connectors import sync_engine
    ids = []
    for i in range(2):
        r = client.post("/api/sources", headers=auth_headers(admin_token), json={
            "kb_id": "kb_default", "provider": "yuque", "name": f"r39-{i}", "credentials": {"token": "t"}})
        ids.append(r.json()["source"]["id"])
    with pytest.raises(ValueError):
        sync_engine._find_source_for_provider("yuque")
    for sid in ids:
        client.delete(f"/api/sources/{sid}", headers=auth_headers(admin_token))


def test_r17_r18_r42_pagination_rebuild_request_id(client, admin_token):
    r = client.get("/api/documents?page=1&pageSize=1", headers=auth_headers(admin_token))
    body = r.json()
    assert len(body["documents"]) <= 1 and body["total"] >= 1
    assert r.headers.get("x-request-id")
    rb = client.post("/api/admin/rebuild-fts", headers=auth_headers(admin_token))
    assert rb.status_code == 200 and rb.json()["ok"] is True


def test_r15_concurrent_ingest_different_docs():
    import threading
    results = {}
    def work(i):
        doc = ingest.ingest_buffer(f"r15-{i}.md", f"# 并发{i}\n\n并发入库互不阻塞。".encode(), kb="default")
        results[i] = doc["status"]
    ts = [threading.Thread(target=work, args=(i,)) for i in range(3)]
    [t.start() for t in ts]
    [t.join(timeout=30) for t in ts]
    assert results == {0: "ready", 1: "ready", 2: "ready"}
    for i in range(3):
        row = db.query_one("SELECT id FROM documents WHERE name=?", (f"r15-{i}.md",))
        if row:
            ingest.delete_document(row["id"])
