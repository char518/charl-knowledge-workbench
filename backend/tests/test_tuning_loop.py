"""G-04 调优闭环（召回测试 + 纠正回流）与 G-06 标签/元数据测试。"""
import json

import pytest

from app import db, ingest, retrieval
from .conftest import auth_headers


def _seed(name, content):
    return ingest.ingest_buffer(name, content.encode(), kb="default", strategy="structure")


def _done_payload(r):
    return json.loads([b for b in r.text.split("\n\n") if b.startswith("event: done")][0].split("data: ", 1)[1])


# ---------------------------------------------------------------- 召回测试集

def test_recall_case_crud_and_validation(client, admin_token):
    doc = _seed("recall-crud.md", "# 召回用例\n\n召回测试专用条款：白泽系统每日对账。")
    try:
        r = client.post("/api/kbs/kb_default/recall-tests", headers=auth_headers(admin_token), json={"query": "白泽对账"})
        assert r.status_code == 400  # 无期望
        r = client.post("/api/kbs/kb_default/recall-tests", headers=auth_headers(admin_token),
                        json={"query": "白泽对账", "expectedDocId": "doc_nonexist"})
        assert r.status_code == 400
        r = client.post("/api/kbs/kb_default/recall-tests", headers=auth_headers(admin_token),
                        json={"query": "白泽系统对账频率", "expectedDocId": doc["id"], "note": "对账场景"})
        assert r.status_code == 200, r.text
        case = r.json()["case"]
        r = client.patch(f"/api/recall-tests/{case['id']}", headers=auth_headers(admin_token),
                         json={"expectedTerms": ["对账"]})
        assert r.status_code == 200 and r.json()["case"]["expected_terms"] == ["对账"]
        cases = client.get("/api/kbs/kb_default/recall-tests", headers=auth_headers(admin_token)).json()["cases"]
        assert any(c["id"] == case["id"] for c in cases)
        assert client.delete(f"/api/recall-tests/{case['id']}", headers=auth_headers(admin_token)).status_code == 200
    finally:
        ingest.delete_document(doc["id"])


def test_recall_run_hit_rate_and_history(client, admin_token):
    # 召回运行跟随 KB 配置：测试环境 hash 向量为伪随机，用 bm25 模式保证确定性
    client.patch("/api/kbs/kb_default", headers=auth_headers(admin_token), json={"retrievalConfig": {"mode": "bm25"}})
    doc = _seed("recall-run.md", "# 召回运行\n\n召回运行专用条款：白泽系统每日凌晨对账一次。")
    other = _seed("recall-other.md", "# 其它文档\n\n完全无关的内容：食堂菜单与班车时刻。")
    ids = []
    try:
        for payload, expect_hit in [
            ({"query": "白泽系统对账频率", "expectedDocId": doc["id"]}, True),
            ({"query": "白泽系统对账频率", "expectedDocId": other["id"]}, False),
            ({"query": "白泽对账", "expectedTerms": ["凌晨"]}, True),
            ({"query": "白泽对账", "expectedTerms": ["不存在的词"]}, False),
        ]:
            r = client.post("/api/kbs/kb_default/recall-tests", headers=auth_headers(admin_token), json=payload)
            assert r.status_code == 200, r.text
            ids.append((r.json()["case"]["id"], expect_hit))
        r = client.post("/api/kbs/kb_default/recall-tests/run", headers=auth_headers(admin_token), json={})
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["run"]["total"] == 4 and body["run"]["hitCount"] == 2 and body["run"]["hitRate"] == 0.5
        by_id = {x["id"]: x for x in body["results"]}
        for cid, expect in ids:
            assert by_id[cid]["hit"] is expect
            assert by_id[cid]["topHits"]
        runs = client.get("/api/kbs/kb_default/recall-runs", headers=auth_headers(admin_token)).json()["runs"]
        assert runs and runs[0]["hit_rate"] == 0.5
        detail = client.get(f"/api/recall-runs/{runs[0]['id']}", headers=auth_headers(admin_token)).json()["run"]
        assert len(detail["results"]) == 4
        # 子集运行
        r2 = client.post("/api/kbs/kb_default/recall-tests/run", headers=auth_headers(admin_token), json={"ids": [ids[0][0]]})
        assert r2.json()["run"]["total"] == 1 and r2.json()["run"]["hitCount"] == 1
    finally:
        for cid, _ in ids:
            client.delete(f"/api/recall-tests/{cid}", headers=auth_headers(admin_token))
        ingest.delete_document(doc["id"])
        ingest.delete_document(other["id"])
        client.patch("/api/kbs/kb_default", headers=auth_headers(admin_token), json={"retrievalConfig": {}})


