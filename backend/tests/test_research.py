"""DeepResearch / Agentic RAG 研究循环测试（G-11）。"""
import asyncio
import json

import pytest

from app import agent, config, db, ingest, llm, ratelimit, research, retrieval
from .conftest import auth_headers


def _collect(gen):
    async def run():
        return [(ev, data) async for ev, data in gen]
    return asyncio.run(run())


def _hit(cid, doc, section, content, final=1.0, bm25=6.0, vec=0.05, doc_id=None,
         classification="L2", allow_external=True):
    return {
        "chunkId": cid, "docId": doc_id or ("d_" + cid), "docName": doc, "section": section,
        "sectionPath": section, "content": content, "type": "text", "page": 1,
        "kbId": "kb_default", "kbName": "默认知识库", "tokens": 50, "protected": False,
        "scores": {"final": final, "finalNorm": final, "vector": vec, "bm25": bm25, "rrf": final},
        "ranks": {"vector": 1, "bm25": 1},
        "classification": classification, "allowExternalLlm": allow_external,
    }


STAY_HIT = _hit("c_stay", "差旅制度.md", "住宿标准", "一线城市出差住宿标准为 550 元/晚，凭票报销。", doc_id="d_travel")
MEAL_HIT = _hit("c_meal", "差旅制度.md", "餐补标准", "出差餐补标准为 120 元/天，按自然日计算。", doc_id="d_travel")
NOISE_HIT = _hit("c_noise", "无关报告.md", "其它", "这段内容与问题完全无关，只是一些随机文字。", doc_id="d_noise")


# ---------------------------------------------------------------- 解析与规划

def test_parse_json_obj_variants():
    assert research._parse_json_obj('{"a": 1}') == {"a": 1}
    assert research._parse_json_obj('```json\n{"a": 1}\n```') == {"a": 1}
    assert research._parse_json_obj('好的，以下是结果：{"a": 1} 请查收') == {"a": 1}
    assert research._parse_json_obj('不是 JSON') is None
    assert research._parse_json_obj('[1,2]') is None


def test_parse_plan_dedupe_cap_and_validate():
    text = json.dumps({"subQuestions": [
        {"question": "住宿标准是多少", "reason": "r1"},
        {"question": "住宿标准是多少", "reason": "重复"},
        {"question": "短", "reason": "太短"},
        {"question": "餐补标准是多少", "reason": "r2"},
        {"question": "报销流程是什么", "reason": "r3"},
    ], "strategy": "按费用类型拆解"}, ensure_ascii=False)
    subs, strategy = research._parse_plan(text, 2)
    assert [s["question"] for s in subs] == ["住宿标准是多少", "餐补标准是多少"]
    assert strategy == "按费用类型拆解"


def test_heuristic_plan_compare_and_variant():
    subs = research._heuristic_plan("普通员工和高管的住宿标准区别是什么", "普通员工和高管的住宿标准区别是什么", 5)
    qs = [s["question"] for s in subs]
    assert any("普通员工" in q and "规定" in q for q in qs)
    assert any("高管" in q and "规定" in q for q in qs)
    subs2 = research._heuristic_plan("玄武巡检备份周期", "玄武巡检备份周期", 5)
    assert len(subs2) >= 2  # 原问题 + 关键词变体


def test_parse_reflection_validates_ids_and_dedupes():
    text = json.dumps({
        "covered": ["sq1", "sqX"],
        "gaps": [{"subId": "sq2", "reason": "缺餐补证据"}],
        "nextQueries": [{"subId": "sq2", "query": "餐补 补贴"}, {"subId": "sq2", "query": "餐补 补贴"},
                        {"subId": "未知", "query": "出差补贴标准"}],
    }, ensure_ascii=False)
    covered, gaps, nq = research._parse_reflection(text, ["sq1", "sq2"], {"住宿标准"}, 3)
    assert covered == ["sq1"]
    assert gaps[0]["subId"] == "sq2"
    assert len(nq) == 2 and nq[1]["subId"] == "sq2"  # 未知 subId 归到缺口子问题


