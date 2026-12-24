import json
import time

import httpx
import pytest
import respx

from app import config, db, model_config
from .conftest import auth_headers


@pytest.fixture(autouse=True)
def restore_model_config():
    old = model_config.get_effective_settings()
    old_enabled = config.LLM_ENABLED
    old_meta = db.get_meta(model_config.META_KEY)
    try:
        yield
    finally:
        model_config.apply_settings(old)
        config.LLM_ENABLED = old_enabled
        if old_meta is None:
            db.execute("DELETE FROM app_meta WHERE key = ?", (model_config.META_KEY,))
        else:
            db.set_meta(model_config.META_KEY, old_meta)


def _member_headers(client, admin_token, username):
    password = "MemberPass123!"
    r = client.post("/api/users", headers=auth_headers(admin_token), json={
        "username": username, "display_name": "模型配置测试员", "password": password,
        "role": "member", "department": "测试部",
    })
    if r.status_code == 200:
        client.post("/api/auth/login", json={"username": username, "password": password})
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return auth_headers(r.json()["token"])


def test_health_reports_runtime(client):
    r = client.get("/api/health")
    assert r.status_code == 200
    runtime = r.json()["runtime"]
    assert runtime["llmMode"] in ("llm", "extractive")
    assert runtime["embeddingProvider"] in ("hash", "openai")


def test_model_config_rbac_and_secret_masking(client, admin_token):
    client.cookies.clear()
    member = _member_headers(client, admin_token, "mc_member")
    assert client.get("/api/model-config", headers=member).status_code == 403
    assert client.put("/api/model-config", headers=member, json={"llm": {"model": "x"}}).status_code == 403
    assert client.post("/api/model-config/test", headers=member, json={"target": "llm"}).status_code == 403

    r = client.get("/api/model-config", headers=auth_headers(admin_token))
    assert r.status_code == 200
    body = r.json()
    assert {"settings", "runtime", "rebuild"} <= set(body.keys())

    put = client.put("/api/model-config", headers=auth_headers(admin_token), json={
        "llm": {
            "enabled_mode": "auto", "base_url": "https://mock.local/v1", "model": "mock-model",
            "api_key": "sk-super-secret-9876", "temperature": 0, "timeout": 30,
            "context_chars": 8000, "allow_sensitive_external": False,
        },
    })
    assert put.status_code == 200, put.text
    data = put.json()
    assert data["settings"]["llm"]["api_key_configured"] is True
    assert data["settings"]["llm"]["api_key_masked"] == "****9876"
    assert "sk-super-secret-9876" not in put.text
    assert data["runtime"]["llmMode"] == "llm"
    assert data["runtime"]["llmModel"] == "mock-model"
    assert config.LLM_ENABLED is True
    assert config.LLM_TEMPERATURE == 0.0
    assert data["embeddingRebuildStarted"] is False

    # 留空 API Key 不会覆盖已保存的密钥
    put2 = client.put("/api/model-config", headers=auth_headers(admin_token), json={
        "llm": {"model": "mock-model-2", "api_key": ""},
    })
    assert put2.status_code == 200
    assert config.LLM_API_KEY == "sk-super-secret-9876"

    # 显式清除密钥
    put3 = client.put("/api/model-config", headers=auth_headers(admin_token), json={
        "llm": {"clear_api_key": True},
    })
    assert put3.status_code == 200
    assert config.LLM_API_KEY == ""
    assert put3.json()["settings"]["llm"]["api_key_configured"] is False
    assert put3.json()["runtime"]["llmMode"] == "extractive"


def test_model_config_persists_encrypted(client, admin_token):
    put = client.put("/api/model-config", headers=auth_headers(admin_token), json={
        "llm": {"base_url": "http://127.0.0.1:9999/v1", "model": "persist-model", "api_key": "sk-persist-key-4321"},
    })
    assert put.status_code == 200, put.text
    raw = db.get_meta(model_config.META_KEY)
    assert raw and "sk-persist-key-4321" not in raw

    config.LLM_MODEL = "changed-in-memory"
    config.LLM_API_KEY = ""
    assert model_config.load_saved_config() is True
    assert config.LLM_MODEL == "persist-model"
    assert config.LLM_API_KEY == "sk-persist-key-4321"


def test_model_config_test_connection(client, admin_token):
    with respx.mock(assert_all_called=False) as mock:
        mock.post("https://mock.local/v1/chat/completions").mock(
            return_value=httpx.Response(200, json={"choices": [{"message": {"content": "pong"}}]})
        )
        r = client.post("/api/model-config/test", headers=auth_headers(admin_token), json={
            "target": "llm",
            "overrides": {"base_url": "https://mock.local/v1", "model": "mock-model", "api_key": "sk-test"},
        })
    assert r.status_code == 200, r.text
    assert r.json()["ok"] is True
    assert r.json()["sample"] == "pong"

    r2 = client.post("/api/model-config/test", headers=auth_headers(admin_token), json={
        "target": "embedding", "overrides": {"provider": "hash"},
    })
    assert r2.status_code == 200 and r2.json()["ok"] is True

    r3 = client.post("/api/model-config/test", headers=auth_headers(admin_token), json={"target": "unknown"})
    assert r3.status_code == 400


