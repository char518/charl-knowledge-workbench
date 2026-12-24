"""黄金集评测门禁（R-09）：调参/换语料后必须保持 precision/recall。"""
import pytest

from app import agent, ingest, retrieval


@pytest.fixture()
def golden_docs():
    docs = [
        ("eval-price.md", "# 价格政策\n\n| 版本 | 年费 |\n| --- | --- |\n| 专业版 | 12000 元/年 |\n| 标准版 | 6000 元/年 |\n"),
        ("eval-sop.md", "# 故障 SOP\n\nP1 故障要求 30 分钟内恢复，P2 为 2 小时。\n"),
        ("eval-travel.md", "# 差旅制度\n\n一线城市普通员工住宿标准 550 元/晚。\n"),
    ]
    ids = []
    for name, content in docs:
        d = ingest.ingest_buffer(name, content.encode(), kb="default")
        ids.append((d["id"], name))
    yield ids
    for did, _ in ids:
        ingest.delete_document(did)


def test_golden_precision_recall(golden_docs):
    by_name = {name: did for did, name in golden_docs}
    cases = [
        ("专业版一年多少钱？", {"eval-price.md"}),
        ("客户 P1 故障多久内要恢复？", {"eval-sop.md"}),
        ("一线城市普通员工住宿标准是多少？", {"eval-travel.md"}),
    ]
    scope = [did for did, _ in golden_docs]
    for q, expect in cases:
        res = retrieval.search(q, top_k=24, mode="hybrid", doc_ids=scope)
        sel = agent._select_evidence(res, q, agent.detect_intent(q), 8)
        picked = {h["docName"] for h in sel["picked"]}
        assert sel["sufficient"], q
        assert picked == expect, (q, picked)
    res = retrieval.search("公司股票代码是多少？", top_k=24, mode="hybrid", doc_ids=scope)
    sel = agent._select_evidence(res, "公司股票代码是多少？", agent.detect_intent("公司股票代码是多少？"), 8)
    assert sel["sufficient"] is False and sel["picked"] == []