# ---------------------------------------------------------------- 循环（LLM 关闭：降级路径）

def test_research_local_degraded_loop(monkeypatch):
    monkeypatch.setattr(retrieval, "search", lambda q, *a, **k: {"hits": [STAY_HIT, MEAL_HIT], "counts": {}, "breakdown": {}})
    events = _collect(research.run_research("出差住宿标准和餐补标准分别是多少", kb_ids=["kb_default"]))
    names = [ev for ev, _ in events]
    assert names[0] == "trace"
    assert "research_plan" in names and "research_round" in names and "research_reflection" in names
    assert "sources" in names and "delta" in names and names[-1] == "prepared"
    prepared = events[-1][1]
    assert prepared["generator"] == "extractive"
    assert prepared["research"]["degraded"] == "no_llm"
    assert prepared["research"]["stats"]["queries"] >= 1
    assert "研究报告" in prepared["answer"]
    assert "本地抽取" in prepared["answer"] or "降级" in prepared["answer"]
    # 引用编号必须落在来源范围内
    import re
    nums = [int(n) for n in re.findall(r"\[(\d+)\]", prepared["answer"])]
    assert all(1 <= n <= len(prepared["sources"]) for n in nums)
    # 同一 chunk 跨子问题去重
    assert prepared["research"]["stats"]["chunks"] == 2


# ---------------------------------------------------------------- 循环（LLM 打开：规划/补检/报告）

def _fake_plan_json():
    return json.dumps({"subQuestions": [
        {"question": "出差住宿标准是多少", "reason": "住宿"},
        {"question": "出差餐补标准是多少", "reason": "餐补"},
    ], "strategy": "按费用项拆解"}, ensure_ascii=False)


def test_research_llm_plan_reflect_and_report(monkeypatch):
    monkeypatch.setattr(config, "LLM_ENABLED", True)
    monkeypatch.setattr(config, "LLM_BASE_URL", "https://api.example.com/v1")
    monkeypatch.setattr(config, "LLM_ALLOW_SENSITIVE_EXTERNAL", False)

    calls = {"complete": [], "stream": 0}

    def fake_search(q, *a, **k):
        if "住宿" in q:
            return {"hits": [STAY_HIT], "counts": {}, "breakdown": {}}
        if "补贴" in q:  # 只有补检改写词能命中，原词"餐补"首轮落空 → 触发 reflect
            return {"hits": [MEAL_HIT], "counts": {}, "breakdown": {}}
        return {"hits": [NOISE_HIT], "counts": {}, "breakdown": {}}

    monkeypatch.setattr(retrieval, "search", fake_search)

    async def fake_complete(messages, usage_sink=None, **kw):
        calls["complete"].append(messages[0]["content"])
        if usage_sink is not None:
            usage_sink["prompt_tokens"] = usage_sink.get("prompt_tokens", 0) + 100
            usage_sink["completion_tokens"] = usage_sink.get("completion_tokens", 0) + 20
            usage_sink["total_tokens"] = usage_sink.get("total_tokens", 0) + 120
        if "研究规划器" in messages[0]["content"]:
            return _fake_plan_json()
        # 评估器：sq2 未覆盖 → 补检
        return json.dumps({"covered": ["sq1"], "gaps": [{"subId": "sq2", "reason": "缺餐补"}],
                           "nextQueries": [{"subId": "sq2", "query": "出差餐补补贴标准"}]}, ensure_ascii=False)

    async def fake_stream(messages, usage_sink=None):
        calls["stream"] += 1
        if usage_sink is not None:
            usage_sink.update({"prompt_tokens": 500, "completion_tokens": 80, "total_tokens": 580})
        for piece in ["# 研究报告\n", "住宿 550 元/晚 [1]，餐补 120 元/天 [2]。", "无效引用 [9]。"]:
            yield piece

    monkeypatch.setattr(llm, "complete", fake_complete)
    monkeypatch.setattr(llm, "stream_answer", fake_stream)

    events = _collect(research.run_research("出差住宿和餐补标准分别是多少", kb_ids=["kb_default"]))
    prepared = events[-1][1]
    rm = prepared["research"]
    assert rm["planner"] == "llm"
    assert rm["stats"]["rounds"] == 2                      # 第一轮缺口 → 补检第二轮
    assert rm["reflections"][0]["reflector"] == "llm"
    assert rm["stats"]["covered"] == 2
    assert prepared["generator"] == "llm"
    assert "[9]" not in prepared["answer"]                  # 引用越界被清洗
    assert "[1]" in prepared["answer"] and "[2]" in prepared["answer"]
    assert prepared["usage"]["totalTokens"] >= 580 + 120    # 规划/评估 + 报告累计
    assert calls["stream"] == 1
    assert any("证据评估器" in c for c in calls["complete"])


