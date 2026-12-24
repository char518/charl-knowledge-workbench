"""知识库改造测试：G-05 QA/父子分段 + G-04 per-KB 检索配置。"""
import json

import pytest

from app import db, ingest, retrieval
from app.embeddings import get_embedding_provider
from app.model_config import reembed_all_chunks
from app.text import blob_to_vector, embed_hash
from .conftest import auth_headers

QA_DOC = """# 差旅问答

问：一线城市住宿标准是多少？
答：一线城市（北上广深）住宿标准为 550 元/晚，凭票报销。

问：出差餐补怎么计算？
答：餐补按自然日计算，一线城市 120 元/天。
"""

LONG_DOC = "# 巡检规范\n\n" + "\n\n".join(
    f"第{i}条 巡检要求：设备运行状态检查与记录，包含温度、压力、振动等指标，异常时立即上报并记录工单编号。"
    for i in range(1, 30)
)


def _vec_close(a, b):
    assert len(a) == len(b) and len(a) > 0
    assert max(abs(x - y) for x, y in zip(a, b)) < 1e-6  # float32 存储精度


def _set_cfg(client, token, cfg):
    r = client.patch("/api/kbs/kb_default", headers=auth_headers(token), json={"retrievalConfig": cfg})
    assert r.status_code == 200, r.text
    return r.json()["knowledgeBase"]


# ---------------------------------------------------------------- QA 提取与入库

def test_extract_qa_pairs_text_and_table():
    pairs = ingest.extract_qa_pairs(QA_DOC)
    assert len(pairs) == 2
    assert pairs[0]["q"].startswith("一线城市住宿标准")
    assert "550" in pairs[0]["a"]
    table = "| 问题 | 答案 |\n| --- | --- |\n| 年假有几天？ | 入职满一年 5 天，满十年 10 天。 |\n| 病假怎么请？ | 提交医院证明后由主管审批。 |"
    pairs2 = ingest.extract_qa_pairs(table)
    assert len(pairs2) == 2 and "5 天" in pairs2[0]["a"]
    assert ingest.extract_qa_pairs("# 普通文档\n\n没有问答标记。") == []


def test_ingest_qa_strategy_indexes_question():
    doc = ingest.ingest_buffer("qa-test.md", QA_DOC.encode(), kb="default", strategy="qa")
    try:
        rows = db.query("SELECT * FROM chunks WHERE doc_id=?", (doc["id"],))
        assert len(rows) == 2 and all(r["chunk_type"] == "qa" for r in rows)
        assert all(r["qa_question"] for r in rows)
        assert doc["meta"]["qaPairs"] == 2
        # 向量按问题文本计算（hash provider 确定性可验证）
        q_row = next(r for r in rows if "住宿" in r["qa_question"])
        _vec_close(blob_to_vector(q_row["vector"]), embed_hash(q_row["qa_question"]))
        # 答案关键词可被 FTS 命中，证据内容含答案
        res = retrieval.search("凭票报销", top_k=5, kb_ids=["kb_default"])
        hit = next((h for h in res["hits"] if h["docId"] == doc["id"]), None)
        assert hit is not None and hit["type"] == "qa"
        assert "550" in hit["content"] and hit["qaQuestion"]
    finally:
        ingest.delete_document(doc["id"])


def test_ingest_qa_fallback_to_structure():
    doc = ingest.ingest_buffer("qa-fallback.md", "# 普通制度\n\n第一条 总则。\n\n第二条 适用范围。".encode(),
                               kb="default", strategy="qa")
    try:
        assert doc["meta"]["strategy"] == "structure"
        assert doc["meta"]["strategyFallback"] == "structure"
    finally:
        ingest.delete_document(doc["id"])


# ---------------------------------------------------------------- 父子分段

def test_ingest_parent_child_and_recall_expansion():
    doc = ingest.ingest_buffer("pc-test.md", LONG_DOC.encode(), kb="default", strategy="parent_child")
    try:
        rows = db.query("SELECT * FROM chunks WHERE doc_id=?", (doc["id"],))
        parents = [r for r in rows if r["chunk_type"] == "parent"]
        children = [r for r in rows if r["parent_id"]]
        assert parents and children
        assert all(r["vector"] is None for r in parents)
        pids = {p["id"] for p in parents}
        assert all(c["parent_id"] in pids for c in children)
        # 父块不参与检索索引与 FTS
        index_ids = {r["id"] for r in retrieval.load_chunk_index(kb_ids=["kb_default"])}
        assert not (pids & index_ids)
        assert all(c["id"] in index_ids for c in children)
        fts_ids = {f["chunk_id"] for f in db.query("SELECT chunk_id FROM chunks_fts WHERE doc_id=?", (doc["id"],))}
        assert not (pids & fts_ids)
        # 子块命中 → 返回父块上下文
        res = retrieval.search("巡检 温度 压力 振动", top_k=5, kb_ids=["kb_default"])
        hit = next((h for h in res["hits"] if h["docId"] == doc["id"] and h.get("parentId")), None)
        assert hit is not None
        parent = next(p for p in parents if p["id"] == hit["parentId"])
        assert hit["content"].startswith(parent["content"][:40])
        assert hit["childContent"] and len(hit["childContent"]) <= len(parent["content"]) + 100
        assert doc["meta"]["parentChunks"] == len(parents)
    finally:
        ingest.delete_document(doc["id"])


