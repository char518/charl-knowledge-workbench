"""G-09 问答体验（高亮/追问/兜底/QA 直接回复）+ G-08 审计与用量测试。"""
import json

import pytest

from app import config, db, ingest, llm
from .conftest import auth_headers


def _seed(name, content, strategy="structure"):
    return ingest.ingest_buffer(name, content.encode(), kb="default", strategy=strategy)


def _done(r):
    return json.loads([b for b in r.text.split("\n\n") if b.startswith("event: done")][0].split("data: ", 1)[1])


def _member(client, admin_token, username):
    client.post("/api/users", headers=auth_headers(admin_token), json={
        "username": username, "display_name": "体验测试", "password": "MemberPass123!", "role": "member", "department": "测试部"})
    return client.post("/api/auth/login", json={"username": username, "password": "MemberPass123!"}).json()["token"]


# ---------------------------------------------------------------- 追问建议

def test_parse_suggestions_robust():
    assert llm.parse_suggestions('["年假如何申请？", "年假可以跨年吗？", "试用期有年假吗？"]') == [
        "年假如何申请？", "年假可以跨年吗？", "试用期有年假吗？"]
    assert llm.parse_suggestions('```json\n["问题一是什么？", "问题二是什么？"]\n```') == ["问题一是什么？", "问题二是什么？"]
    assert llm.parse_suggestions('好的：{"suggestions": ["1. 第一个问题？", "第二个问题？", "第三个问题？", "第四个问题？"]}') == [
        "第一个问题？", "第二个问题？", "第三个问题？"]
    assert llm.parse_suggestions("不是 JSON") == []
    assert llm.parse_suggestions('["短", "重复问题？", "重复问题？"]') == ["重复问题？"]


def test_chat_suggestions_event_and_persistence(client, admin_token, monkeypatch):
    monkeypatch.setattr(config, "LLM_ENABLED", True)
    monkeypatch.setattr(config, "LLM_BASE_URL", "https://api.example.com/v1")
    monkeypatch.setattr(config, "CHAT_SUGGESTIONS", True)
    doc = _seed("sug-src.md", "# 年假制度\n\n青梧年假为五天，入职满一年后享有。")

    async def fake_stream(messages, usage_sink=None):
        yield "青梧年假为五天 [1]。"

    async def fake_complete(messages, usage_sink=None, **kw):
        return '["年假如何申请？", "年假可以跨年吗？", "试用期有年假吗？"]'

    monkeypatch.setattr(llm, "stream_answer", fake_stream)
    monkeypatch.setattr(llm, "complete", fake_complete)
    try:
        r = client.post("/api/chat", headers=auth_headers(admin_token),
                        json={"message": "青梧年假有几天", "kbIds": ["kb_default"]})
        assert r.status_code == 200
        assert "event: suggestions" in r.text
        done = _done(r)
        assert done["generator"] == "llm"
        assert len(done["suggestions"]) == 3
        session = client.get(f"/api/sessions/{done['sessionId']}", headers=auth_headers(admin_token)).json()["session"]
        assistant = [m for m in session["messages"] if m["role"] == "assistant"][-1]
        assert assistant["meta"]["suggestions"] == done["suggestions"]
    finally:
        ingest.delete_document(doc["id"])


def test_highlight_terms_in_meta(client, admin_token):
    doc = _seed("hl-src.md", "# 高亮测试\n\n高亮测试专用条款：白泽系统每日对账。")
    try:
        r = client.post("/api/chat", headers=auth_headers(admin_token),
                        json={"message": "白泽系统对账频率", "kbIds": ["kb_default"]})
        done = _done(r)
        assert done["highlightTerms"]
        assert any("白泽" in t or "对账" in t for t in done["highlightTerms"])
        session = client.get(f"/api/sessions/{done['sessionId']}", headers=auth_headers(admin_token)).json()["session"]
        assistant = [m for m in session["messages"] if m["role"] == "assistant"][-1]
        assert assistant["meta"]["highlightTerms"]
    finally:
        ingest.delete_document(doc["id"])


# ---------------------------------------------------------------- 兜底话术 / QA 直接回复

def test_kb_fallback_text(client, admin_token):
    custom = "该问题暂无制度依据，请联系人事部确认（自定义兜底）。"
    client.patch("/api/kbs/kb_default", headers=auth_headers(admin_token), json={"fallbackText": custom})
    try:
        r = client.post("/api/chat", headers=auth_headers(admin_token),
                        json={"message": "今天上海天气怎么样", "kbIds": ["kb_default"]})
        done = _done(r)
        assert done["answer"].startswith(custom)
        assert done["sources"] == []
    finally:
        client.patch("/api/kbs/kb_default", headers=auth_headers(admin_token), json={"fallbackText": ""})


def test_qa_direct_reply_bypasses_llm(client, admin_token, monkeypatch):
    doc = _seed("qa-direct.md", "问：一线城市住宿标准是多少？\n答：一线城市住宿标准为 550 元/晚。", strategy="qa")
    client.patch("/api/kbs/kb_default", headers=auth_headers(admin_token),
                 json={"retrievalConfig": {"qaDirectReply": True}})
    monkeypatch.setattr(config, "LLM_ENABLED", True)
    monkeypatch.setattr(config, "LLM_BASE_URL", "https://api.example.com/v1")

    async def must_not_call(messages, usage_sink=None):
        raise AssertionError("QA 直接回复不应调用 LLM")
        yield ""

    monkeypatch.setattr(llm, "stream_answer", must_not_call)
    try:
        r = client.post("/api/chat", headers=auth_headers(admin_token),
                        json={"message": "一线城市住宿标准是多少", "kbIds": ["kb_default"]})
        assert r.status_code == 200
        done = _done(r)
        assert done["generator"] == "qa_direct"
        assert "550" in done["answer"] and "[1]" in done["answer"]
        assert len(done["sources"]) == 1
    finally:
        ingest.delete_document(doc["id"])
        client.patch("/api/kbs/kb_default", headers=auth_headers(admin_token), json={"retrievalConfig": {}})


# ---------------------------------------------------------------- 审计 / 用量

def test_audit_endpoint(client, admin_token):
    r = client.get("/api/admin/audit", headers=auth_headers(admin_token))
    assert r.status_code == 200
    body = r.json()
    assert body["total"] >= 1 and body["audit"]
    assert "login" in body["events"] or any(a["event"] for a in body["audit"])
    mt = _member(client, admin_token, "audit_member")
    assert client.get("/api/admin/audit", headers=auth_headers(mt)).status_code == 403


def test_usage_endpoint(client, admin_token):
    doc = _seed("usage-src.md", "# 用量测试\n\n用量测试专用条款：玄武备份每日一次。")
    try:
        for q in ("玄武备份频率是多少", "今天上海天气怎么样"):
            client.post("/api/chat", headers=auth_headers(admin_token), json={"message": q, "kbIds": ["kb_default"]})
        r = client.get("/api/admin/usage?days=30", headers=auth_headers(admin_token))
        assert r.status_code == 200
        body = r.json()
        assert body["totals"]["questions"] >= 2
        assert body["daily"] and body["users"]
        assert body["totals"]["refused"] >= 1
        assert body["totals"]["estimatedCost"] is None  # 未配置单价
        mt = _member(client, admin_token, "usage_member")
        assert client.get("/api/admin/usage", headers=auth_headers(mt)).status_code == 403
    finally:
        ingest.delete_document(doc["id"])