# ---------------------------------------------------------------- 纠正回流

def test_correction_flow_adds_qa_knowledge(client, admin_token):
    doc = _seed("corr-src.md", "# 纠正源\n\n纠正源专用条款：青梧年假为五天。")
    try:
        r = client.post("/api/chat", headers=auth_headers(admin_token),
                        json={"message": "青梧年假有几天", "kbIds": ["kb_default"]})
        assert r.status_code == 200
        mid = _done_payload(r)["messageId"]
        client.post(f"/api/messages/{mid}/feedback", headers=auth_headers(admin_token), json={"rating": -1, "reason": "天数不对"})
        r = client.post(f"/api/messages/{mid}/correction", headers=auth_headers(admin_token),
                        json={"correctedAnswer": "青梧年假为十天，入职满一年后享有。", "addToKb": True, "kbId": "kb_default"})
        assert r.status_code == 200, r.text
        cid = r.json()["correction"]["chunkId"]
        assert cid
        row = db.query_one("SELECT * FROM chunks WHERE id = ?", (cid,))
        assert row["chunk_type"] == "qa" and row["qa_question"] == "青梧年假有几天"
        # 纠正知识可被检索命中
        res = retrieval.search("青梧年假 十天", top_k=5, kb_ids=["kb_default"])
        assert any(h["chunkId"] == cid for h in res["hits"])
        # 日志带纠正标记
        logs = client.get("/api/logs?limit=10", headers=auth_headers(admin_token)).json()["logs"]
        corrected = [l for l in logs if l.get("corrected_answer")]
        assert corrected and "十天" in corrected[0]["corrected_answer"]
        # 纠正记录落库
        assert db.query_one("SELECT * FROM answer_corrections WHERE message_id = ?", (mid,))
    finally:
        ingest.delete_document(doc["id"])
        cdoc = db.query_one("SELECT id FROM documents WHERE source_type='correction' AND kb_id='kb_default'")
        if cdoc:
            ingest.delete_document(cdoc["id"])


def test_correction_requires_admin(client, admin_token):
    r = client.post("/api/users", headers=auth_headers(admin_token), json={
        "username": "corr_member", "display_name": "纠正测试员工", "password": "MemberPass123!", "role": "member", "department": "测试部"})
    assert r.status_code == 200
    mt = client.post("/api/auth/login", json={"username": "corr_member", "password": "MemberPass123!"}).json()["token"]
    r = client.post("/api/messages/msg_any/correction", headers=auth_headers(mt), json={"correctedAnswer": "x" * 10})
    assert r.status_code == 403


# ---------------------------------------------------------------- 标签 / 元数据

def test_document_tags_validation_and_filter(client, admin_token):
    d1 = _seed("tag-fin.md", "# 财务制度\n\n标签过滤专用：财务报销需发票原件。")
    d2 = _seed("tag-it.md", "# IT 规范\n\n标签过滤专用：巡检系统账号不得外借。")
    try:
        r = client.patch(f"/api/documents/{d1['id']}", headers=auth_headers(admin_token),
                         json={"tags": ["财务", "2026"], "metadata": {"部门": "财务", "版本": 3}})
        assert r.status_code == 200, r.text
        doc = r.json()["document"]
        assert doc["tags"] == ["财务", "2026"] and doc["metadata"]["部门"] == "财务"
        assert client.patch(f"/api/documents/{d1['id']}", headers=auth_headers(admin_token),
                            json={"tags": ["x" * 21]}).status_code == 400
        assert client.patch(f"/api/documents/{d1['id']}", headers=auth_headers(admin_token),
                            json={"metadata": {"k": {"nested": 1}}}).status_code == 400
        # 标签过滤：只命中 d1
        res = retrieval.search("标签过滤专用", top_k=10, kb_ids=["kb_default"], tags=["财务"])
        assert res["hits"] and all(h["docId"] == d1["id"] for h in res["hits"])
        res2 = retrieval.search("标签过滤专用", top_k=10, kb_ids=["kb_default"], tags=["不存在的标签"])
        assert not any(h["docId"] in (d1["id"], d2["id"]) for h in res2["hits"])
        # 聊天透传 tags：问 d2 内容但限定财务标签 → 无证据
        r = client.post("/api/chat", headers=auth_headers(admin_token),
                        json={"message": "巡检系统账号可以外借吗", "kbIds": ["kb_default"], "tags": ["财务"]})
        assert r.status_code == 200
        done = _done_payload(r)
        assert not any(s["docId"] == d2["id"] for s in done["sources"])
    finally:
        ingest.delete_document(d1["id"])
        ingest.delete_document(d2["id"])
