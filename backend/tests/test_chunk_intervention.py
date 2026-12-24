"""G-07 切分可视化干预：边界视图 / 拆分 / 合并 / 移动边界。"""
import json

import pytest

from app import db, ingest, retrieval
from .conftest import auth_headers

LONG_DOC = "# 干预测试\n\n第一条 甲规则内容说明。第二条 乙规则内容说明。第三条 丙规则内容说明。第四条 丁规则内容说明。"


def _seed(name, content, strategy="structure"):
    return ingest.ingest_buffer(name, content.encode(), kb="default", strategy=strategy)


def _chunks(doc_id):
    return db.query("SELECT * FROM chunks WHERE doc_id = ? ORDER BY idx", (doc_id,))


def test_boundary_view(client, admin_token):
    doc = _seed("bv-test.md", LONG_DOC)
    try:
        r = client.get(f"/api/chunks/boundary-view?doc={doc['id']}", headers=auth_headers(admin_token))
        assert r.status_code == 200
        body = r.json()
        assert body["document"]["name"] == "bv-test.md"
        assert body["chunks"] and all("content" in c for c in body["chunks"])
        assert [c["idx"] for c in body["chunks"]] == sorted(c["idx"] for c in body["chunks"])
    finally:
        ingest.delete_document(doc["id"])


def test_split_reindexes_and_searchable(client, admin_token):
    doc = _seed("split-test.md", LONG_DOC)
    try:
        rows = _chunks(doc["id"])
        assert len(rows) == 1
        c = rows[0]
        r = client.post(f"/api/chunks/{c['id']}/split", headers=auth_headers(admin_token),
                        json={"at": len(c["content"])})
        assert r.status_code == 200, r.text
        parts = r.json()["chunks"]
        assert len(parts) == 2
        after = _chunks(doc["id"])
        assert len(after) == 2 and [x["idx"] for x in after] == [0, 1]
        assert all(x["vector"] is not None for x in after)
        fts = db.query("SELECT chunk_id FROM chunks_fts WHERE doc_id = ?", (doc["id"],))
        assert len(fts) == 2
        # 右半部分关键词可检索到新块
        res = retrieval.search("丁规则", top_k=5, kb_ids=["kb_default"])
        assert any(h["chunkId"] == parts[1]["id"] for h in res["hits"])
        d = ingest.get_document(doc["id"])
        assert d["chunk_count"] == 2
        # 句末边界：左块以句号结尾
        assert after[0]["content"].rstrip().endswith("。")
    finally:
        ingest.delete_document(doc["id"])


def test_split_forbidden_types(client, admin_token):
    qa = _seed("split-qa.md", "问：拆分测试问题？\n答：拆分测试答案内容。", strategy="qa")
    pc = _seed("split-pc.md", "# 父块测试\n\n" + "。".join(f"第{i}条规则内容说明" for i in range(40)) + "。", strategy="parent_child")
    tb = _seed("split-tb.md", "| 列一 | 列二 |\n| --- | --- |\n| 甲 | 乙 |\n| 丙 | 丁 |", strategy="table")
    try:
        for doc, kind in ((qa, "qa"), (pc, "parent"), (tb, "table")):
            row = db.query_one("SELECT * FROM chunks WHERE doc_id = ? AND chunk_type = ?", (doc["id"], kind))
            assert row, kind
            r = client.post(f"/api/chunks/{row['id']}/split", headers=auth_headers(admin_token), json={"at": 10})
            assert r.status_code == 400, kind
    finally:
        for d in (qa, pc, tb):
            ingest.delete_document(d["id"])