def test_embedding_change_triggers_rebuild(client, admin_token):
    base = client.put("/api/model-config", headers=auth_headers(admin_token), json={"embedding": {"provider": "hash"}})
    assert base.status_code == 200 and base.json()["embeddingRebuildStarted"] is False

    same = client.put("/api/model-config", headers=auth_headers(admin_token), json={"embedding": {"provider": "hash"}})
    assert same.status_code == 200 and same.json()["embeddingRebuildStarted"] is False

    changed = client.put("/api/model-config", headers=auth_headers(admin_token), json={"embedding": {"provider": "auto"}})
    assert changed.status_code == 200
    assert changed.json()["embeddingRebuildStarted"] is True

    for _ in range(120):
        st = model_config.get_rebuild_state()
        if not st["running"]:
            break
        time.sleep(0.05)
    st = model_config.get_rebuild_state()
    assert st["running"] is False
    assert st["error"] == ""
    assert st["progress"] == 100


def test_chat_uses_configured_llm_and_streams_answer(client, admin_token):
    content = "# 星河报销制度\n\n## 住宿标准\n\n星河制度规定一线城市住宿标准为每晚 680 元。"
    up = client.post("/api/documents/upload", headers=auth_headers(admin_token), data={"kb_id": "kb_default", "strategy": "auto"},
                     files=[("files", ("xinghe.md", content.encode(), "text/markdown"))])
    assert up.status_code == 202, up.text
    jid = up.json()["jobIds"][0]
    doc_id = None
    for _ in range(120):
        job = client.get(f"/api/jobs/{jid}", headers=auth_headers(admin_token)).json()["job"]
        if job.get("status") in ("succeeded", "failed"):
            doc_id = job.get("doc_id")
            assert job["status"] == "succeeded", job
            break
        time.sleep(0.05)
    assert doc_id

    saved = client.put("/api/model-config", headers=auth_headers(admin_token), json={
        "llm": {
            "enabled_mode": "auto", "base_url": "https://mock.local/v1", "model": "mock-llm",
            "api_key": "sk-mock-1234", "temperature": 0.1, "timeout": 20,
        },
    })
    assert saved.status_code == 200 and saved.json()["runtime"]["llmMode"] == "llm"

    stream_body = (
        'data: {"choices":[{"delta":{"content":"一线城市住宿标准为每晚 680 元"}}]}\n\n'
        'data: {"choices":[{"delta":{"content":" [1]。"}}]}\n\n'
        'data: [DONE]\n\n'
    )
    try:
        with respx.mock(assert_all_called=False) as mock:
            mock.post("https://mock.local/v1/chat/completions").mock(
                return_value=httpx.Response(200, text=stream_body, headers={"content-type": "text/event-stream"})
            )
            r = client.post("/api/chat", headers=auth_headers(admin_token), json={
                "message": "星河制度一线城市住宿标准是多少？", "kbIds": ["kb_default"],
            })
        assert r.status_code == 200, r.text
        assert "一线城市住宿标准为每晚 680 元" in r.text
        done_block = [b for b in r.text.split("\n\n") if b.startswith("event: done")][0]
        done = json.loads(done_block.split("data: ", 1)[1])
        assert done["generator"] == "llm"
        assert done["model"] == "mock-llm"
        assert done["sources"]
        assert done["citedNumbers"] == [1]
        assert done["latencyMs"] >= done["retrievalMs"] >= 0
        assert "680" in done["answer"]
        session = client.get(f"/api/sessions/{done['sessionId']}", headers=auth_headers(admin_token)).json()["session"]
        last = session["messages"][-1]
        assert last["meta"]["citedNumbers"] == [1]
        assert last["meta"]["latencyMs"] >= last["meta"]["retrievalMs"]
    finally:
        client.delete(f"/api/documents/{doc_id}", headers=auth_headers(admin_token))


def test_partial_section_save_preserves_other_sections(client, admin_token):
    first = client.put("/api/model-config", headers=auth_headers(admin_token), json={
        "llm": {"model": "keep-llm"}, "embedding": {"provider": "hash"},
    })
    assert first.status_code == 200, first.text
    assert first.json()["embeddingRebuildStarted"] is False

    r = client.put("/api/model-config", headers=auth_headers(admin_token), json={
        "reranker": {"provider": "none", "top_n": 17},
    })
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["settings"]["llm"]["model"] == "keep-llm"
    assert body["settings"]["reranker"]["top_n"] == 17
    assert body["savedAt"]

    got = client.get("/api/model-config", headers=auth_headers(admin_token)).json()
    assert got["settings"]["llm"]["model"] == "keep-llm"
    assert got["settings"]["reranker"]["top_n"] == 17
    assert got["savedAt"] == body["savedAt"]
