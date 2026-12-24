from app import agent, llm
from app.routers import chat
from app.text import query_fts_terms, word_terms


def _hit(cid, doc, section, content, final=1.0, bm25=5.0, vec=0.05, doc_id=None):
    return {
        "chunkId": cid, "docId": doc_id or ("d_" + cid), "docName": doc, "section": section,
        "sectionPath": section, "content": content, "type": "text", "page": 1,
        "kbId": "kb_default", "kbName": "默认知识库", "tokens": 50, "protected": False,
        "scores": {"final": final, "finalNorm": final, "vector": vec, "bm25": bm25, "rrf": final},
        "ranks": {"vector": 1, "bm25": 1},
    }


def test_query_terms_filter_noise():
    terms = query_fts_terms("我要在深圳出差 10 天，总共要花多少钱")
    assert "深圳" in terms and "出差" in terms
    assert "10" not in terms            # 1~2 位纯数字噪声
    assert "的" not in terms            # 单字虚词
    assert all(len(t) > 1 for t in terms)
    words = word_terms("我要在深圳出差 10 天，总共要花多少钱")
    assert "深圳" in words and "出差" in words
    assert "在深" not in words          # 不产生跨词二元组
    assert "10" not in words


def test_select_evidence_drops_noise_and_uses_section_doc_name():
    result = {"hits": [
        _hit("c_noise", "大企汇商机搜索关键词分析报告.md", "仍然成立的结论",
             "存在深度≤10 的会话占多数，有多少个不同用户搜过决定了排序口径。",
             final=1.0, bm25=10.0, doc_id="d_report"),
        _hit("c_stay", "员工差旅与费用报销制度 V3.2.md", "四、住宿标准",
             "| 城市级别 | 普通员工 |\n| 一线城市（北上广深） | 550 元/晚 |",
             final=0.7, bm25=4.0, doc_id="d_travel"),
        _hit("c_meal", "员工差旅与费用报销制度 V3.2.md", "五、餐补与出差补贴",
             "国内出差餐补按自然日计算：一线城市 120 元/天。",
             final=0.9, bm25=8.0, doc_id="d_travel"),
    ]}
    q = "深圳出差住宿标准是多少"
    sel = agent._select_evidence(result, q, agent.detect_intent(q), 8)
    assert sel["sufficient"] is True
    picked_ids = [h["chunkId"] for h in sel["picked"]]
    assert "c_stay" in picked_ids            # 通过 section 标题命中"住宿"
    assert "c_meal" in picked_ids
    assert "c_noise" not in picked_ids       # 只命中数字/泛词的片段被剔除
    noise = next(h for h in sel["enriched"] if h["chunkId"] == "c_noise")
    assert noise["noiseOnly"] is True


def test_select_evidence_refuses_unrelated_question():
    result = {"hits": [
        _hit("c1", "员工差旅与费用报销制度 V3.2.md", "五、餐补与出差补贴",
             "国内出差餐补按自然日计算：一线城市 120 元/天。", final=1.0, bm25=6.0),
        _hit("c2", "访客接待与会议室使用规范.md", "二、前台登记与通行",
             "访客须由接待人全程陪同，不得单独进入研发办公区。", final=0.9, bm25=4.0),
    ]}
    q = "公司股票代码是多少？"
    sel = agent._select_evidence(result, q, agent.detect_intent(q), 8)
    assert sel["sufficient"] is False and sel["picked"] == []


def test_rewrite_query_enhanced_follow_ups():
    history = [
        {"role": "user", "content": "一线城市普通员工住宿标准是多少？"},
        {"role": "assistant", "content": "普通员工 550 元/晚 [1]。"},
    ]
    q1, rewritten1, _ = agent.rewrite_query("把它换成北京出差 5 天需要多少钱", history)
    assert rewritten1 is True and "一线城市普通员工住宿标准" in q1
    q2, rewritten2, _ = agent.rewrite_query("那餐补呢", history)
    assert rewritten2 is True
    q3, rewritten3, _ = agent.rewrite_query("客户 P1 故障多久内要恢复？", history)
    assert rewritten3 is False and q3 == "客户 P1 故障多久内要恢复？"


def test_llm_prompt_hardening_and_history_citation_strip():
    assert "本轮参考资料未提及" in llm.SYSTEM_PROMPT
    assert "不能作为事实依据" in llm.SYSTEM_PROMPT
    messages = llm.build_messages(
        "深圳出差住宿标准是多少？",
        [{"n": 1, "docName": "员工差旅制度.md", "page": 1, "snippet": "一线城市 550 元/晚", "type": "table"}],
        history=[
            {"role": "user", "content": "一线城市住宿标准是多少？"},
            {"role": "assistant", "content": "普通员工 550 元/晚 [1]。"},
        ],
        use_memory=True,
    )
    history_msgs = [m for m in messages[1:-1]]
    assert history_msgs and all("[1]" not in m["content"] for m in history_msgs)
    assert "本轮参考资料未提及" in messages[-1]["content"]


def test_sanitize_citations_drops_out_of_range():
    cleaned, invalid = chat._sanitize_citations("标准为 550 元 [1]，另见 [9]。", 3)
    assert "[1]" in cleaned and "[9]" not in cleaned
    assert invalid == [9]