def test_reembed_skips_parents_and_uses_qa_question():
    qa = ingest.ingest_buffer("re-qa.md", QA_DOC.encode(), kb="default", strategy="qa")
    pc = ingest.ingest_buffer("re-pc.md", LONG_DOC.encode(), kb="default", strategy="parent_child")
    try:
        reembed_all_chunks(get_embedding_provider())
        rows = db.query("SELECT * FROM chunks WHERE doc_id IN (?,?)", (qa["id"], pc["id"]))
        assert all(r["vector"] is None for r in rows if r["chunk_type"] == "parent")
        qrow = next(r for r in rows if r["chunk_type"] == "qa" and "住宿" in (r["qa_question"] or ""))
        _vec_close(blob_to_vector(qrow["vector"]), embed_hash(qrow["qa_question"]))
    finally:
        ingest.delete_document(qa["id"])
        ingest.delete_document(pc["id"])


def test_chunk_edit_parent_and_qa(client, admin_token):
    qa = ingest.ingest_buffer("edit-qa.md", QA_DOC.encode(), kb="default", strategy="qa")
    pc = ingest.ingest_buffer("edit-pc.md", LONG_DOC.encode(), kb="default", strategy="parent_child")
    try:
        qrow = db.query_one("SELECT * FROM chunks WHERE doc_id=? AND chunk_type='qa'", (qa["id"],))
        new_content = "问：修改后的住宿标准问题？\n答：修改后的答案内容 600 元。"
        r = client.patch(f"/api/chunks/{qrow['id']}", headers=auth_headers(admin_token), json={"content": new_content})
        assert r.status_code == 200, r.text
        updated = r.json()["chunk"]
        assert updated["qa_question"] == "修改后的住宿标准问题？"
        fresh = db.query_one("SELECT vector FROM chunks WHERE id=?", (qrow["id"],))
        _vec_close(blob_to_vector(fresh["vector"]), embed_hash("修改后的住宿标准问题？"))
        prow = db.query_one("SELECT * FROM chunks WHERE doc_id=? AND chunk_type='parent'", (pc["id"],))
        r2 = client.patch(f"/api/chunks/{prow['id']}", headers=auth_headers(admin_token), json={"content": "父块新上下文内容"})
        assert r2.status_code == 200
        fresh2 = db.query_one("SELECT vector, content FROM chunks WHERE id=?", (prow["id"],))
        assert fresh2["vector"] is None and fresh2["content"] == "父块新上下文内容"
    finally:
        ingest.delete_document(qa["id"])
        ingest.delete_document(pc["id"])


# ---------------------------------------------------------------- per-KB 检索配置

def test_kb_retrieval_config_validation(client, admin_token):
    for bad in ({"topK": 99}, {"mode": "foo"}, {"minScore": 2}, {"rrfK": 5}, {"rerank": "yes"}):
        r = client.patch("/api/kbs/kb_default", headers=auth_headers(admin_token), json={"retrievalConfig": bad})
        assert r.status_code == 400, bad


def test_kb_config_applies_and_overrides(client, admin_token):
    kb = _set_cfg(client, admin_token, {"topK": 2, "mode": "bm25", "minScore": 0.4, "rrfK": 30, "rerank": False})
    doc = ingest.ingest_buffer("cfg-test.md", "# 配置测试\n\n配置测试专用条款：青梧系统维护窗口为每周三凌晨。".encode(),
                               kb="default", strategy="structure")
    try:
        assert kb["retrieval_config"]["topK"] == 2
        res = retrieval.search("青梧系统维护窗口", kb_ids=["kb_default"])
        assert res["topK"] == 2 and res["mode"] == "bm25"
        assert res["kbConfig"]["rrfK"] == 30 and len(res["hits"]) <= 2
        # 显式参数覆盖 KB 配置
        res2 = retrieval.search("青梧系统维护窗口", top_k=5, mode="hybrid", kb_ids=["kb_default"])
        assert res2["topK"] == 5 and res2["mode"] == "hybrid"
        # 检索调试 API 不传参 → 跟随配置
        r = client.post("/api/retrieval", headers=auth_headers(admin_token),
                        json={"query": "青梧系统维护窗口", "kbIds": ["kb_default"]})
        assert r.status_code == 200 and r.json()["topK"] == 2 and r.json()["mode"] == "bm25"
        # 多库作用域 → 全局默认
        kb2 = client.post("/api/kbs", headers=auth_headers(admin_token),
                          json={"slug": "cfg-second", "name": "第二库"}).json()["knowledgeBase"]
        try:
            res3 = retrieval.search("青梧", kb_ids=["kb_default", kb2["id"]])
            assert res3["kbConfig"] == {} and res3["topK"] == 8
        finally:
            client.delete(f"/api/kbs/{kb2['id']}", headers=auth_headers(admin_token))
    finally:
        ingest.delete_document(doc["id"])
        _set_cfg(client, admin_token, {})


def test_chat_follows_kb_topk(client, admin_token):
    _set_cfg(client, admin_token, {"topK": 1})
    doc = ingest.ingest_buffer("chat-cfg.md", "# 玄武备份\n\n玄武备份周期为每日一次，保留三十天。玄武备份负责人为张三。".encode(),
                               kb="default", strategy="structure")
    try:
        r = client.post("/api/chat", headers=auth_headers(admin_token),
                        json={"message": "玄武备份周期和负责人", "kbIds": ["kb_default"]})
        assert r.status_code == 200
        done = json.loads([b for b in r.text.split("\n\n") if b.startswith("event: done")][0].split("data: ", 1)[1])
        assert len(done["sources"]) <= 1
    finally:
        ingest.delete_document(doc["id"])
        _set_cfg(client, admin_token, {})