def test_merge_adjacent_and_validation(client, admin_token):
    doc = _seed("merge-test.md", LONG_DOC)
    try:
        c = _chunks(doc["id"])[0]
        parts = client.post(f"/api/chunks/{c['id']}/split", headers=auth_headers(admin_token),
                            json={"at": len(c["content"])}).json()["chunks"]
        r = client.post("/api/chunks/merge", headers=auth_headers(admin_token),
                        json={"ids": [parts[0]["id"], parts[1]["id"]]})
        assert r.status_code == 200, r.text
        assert r.json()["removedId"] == parts[1]["id"]
        after = _chunks(doc["id"])
        assert len(after) == 1
        assert "甲规则" in after[0]["content"] and "丁规则" in after[0]["content"]
        assert after[0]["vector"] is not None
        assert ingest.get_document(doc["id"])["chunk_count"] == 1
        # 非法：数量 / 不存在
        assert client.post("/api/chunks/merge", headers=auth_headers(admin_token),
                           json={"ids": [parts[0]["id"]]}).status_code == 400
    finally:
        ingest.delete_document(doc["id"])


def test_merge_non_adjacent_rejected(client, admin_token):
    long_doc = "# 多段文档\n\n" + "\n\n".join(
        f"## 段落{i}\n\n" + f"段落{i}的详细说明内容。" * 30 for i in range(3)
    )
    doc = _seed("merge-nadj.md", long_doc)
    try:
        rows = _chunks(doc["id"])
        assert len(rows) >= 3
        r = client.post("/api/chunks/merge", headers=auth_headers(admin_token),
                        json={"ids": [rows[0]["id"], rows[2]["id"]]})
        assert r.status_code == 400 and "相邻" in r.json()["error"]
    finally:
        ingest.delete_document(doc["id"])


def test_move_boundary_both_directions(client, admin_token):
    doc = _seed("move-test.md", LONG_DOC)
    try:
        c = _chunks(doc["id"])[0]
        parts = client.post(f"/api/chunks/{c['id']}/split", headers=auth_headers(admin_token),
                            json={"at": len(c["content"])}).json()["chunks"]
        lid, rid = parts[0]["id"], parts[1]["id"]
        l0, r0 = parts[0]["content"], parts[1]["content"]
        # 左 → 右
        r = client.post("/api/chunks/move-boundary", headers=auth_headers(admin_token),
                        json={"leftId": lid, "rightId": rid, "moveChars": 6})
        assert r.status_code == 200, r.text
        l1, r1 = r.json()["left"]["content"], r.json()["right"]["content"]
        assert len(l1) < len(l0) and len(r1) > len(r0)
        # 右 → 左
        r2 = client.post("/api/chunks/move-boundary", headers=auth_headers(admin_token),
                         json={"leftId": lid, "rightId": rid, "moveChars": -6})
        assert r2.status_code == 200
        assert len(r2.json()["left"]["content"]) > len(l1)
        # 过量移动拒绝
        r3 = client.post("/api/chunks/move-boundary", headers=auth_headers(admin_token),
                         json={"leftId": lid, "rightId": rid, "moveChars": 9999})
        assert r3.status_code == 400
        # 向量均已更新
        rows = _chunks(doc["id"])
        assert all(x["vector"] is not None for x in rows)
    finally:
        ingest.delete_document(doc["id"])


def test_split_child_keeps_parent(client, admin_token):
    doc = _seed("split-child.md", "# 子块拆分\n\n" + "。".join(f"第{i}条巡检要求内容说明" for i in range(50)) + "。",
                strategy="parent_child")
    try:
        child = db.query_one("SELECT * FROM chunks WHERE doc_id = ? AND parent_id IS NOT NULL AND chunk_type = 'text' ORDER BY idx", (doc["id"],))
        assert child
        r = client.post(f"/api/chunks/{child['id']}/split", headers=auth_headers(admin_token),
                        json={"at": len(child["content"])})
        if r.status_code == 200:  # 子块足够长才可拆
            for part in r.json()["chunks"]:
                row = db.query_one("SELECT parent_id FROM chunks WHERE id = ?", (part["id"],))
                assert row["parent_id"] == child["parent_id"]
        else:
            assert r.status_code == 400  # 短子块无合法拆分点
    finally:
        ingest.delete_document(doc["id"])