def test_research_round_and_query_budget(monkeypatch):
    monkeypatch.setattr(config, "LLM_ENABLED", True)
    monkeypatch.setattr(config, "LLM_BASE_URL", "https://api.example.com/v1")
    monkeypatch.setattr(config, "RESEARCH_MAX_ROUNDS", 2)
    monkeypatch.setattr(retrieval, "search", lambda q, *a, **k: {"hits": [NOISE_HIT], "counts": {}, "breakdown": {}})

    counter = {"n": 0}

    async def fake_complete(messages, usage_sink=None, **kw):
        if "研究规划器" in messages[0]["content"]:
            return _fake_plan_json()
        counter["n"] += 1
        return json.dumps({"covered": [], "gaps": [{"subId": "sq2", "reason": "缺"}],
                           "nextQueries": [{"subId": "sq2", "query": f"变体查询 {counter['n']}"}]}, ensure_ascii=False)

    async def fake_stream(messages, usage_sink=None):
        yield "报告"

    monkeypatch.setattr(llm, "complete", fake_complete)
    monkeypatch.setattr(llm, "stream_answer", fake_stream)
    events = _collect(research.run_research("出差住宿和餐补标准", kb_ids=["kb_default"], max_rounds=9))
    rm = events[-1][1]["research"]
    assert rm["stats"]["rounds"] == 2                       # maxRounds=9 被钳制到配置上限 2
    assert rm["stats"]["queries"] <= config.RESEARCH_MAX_QUERIES
    assert rm["stats"]["covered"] == 0


def test_research_sensitive_blocks_external_llm(monkeypatch):
    monkeypatch.setattr(config, "LLM_ENABLED", True)
    monkeypatch.setattr(config, "LLM_BASE_URL", "https://api.example.com/v1")
    monkeypatch.setattr(config, "LLM_ALLOW_SENSITIVE_EXTERNAL", False)
    secret = _hit("c_secret", "机密制度.md", "密级条款", "出差住宿标准 550 元属于机密条款。",
                  classification="L3", allow_external=False)
    monkeypatch.setattr(retrieval, "search", lambda q, *a, **k: {"hits": [secret], "counts": {}, "breakdown": {}})

    calls = {"complete": 0}

    async def fake_complete(messages, usage_sink=None, **kw):
        calls["complete"] += 1
        assert "机密条款" not in json.dumps(messages, ensure_ascii=False)  # 证据不得外发
        return json.dumps({"subQuestions": [{"question": "出差住宿标准是多少", "reason": "r"}]}, ensure_ascii=False)

    async def fake_stream(messages, usage_sink=None):
        raise AssertionError("机密证据不得触发外部 LLM 报告生成")
        yield ""

    monkeypatch.setattr(llm, "complete", fake_complete)
    monkeypatch.setattr(llm, "stream_answer", fake_stream)
    events = _collect(research.run_research("出差住宿标准是多少", kb_ids=["kb_default"]))
    prepared = events[-1][1]
    assert prepared["generator"] == "extractive"
    assert prepared["research"]["degraded"] == "sensitive_blocked"
    assert "安全提示" in prepared["answer"]
    assert calls["complete"] == 1                           # 仅规划（只含问题，不含证据）


def test_extractive_report_remaps_citations():
    pool = {"c_stay": dict(STAY_HIT), "c_meal": dict(MEAL_HIT)}
    subqs = [{"id": "sq1", "question": "出差餐补标准是多少", "status": "covered"}]
    per_sub = {"sq1": ["c_meal"]}
    sources = [{"chunkId": "c_stay", "n": 1}, {"chunkId": "c_meal", "n": 2}]
    report, conf = research._extractive_report("出差餐补标准", subqs, pool, per_sub, sources)
    assert "[2]" in report                                   # 子问题内部 [1] → 全局 [2]
    assert conf > 0


# ---------------------------------------------------------------- API 端到端

def _seed_doc():
    content = "# 玄武巡检规范\n\n## 备份周期\n\n玄武巡检系统每日凌晨两点执行全量备份，保留三十天。\n\n## 负责人\n\n玄武巡检负责人为张三。\n"
    return ingest.ingest_buffer("xuanwu-research.md", content.encode(), kb="default", strategy="structure")


def test_research_api_sse_persistence_and_logs(client, admin_token):
    doc = _seed_doc()
    try:
        r = client.post("/api/research", headers=auth_headers(admin_token), json={
            "message": "玄武巡检的备份周期和负责人分别是什么", "kbIds": ["kb_default"],
        })
        assert r.status_code == 200, r.text
        text = r.text
        for ev in ("session", "research_plan", "research_round", "research_reflection", "sources", "done"):
            assert f"event: {ev}" in text, f"missing {ev}"
        done_block = [b for b in text.split("\n\n") if b.startswith("event: done")][0]
        done = json.loads(done_block.split("data: ", 1)[1])
        assert done["research"]["stats"]["rounds"] >= 1
        assert done["research"]["subQuestions"]
        assert done["generator"] == "extractive"            # 测试环境 LLM 关闭
        sid, mid = done["sessionId"], done["messageId"]

        session = client.get(f"/api/sessions/{sid}", headers=auth_headers(admin_token)).json()["session"]
        assistant = [m for m in session["messages"] if m["role"] == "assistant"][-1]
        assert assistant["meta"]["research"]["stats"]["rounds"] >= 1   # 研究过程可回放
        assert assistant["meta"]["sources"]

        logs = client.get("/api/logs?limit=5", headers=auth_headers(admin_token)).json()["logs"]
        assert any(l.get("research") == 1 for l in logs)

        # 深度研究消息不允许普通重新生成
        rr = client.post(f"/api/messages/{mid}/regenerate", headers=auth_headers(admin_token))
        assert rr.status_code == 400 and "深度研究" in rr.json()["error"]

        # 普通问答不受影响
        rc = client.post("/api/chat", headers=auth_headers(admin_token), json={
            "message": "玄武巡检负责人是谁", "kbIds": ["kb_default"]})
        assert rc.status_code == 200 and "event: done" in rc.text
    finally:
        ingest.delete_document(doc["id"])


def test_research_api_validation_and_toggle(client, admin_token, monkeypatch):
    assert client.post("/api/research", headers=auth_headers(admin_token), json={"message": ""}).status_code == 400
    monkeypatch.setattr(config, "RESEARCH_ENABLED", False)
    r = client.post("/api/research", headers=auth_headers(admin_token), json={"message": "测试"})
    assert r.status_code == 403
    monkeypatch.setattr(config, "RESEARCH_ENABLED", True)


def test_research_rate_limit_key():
    was = ratelimit.ENABLED
    ratelimit.ENABLED = True
    try:
        key = "research:rate-test-user"
        ratelimit.check(key, 1, 3600, "深度研究")
        with pytest.raises(Exception) as ei:
            ratelimit.check(key, 1, 3600, "深度研究")
        assert getattr(ei.value, "status_code", None) == 429
    finally:
        ratelimit.ENABLED = was
