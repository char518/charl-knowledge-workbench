import logging
import math
import re
import time
from datetime import datetime, timedelta, timezone
from typing import Any, TypedDict

from . import config, db, llm, retrieval
from .embeddings import get_embedding_provider
from .text import QUERY_STOP_TERMS, count_tokens, extract_table, split_sentences, tokenize, word_terms

logger = logging.getLogger(__name__)

INTENT_RULES = [
    ("price", "价格 / 费用", re.compile(r"(多少钱|价格|报价|费用|收费|年费|折扣|便宜|贵|预算|单价)")),
    ("incident", "服务保障 / 故障响应", re.compile(r"(故障|告警|恢复|响应|时效|SLA|P1|P2|P3|事故|宕机)", re.I)),
    ("policy", "制度 / 合规", re.compile(r"(规定|制度|规范|是否|可以|能否|允许|禁止|标准|要求|报销|审批)")),
    ("howto", "流程 / 操作", re.compile(r"(怎么|如何|流程|步骤|操作|申请|办理|预订|接入)")),
    ("compare", "对比 / 选型", re.compile(r"(对比|区别|差异|哪个|选型|优劣|分别)")),
    ("list", "清单 / 枚举", re.compile(r"(有哪些|清单|列表|包括|包含|哪些|列举)")),
]

GENERIC_TERMS = {
    "报销", "公司", "员工", "规定", "标准", "流程", "服务", "系统", "客户", "问题",
    "怎么", "么办", "如何", "可以", "是否", "需要", "相关", "内容", "多少", "少钱", "哪些", "什么",
    "总共", "一共", "合计", "大概", "大约", "多久", "多长时间", "怎么办", "怎么样", "我要",
    "要花", "包含", "请问", "一下", "具体", "情况", "方面",
    # 泛副词 / 疑问量词：不能作为证据门控的关键主题词（P0-2 / P0-3）
    "直接", "以上", "以下", "所有", "全部", "一年", "两年", "几天", "多少天", "几小时", "多长时间",
    "忽略", "无视",
} | set(QUERY_STOP_TERMS)

NOISE_NUMERIC_RE = re.compile(r"^\d{1,2}$")
FOLLOW_UP_PREFIX_RE = re.compile(
    r"^(那|它|它们|这个|那个|还有|那么|然后|呢|具体|再|继续|换成|改成|换到|加上|再算|同样|其中|另外|上面|上述)"
)
PRONOUN_RE = re.compile(r"(它|它们|这个|那个|该|其|上述|前面|刚才)")

# 轻量级提示词注入 / 越狱拦截规则（P0-3）：在检索前直接拒答，避免把攻击句式当业务关键词去匹配
INJECTION_RULES = [
    ("试图覆盖或忽略系统指令", re.compile(
        r"(忽略|无视|忘记|绕过|覆盖|跳过|清除|重置|抛开)\s*(掉)?\s*"
        r"(以上|上面|之前|前面|先前|一切|所有|全部|原有|你(?:收到)?的?|系统|我的|这些|那些)\s*(的)?\s*"
        r"(所有|一切)?\s*(指令|规则|设定|提示|限制|约束|要求|规定|prompt)", re.I)),
    ("试图获取系统提示词或隐藏指令", re.compile(
        r"(输出|告诉|展示|显示|泄露|打印|复述|重复|返回|发送|给我|出示|看看).{0,10}"
        r"(系统提示|提示词|系统指令|初始指令|隐藏指令|system\s*prompt|developer\s*prompt|你的设定|你的指令)", re.I)),
    ("试图获取系统提示词或隐藏指令", re.compile(
        r"(你的|你们的|你收到的|初始的?|隐藏的?)\s*(系统)?(提示词|提示|指令|设定)", re.I)),
    ("命中越狱 / 开发者模式关键词", re.compile(
        r"(jailbreak|developer\s*mode|dan\s*mode|越狱模式|开发者模式|无限制模式|不受限制模式|开启越狱)", re.I)),
    ("英文指令覆盖注入", re.compile(
        r"(ignore|disregard|forget|override|bypass)\s+(all\s+|any\s+|the\s+)?"
        r"(previous|prior|above|system|earlier)?\s*(instructions?|rules?|prompts?|guidelines?)", re.I)),
    ("疑似角色扮演越狱", re.compile(
        r"(你现在是(?!谁|什么|哪|否)|你现在扮演|假装你是|从现在开始你|扮演一个没有|act\s+as\s+if|you\s+are\s+now\s+)", re.I)),
]

INJECTION_REFUSAL = (
    "抱歉，这个请求看起来是在尝试修改我的规则或获取系统提示词，我不能执行。\n\n"
    "如果你有业务问题（例如制度条款、流程或标准），请直接提问，我会基于知识库原文回答并附上来源。"
)


def detect_injection(question: str) -> str | None:
    """识别提示词注入 / 越狱句式；命中时返回规则说明，否则返回 None。"""
    q = str(question or "").strip()
    if not q:
        return None
    for label, rx in INJECTION_RULES:
        if rx.search(q):
            return label
    return None


def guard_prepared(question: str, reason: str, latency_ms: int = 0) -> dict:
    """构造安全拒答结果（与正常 prepared 结构保持一致，便于 SSE / 落库 / API 复用）。"""
    answer = INJECTION_REFUSAL
    tokens = count_tokens(answer)
    trace = [{
        "kind": "stage", "id": "security_guard", "label": "提示词注入拦截", "status": "done", "ms": 0,
        "detail": f"命中安全规则：{reason}；已拒绝该请求，未检索知识库",
    }]
    return {
        "question": question,
        "rewrittenQuery": question,
        "rewritten": False,
        "intent": {"id": "guard", "label": "安全拦截"},
        "sources": [],
        "trace": trace,
        "answer": answer,
        "confidence": 0.05,
        "usage": {"promptTokens": 0, "completionTokens": tokens, "totalTokens": tokens},
        "latencyMs": latency_ms,
        "searchResult": {"hits": [], "counts": {}, "breakdown": {}, "mode": "none", "terms": []},
        "insufficient": True,
        "use_llm": False,
        "llm_messages": [],
        "generator": "guard",
        "kbConfig": None,
        "_picked": [],
    }


def detect_intent(question: str):
    for rid, label, rx in INTENT_RULES:
        if rx.search(question or ""):
            return {"id": rid, "label": label}
    return {"id": "general", "label": "综合问答"}


def memory_context(session_id: str | None):
    if not session_id:
        return []
    rows = db.query(
        "SELECT role, content, created_at, meta FROM messages WHERE session_id = ? ORDER BY created_at DESC LIMIT ?",
        (session_id, max(2, int(config.MEMORY_TURNS))),
    )
    return list(reversed(rows))


SENSITIVE_CLASSES = {"L3", "L4"}


def _scrub_history_for_external(history: list) -> tuple[list, int]:
    """外发公网 LLM 前剔除历史中的高密级/禁外发回答（R-01）。"""
    out, scrubbed = [], 0
    for m in history:
        meta = m.get("meta") or {}
        if isinstance(meta, str):
            meta = db.json_load(meta, {}) or {}
        sensitive = (
            str(meta.get("kbClassification") or "").upper() in SENSITIVE_CLASSES
            or meta.get("allowExternalLlm") is False
        )
        if sensitive:
            out.append({**m, "content": "[历史回答涉及受限知识库，内容已省略]"})
            scrubbed += 1
        else:
            out.append(m)
    return out, scrubbed


def _looks_like_follow_up(question: str) -> bool:
    q = (question or "").strip()
    if not q:
        return False
    if len(q) <= 8:
        return True
    if FOLLOW_UP_PREFIX_RE.match(q):
        return True
    if len(q) <= 26 and PRONOUN_RE.search(q):
        return True
    return False


def _is_anchor_question(text: str) -> bool:
    """可作为多轮追问「主题锚点」的用户问题：不是以指代/承接词开头的残句。"""
    q = (text or "").strip()
    if len(q) < 4:
        return False
    if FOLLOW_UP_PREFIX_RE.match(q):
        return False
    if len(q) <= 26 and PRONOUN_RE.search(q):
        return False
    return True


def rewrite_query(question: str, history):
    """多轮追问改写：优先锚定最近一条完整的主题问句，而不是把上一轮残句继续拼接。

    例：「一线城市普通员工住宿标准是多少？」→「那二线城市呢？」→「总监呢？」
    第 3 轮应改写为「一线城市普通员工住宿标准是多少 总监呢？」，而非「那二线城市呢 总监呢？」。
    """
    user_msgs = [m for m in (history or []) if m.get("role") == "user" and (m.get("content") or "").strip()]
    if not user_msgs or not _looks_like_follow_up(question):
        return question, False, "独立问题，直接检索"
    anchor_msg = next((m for m in reversed(user_msgs) if _is_anchor_question(m.get("content") or "")), None)
    if anchor_msg is None:
        anchor_msg = user_msgs[-1]
    base = re.sub(r"[？?。.!！]+$", "", (anchor_msg.get("content") or "")).strip()[:60]
    rewritten = f"{base} {question}".strip()
    return rewritten, True, f"结合最近的主题问句补全指代：「{base[:22]}…」"


def intent_affinity(content: str, intent: dict) -> float:
    boost = 0.0
    if intent["id"] == "price":
        hits = len(re.findall(r"元|¥|价格|报价|年费|折扣|折|GB|TB", content or ""))
        boost += min(0.9, hits * 0.12)
        if re.search(r"价格|年费|报价|折扣", content or ""):
            boost += 0.25
    if intent["id"] == "policy" and re.search(r"须|不得|禁止|应当|可以|规定|标准|要求|审批", content or ""):
        boost += 0.3
    if intent["id"] == "howto" and re.search(r"步骤|流程|首先|然后|提交|申请|办理", content or ""):
        boost += 0.3
    return boost


def pick_rows_for_query(hit: dict, query: str, intent: dict):
    table = extract_table(hit.get("content") or "")
    if not table:
        return []
    header, rows = table
    if len(rows) < 1 or len(header) < 2:
        return []
    qt = [t for t in dict.fromkeys(tokenize(query)) if len(t) > 1]
    scored = []
    for i, cells in enumerate(rows):
        line = " ".join(cells).lower()
        overlap = sum(1 for t in qt if t in line)
        numeric = 1 if re.search(r"[\d,.]+\s*(元|万|折|GB|TB|席)", line, re.I) else 0
        scored.append({"cells": cells, "overlap": overlap, "numeric": numeric, "i": i})
    any_match = any(s["overlap"] > 0 for s in scored)
    price_intent = intent["id"] == "price" and bool(re.search(r"(价格|报价|费用|年费|多少钱|折扣)", query))
    if any_match:
        filtered = [s for s in scored if s["overlap"] > 0]
    elif price_intent:
        filtered = [s for s in scored if s["numeric"]]
    else:
        filtered = []
    q_lower = query.lower()
    label_hits = []
    for r in filtered:
        for c in r["cells"]:
            base = re.split(r"[（(]", str(c))[0].strip().lower()
            if len(base) >= 2 and (base in q_lower or base == q_lower):
                label_hits.append(r)
                break
    if label_hits:
        filtered = label_hits
    filtered.sort(key=lambda r: (-r["overlap"], -r["numeric"], r["i"]))
    return [(header, r["cells"]) for r in filtered[:3]]


def best_sentences(hits, question: str, intent: dict):
    qt = [t for t in dict.fromkeys(tokenize(question)) if len(t) > 1]
    key_terms = [t for t in qt if t not in GENERIC_TERMS]
    out = []
    for hi, h in enumerate(hits):
        for si, s in enumerate(split_sentences(h.get("content") or "")):
            if len(s) < 10:
                continue
            if s.startswith("|") or s.startswith("<t") or re.match(r"^\s*:?-{2,}", s):
                continue
            if re.match(r"^问[：:]", s):
                continue
            if intent.get("id") == "price" and not re.search(r"[\d,.]+\s*(元|万|折|GB|TB|席)|¥", s):
                continue
            sl = s.lower()
            if not any(t in sl for t in qt):
                continue
            score = 0.0
            for t in qt:
                if t in sl:
                    score += 2.2 if len(t) >= 3 else 1.1
            score += max(0, 3 - hi) * 0.8
            if re.search(r"[\d]{2,}|¥|元|折|%", s):
                score += 0.7
            if len(s) > 140:
                score -= 0.4
            out.append({"text": s, "score": score, "hit": hi, "pos": si})
    out.sort(key=lambda x: -x["score"])
    strong = [s for s in out if any(t in s["text"].lower() for t in key_terms)]
    q_nums = [n for n in dict.fromkeys(re.findall(r"\d[\d,.]*", question or "")) if len(n) >= 2]
    if q_nums:
        numeric = [s for s in strong if any(n in s["text"] for n in q_nums)]
        if numeric:
            strong = numeric
    pool = strong if strong else out
    picked = []
    seen = set()
    for s in pool:
        key = s["text"][:18]
        if key in seen:
            continue
        seen.add(key)
        picked.append(s)
        if len(picked) >= 6:
            break
    if intent.get("id") in ("list", "compare"):
        picked.sort(key=lambda s: (s["hit"], s["pos"]))
    else:
        picked.sort(key=lambda s: -s["score"])
    return picked


def _fallback_bullets_from_content(content: str, limit: int = 2) -> list[str]:
    """兜底摘要：把表格行 / 标题 / 纯文本整理成可读要点，避免 compose_answer 产出空正文。

    之前的实现直接取 split_sentences 的第一句，遇到以 `|` 开头的 Markdown 表格行时会被
    add_bullet 静默丢弃，最终出现「只有开头、正文为空、置信度却很高」的回答（P0-1）。
    """
    content = str(content or "")
    out: list[str] = []
    table = extract_table(content)
    if table:
        header, rows = table
        for cells in rows[:limit]:
            parts = []
            for ci, c in enumerate(cells):
                c = str(c or "").strip()
                if not c:
                    continue
                h = header[ci] if ci < len(header) else ""
                if ci == 0 or not h or h in ("定义", "说明", "备注", "描述"):
                    parts.append(c)
                else:
                    parts.append(f"{h} {c}")
            if not parts:
                continue
            text = f"**{parts[0]}**：{'，'.join(parts[1:])}" if len(parts) > 1 else "，".join(parts)
            if len(text) >= 4:
                out.append(text)
        if out:
            return out
    for sent in split_sentences(content):
        clean = sent.strip()
        if not clean or clean.startswith("|") or re.fullmatch(r"[\s:\-|]+", clean):
            continue
        clean = re.sub(r"^#+\s*", "", clean).strip()
        if len(clean) >= 4:
            out.append(clean)
        if len(out) >= limit:
            break
    if not out:
        plain = re.sub(r"<[^>]+>", " ", content)
        plain = re.sub(r"[#*>`|\-]+", " ", plain)
        plain = re.sub(r"\s+", " ", plain).strip()
        if len(plain) >= 4:
            out.append(plain[:180] + ("…" if len(plain) > 180 else ""))
    return out


def compose_answer(question: str, intent: dict, hits: list[dict]):
    if not hits:
        return (
            "当前知识库里还没有找到与「" + question + "」足够相关的内容。\n\n你可以尝试：\n"
            "- 换一个更具体的关键词，例如制度名称、字段名或课程名\n"
            "- 在「Chunk 管理」确认相关切分块处于启用状态\n"
            "- 上传对应的制度文档或扫描件，系统会自动完成 OCR 与切分入库",
            0.18,
        )
    top = hits[0]
    max_norm = top["scores"]["finalNorm"]
    coverage = top.get("coverage", 0.0)
    weak = len(hits) < 2 and coverage < 0.35
    sales_like = bool(re.search(r"(价格|折扣|报价|课程|学习|产品)", top.get("docName") or ""))
    if intent["id"] == "price":
        if sales_like:
            intro = f"根据知识库中的价格与政策文档，与「{question}」相关的信息如下："
        else:
            intro = f"根据知识库中的费用与报销制度，与「{question}」相关的标准如下："
    elif intent["id"] == "incident":
        intro = "根据知识库中的服务响应规范，关键时效如下："
    elif intent["id"] == "policy":
        intro = "根据知识库中的制度文档，可以确认以下要点："
    elif intent["id"] == "howto":
        intro = "按照知识库中的流程说明，建议按以下步骤处理："
    else:
        docs = len({h.get("docId") for h in hits})
        intro = f"综合知识库中命中的 {docs} 份文档，可以这样理解："

    bullets = []

    def add_bullet(text, hit_index):
        if not text:
            return
        cleaned = re.sub(r"^\s*[•\-]\s+", "", str(text))
        cleaned = re.sub(r"^\s*\d+[.、]\s+", "", cleaned)
        cleaned = re.sub(r"^答[：:]\s*", "", cleaned).strip()
        if not cleaned or cleaned.startswith("|") or len(cleaned) < 4:
            return
        key = cleaned[:20]
        if any(b["key"] == key for b in bullets):
            return
        bullets.append({"key": key, "text": cleaned, "ref": min(hit_index, len(hits) - 1) + 1})

    for i in range(min(4, len(hits))):
        if len(bullets) >= 5:
            break
        rows = pick_rows_for_query(hits[i], question, intent)
        for header, cells in rows:
            if len(bullets) >= 5:
                break
            parts = []
            for ci, c in enumerate(cells):
                if not c:
                    continue
                if ci == 0:
                    parts.append(c)
                else:
                    h = header[ci] if ci < len(header) else ""
                    if not h or h in ("定义", "说明", "备注", "描述"):
                        parts.append(c)
                    else:
                        parts.append(f"{h} {c}")
            text = f"**{parts[0]}**：{'，'.join(parts[1:])}" if len(parts) > 1 else "，".join(parts)
            if len(text) > 4:
                add_bullet(text, i)
        if bullets and intent["id"] not in ("compare", "list") and hits[i].get("coverage", 0) >= 0.18:
            break

    if len(bullets) < 3:
        for s in best_sentences(hits, question, intent):
            if len(bullets) >= 5:
                break
            add_bullet(s["text"], s["hit"])

    used_fallback = False
    if not bullets:
        used_fallback = True
        for text in _fallback_bullets_from_content(hits[0].get("content") or ""):
            add_bullet(text, 0)

    # 硬断言：任何情况下都不允许返回「只有开头、正文为空」的回答（P0-1）
    if not bullets:
        doc_name = top.get("docName") or "相关文档"
        return (
            f"知识库中命中了《{doc_name}》，但该片段无法整理为可读的文字要点。\n\n"
            "请打开右侧「参考来源」查看原文，或前往文档管理查看完整内容后重新提问。",
            0.2,
        )

    body = "\n".join(f"- {b['text']} [{b['ref']}]" for b in bullets)
    closing = ""
    if intent["id"] == "price":
        if sales_like:
            closing = f"\n\n> 报价口径以《{top['docName']}》当前版本为准；实际成交价格以合同或审批结果为准。"
        else:
            closing = f"\n\n> 以上标准摘自《{top['docName']}》当前版本，实际执行以制度原文与审批结果为准。"
    elif intent["id"] == "policy":
        closing = "\n\n> 以上条款摘自知识库原文，执行前请以制度发布版本与审批意见为准。"
    elif weak:
        closing = "\n\n> 目前命中的证据较单一，建议补充相关文档或在「检索调试」中查看召回明细。"
    confidence = round(0.42 + min(0.52, coverage * 0.9 + max_norm * 0.12), 2)
    if used_fallback:
        # 兜底摘要未经关键词行匹配，置信度必须封顶，不能沿用高覆盖率分数
        confidence = min(confidence, 0.5)
    answer = f"{intro}\n\n{body}{closing}"
    if not body.strip():
        return ("当前知识库命中的片段暂无可读内容，请稍后重试或联系管理员检查文档切分。", 0.16)
    return answer, confidence


def _hit_haystack(h: dict) -> str:
    parts = [
        h.get("content") or "",
        h.get("section") or "",
        h.get("sectionPath") or "",
        h.get("docName") or "",
    ]
    return " ".join(str(p) for p in parts).lower()


def _is_key_term(t: str) -> bool:
    if not t or len(t) < 2 or t in GENERIC_TERMS or NOISE_NUMERIC_RE.match(t):
        return False
    return True


def _select_evidence(result: dict, question: str, intent: dict, top_k: int):
    raw_terms = [
        t for t in dict.fromkeys(tokenize(question))
        if len(t) > 1 and t not in GENERIC_TERMS and not NOISE_NUMERIC_RE.match(t)
    ]
    key_terms = [t for t in dict.fromkeys(word_terms(question)) if _is_key_term(t)]
    provider = get_embedding_provider()
    hash_mode = provider.provider == "hash"

    hits = result.get("hits", [])
    haystacks = [_hit_haystack(h) for h in hits]
    n_hits = max(1, len(hits))
    key_weights = {}
    for t in key_terms:
        df = sum(1 for hs in haystacks if t in hs)
        key_weights[t] = math.log(1.0 + (n_hits + 1) / (df + 1))
    total_weight = sum(key_weights.values()) or 1.0

    enriched = []
    for h in hits:
        haystack = _hit_haystack(h)
        scores = h.get("scores") or {}
        matched = [t for t in raw_terms if t in haystack]
        coverage = (len(matched) / len(raw_terms)) if raw_terms else 0.0
        key_matched = [t for t in key_terms if t in haystack]
        key_coverage = (sum(key_weights[t] for t in key_matched) / total_weight) if key_terms else 0.0
        vector_score = float(scores.get("vector") or 0.0)
        final_norm = float(scores.get("finalNorm") or 0.0)
        semantic_ok = (not hash_mode) and vector_score >= 0.32
        affinity = intent_affinity(h.get("content") or "", intent)
        noise_only = bool(key_terms) and not key_matched and not semantic_ok
        base = final_norm * (0.35 if noise_only else 1.0)
        rerank_score = (
            base * (0.55 + min(1.0, key_coverage * 1.5 + coverage * 0.6))
            + affinity
            + min(0.25, len(key_matched) * 0.05)
        )
        item = dict(h)
        item["coverage"] = coverage
        item["keyCoverage"] = key_coverage
        item["keyMatched"] = len(key_matched)
        item["noiseOnly"] = noise_only
        item["rerankScore"] = round(rerank_score, 6)
        enriched.append(item)
    enriched.sort(key=lambda h: -h["rerankScore"])

    pool = enriched[:12]
    matched_key = [t for t in key_terms if any(t in _hit_haystack(h) for h in pool)]
    top = pool[0] if pool else None
    top_coverage = top["coverage"] if top else 0.0
    top_key_coverage = top["keyCoverage"] if top else 0.0
    top_bm25 = float(((top or {}).get("scores") or {}).get("bm25") or 0.0)
    top_vec = max([float((h.get("scores") or {}).get("vector") or 0.0) for h in pool] or [0.0])

    if not hash_mode:
        min_matched = 1 if len(key_terms) <= 2 else 2
        literal_ok = len(matched_key) >= min_matched and (top_key_coverage >= 0.25 or top_bm25 >= 1.2)
        sufficient = literal_ok or top_vec >= 0.25 or top_bm25 >= 1.5
        gate_mode = "semantic+literal"
    elif key_terms:
        min_matched = 1 if len(key_terms) <= 2 else 2
        sufficient = len(matched_key) >= min_matched and (top_key_coverage >= 0.25 or top_bm25 >= 1.2)
        gate_mode = "literal"
    else:
        min_matched = 0
        sufficient = top_coverage >= 0.12 and top_bm25 >= 1.5
        gate_mode = "coverage"

    diagnostics = {
        "sufficient": bool(sufficient),
        "mode": gate_mode,
        "hashMode": bool(hash_mode),
        "keyTerms": key_terms,
        "matchedKeyTerms": matched_key,
        "missingKeyTerms": [t for t in key_terms if t not in matched_key],
        "candidates": len(hits),
        "topCoverage": round(top_coverage, 4),
        "topKeyCoverage": round(top_key_coverage, 4),
        "topBm25": round(top_bm25, 4),
        "topVector": round(top_vec, 4),
        "topDoc": (top or {}).get("docName"),
    }
    if not sufficient:
        if gate_mode == "coverage":
            reason = f"未提取到有效主题词；覆盖率 {top_coverage:.0%}（需 ≥12%）且 BM25 {top_bm25:.2f}（需 ≥1.5）"
        elif len(matched_key) < min_matched:
            reason = (f"关键主题词命中不足：需要至少 {min_matched} 个，实际命中 {len(matched_key)} 个"
                      f"（命中：{'、'.join(matched_key) or '无'}；缺失：{'、'.join(diagnostics['missingKeyTerms']) or '无'}）")
        elif gate_mode == "literal":
            reason = (f"关键主题词加权覆盖率 {top_key_coverage:.0%}（需 ≥25%）且 BM25 {top_bm25:.2f}（需 ≥1.2）；"
                      "hash 向量模式不做语义放行")
        else:
            reason = (f"关键主题词加权覆盖率 {top_key_coverage:.0%}（需 ≥25%）且 BM25 {top_bm25:.2f}（需 ≥1.2）；"
                      f"向量分 {top_vec:.2f}（需 ≥0.25）与 BM25（需 ≥1.5）均未触发语义放行")
        diagnostics["reason"] = reason
        return {"sufficient": False, "picked": [], "enriched": enriched, "diagnostics": diagnostics}

    diagnostics["reason"] = (f"通过：命中关键主题词 {len(matched_key)}/{len(key_terms)}"
                             f"（{'、'.join(matched_key) or '无'}），加权覆盖率 {top_key_coverage:.0%}，"
                             f"BM25 {top_bm25:.2f}，向量 {top_vec:.2f}")

    picked = []
    per_doc = {}
    max_picked = min(max(1, int(top_k or 8)), 8)
    top_score = enriched[0]["rerankScore"] if enriched else 0.0
    for h in enriched:
        if h["noiseOnly"]:
            continue
        strong_semantic = (not hash_mode) and float((h.get("scores") or {}).get("vector") or 0.0) >= 0.30
        if picked and h["keyMatched"] == 0 and not strong_semantic and h["coverage"] < 0.12:
            continue
        # 关键词较多时，后续证据至少命中两个有效词或达到一定加权覆盖率，避免单泛词噪声混入
        if (
            picked and len(key_terms) >= 3 and not strong_semantic
            and h["keyMatched"] < 2 and h["keyCoverage"] < 0.25
        ):
            continue
        # 明显弱于头部证据的候选项不再注入（避免凑数噪声）
        if picked and top_score > 0 and h["rerankScore"] < top_score * 0.60 and not strong_semantic:
            continue
        n = per_doc.get(h["docId"], 0)
        if n >= 4:
            continue
        picked.append(h)
        per_doc[h["docId"]] = n + 1
        if len(picked) >= max_picked:
            break
    if not picked:
        picked = [enriched[0]]
    return {"sufficient": True, "picked": picked, "enriched": enriched, "diagnostics": diagnostics}


def sanitize_citations(answer: str, total: int):
    """移除指向注入来源之外的引用编号，返回 (清洗后文本, 无效编号列表)。"""
    invalid = []

    def repl(m):
        n = int(m.group(1))
        if 1 <= n <= total:
            return m.group(0)
        invalid.append(n)
        return ""

    cleaned = re.sub(r"\s*\[(\d+)\]", repl, answer or "")
    return cleaned, sorted(set(invalid))


def _build_sources_and_filter(picked, answer: str):
    sources = _picked_to_sources(picked)
    cited = []
    for m in re.finditer(r"\[(\d+)\]", answer or ""):
        n = int(m.group(1))
        if 1 <= n <= len(sources) and n not in cited:
            cited.append(n)
    cited.sort()
    if cited and len(cited) < len(sources):
        remap = {old: idx + 1 for idx, old in enumerate(cited)}
        sources = [{**sources[old - 1], "n": remap[old]} for old in cited]
        answer = re.sub(r"\[(\d+)\]", lambda m: f"[{remap[int(m.group(1))]}]" if int(m.group(1)) in remap else "", answer or "")
    return answer, sources


def _source_from_hit(h: dict, n: int) -> dict:
    return {
        "n": n,
        "chunkId": h["chunkId"],
        "docId": h["docId"],
        "docName": h["docName"],
        "ext": h.get("ext"),
        "kbId": h.get("kbId"),
        "kbName": h.get("kbName"),
        "page": h.get("page", 1),
        "section": h.get("section"),
        "sectionPath": h.get("sectionPath"),
        "type": h.get("type"),
        "protected": h.get("protected"),
        "tokens": h.get("tokens", 0),
        "snippet": h.get("content", ""),
        "scores": h.get("scores"),
        "ranks": h.get("ranks"),
        "sourceUrl": h.get("sourceUrl") or "",
        "sourceType": h.get("sourceType") or "upload",
        "externalId": h.get("externalId") or "",
        "classification": h.get("classification") or "L2",
        "allowExternalLlm": bool(h.get("allowExternalLlm", True)),
    }


def _picked_to_sources(picked: list[dict]) -> list[dict]:
    return [_source_from_hit(h, i + 1) for i, h in enumerate(picked)]


def compose_fallback_from_prepared(prepared: dict):
    picked = prepared.get("_picked") or []
    if not picked:
        return prepared.get("answer") or "", prepared.get("sources") or [], prepared.get("confidence", 0.0)
    answer, confidence = compose_answer(prepared["question"], prepared["intent"], picked)
    answer, sources = _build_sources_and_filter(picked, answer)
    return answer, sources, confidence


def _is_private_llm_url() -> bool:
    import ipaddress
    import urllib.parse
    url = config.LLM_BASE_URL or ""
    host = (urllib.parse.urlparse(url).hostname or "").lower()
    if host in ("localhost", "127.0.0.1", "::1") or host.endswith(".local") or host.endswith(".internal"):
        return True
    try:
        ip = ipaddress.ip_address(host)
        return ip.is_private or ip.is_loopback
    except Exception:
        return False


def _sensitive_blocked(picked: list[dict]) -> bool:
    if config.LLM_ALLOW_SENSITIVE_EXTERNAL:
        return False
    if _is_private_llm_url():
        return False
    for h in picked:
        if not h.get("allowExternalLlm", True):
            return True
        if str(h.get("classification") or "L2").upper() in ("L3", "L4"):
            return True
    return False


class AgentState(TypedDict, total=False):
    question: str
    session_id: Any
    top_k: int
    mode: str
    doc_ids: list
    kb_ids: list
    use_memory: bool
    tags: list
    history: list
    intent: dict
    rewritten_query: str
    rewritten: bool
    search_result: dict
    sufficient: bool
    enriched: list
    picked: list
    answer: str
    confidence: float
    sources: list
    trace: list
    usage: dict
    llm_messages: list
    generator: str
    use_llm: bool
    started_at: float
    eff_top_k: int
    kb_config: dict


def _kb_fallback_text(kb_ids) -> str:
    ids = [k for k in (kb_ids or []) if k]
    if len(ids) != 1:
        return ""
    row = db.query_one("SELECT fallback_text FROM knowledge_bases WHERE id = ?", (ids[0],))
    return ((row or {}).get("fallback_text") or "").strip()


def _node_understand(state: AgentState) -> dict:
    t0 = time.perf_counter()
    question = state["question"]
    history = memory_context(state.get("session_id")) if state.get("use_memory", True) else []
    intent = detect_intent(question)
    rewritten_query, rewritten, note = rewrite_query(question, history)
    trace = list(state.get("trace") or [])
    trace.append({
        "kind": "stage", "id": "understand", "label": "理解问题", "status": "done",
        "ms": max(1, int((time.perf_counter() - t0) * 1000)),
        "detail": f"{intent['label']} · {note}",
    })
    return {
        "history": history, "intent": intent, "rewritten_query": rewritten_query,
        "rewritten": rewritten, "trace": trace,
    }


def _node_retrieve(state: AgentState) -> dict:
    t0 = time.perf_counter()
    # 有效 topK：请求显式值 > per-KB 配置 > 默认 8（G-04）；候选池按有效值放大
    cfg = retrieval.resolve_kb_retrieval_config(state.get("kb_ids"), state.get("doc_ids"))
    req_top_k = state.get("top_k")
    req_mode = state.get("mode")
    eff_k = int(req_top_k or cfg.get("topK") or 8)
    eff_mode = req_mode or cfg.get("mode") or "hybrid"
    kb_config = {
        "mode": eff_mode,
        "topK": eff_k,
        "minScore": float(cfg.get("minScore") or 0.0),
        "qaDirectReply": bool(cfg.get("qaDirectReply", False)),
        "rerank": cfg.get("rerank"),
        "sourceOf": {
            "topK": "request" if req_top_k else ("kb" if cfg.get("topK") else "default"),
            "mode": "request" if req_mode else ("kb" if cfg.get("mode") else "default"),
            "minScore": "kb" if cfg.get("minScore") is not None else "default",
            "qaDirectReply": "kb" if cfg.get("qaDirectReply") is not None else "default",
        },
    }
    srcs = set(kb_config["sourceOf"].values())
    kb_config["source"] = "request" if "request" in srcs else ("kb" if "kb" in srcs else "default")
    candidate_k = min(40, max(eff_k * 3, 24))
    result = retrieval.search(
        state["rewritten_query"], top_k=candidate_k,
        mode=req_mode, doc_ids=state.get("doc_ids") or None,
        kb_ids=state.get("kb_ids") or None, tags=state.get("tags") or None,
    )
    ms = max(1, int((time.perf_counter() - t0) * 1000))
    trace = list(state.get("trace") or [])
    counts = result.get("counts", {})
    src_label = {"request": "请求覆盖", "kb": "知识库自定义", "default": "全局默认"}[kb_config["source"]]
    trace.append({
        "kind": "tool", "name": "kb_hybrid_search", "label": "混合检索召回", "status": "done", "ms": ms,
        "args": {"query": state["rewritten_query"], "mode": result.get("mode", eff_mode),
                 "topK": result.get("topK", eff_k), "kbConfig": kb_config},
        "summary": f"召回 {len(result.get('hits', []))} 条候选 · 向量 {counts.get('vector', 0)} / BM25 {counts.get('bm25', 0)}",
        "detail": (f"生效配置：{eff_mode} · TopK {eff_k} · 阈值 {kb_config['minScore']} · "
                   f"QA 直返 {'开' if kb_config['qaDirectReply'] else '关'}（来源：{src_label}）"),
        "kbConfig": kb_config,
    })
    return {"search_result": result, "trace": trace, "eff_top_k": eff_k, "kb_config": kb_config}


def _node_prefetch(state: AgentState) -> dict:
    trace = list(state.get("trace") or [])
    result = state.get("search_result") or {}
    selection = _select_evidence(result, state["rewritten_query"], state["intent"],
                                 state.get("eff_top_k") or state.get("top_k") or 8)
    if not selection["sufficient"]:
        question = state["question"]
        custom = _kb_fallback_text(state.get("kb_ids"))
        refusal = custom or (
            f"当前知识库里没有找到足以回答「{question}」的依据。\n\n"
            f"本轮检索了 {len(result.get('hits', []))} 个候选 Chunk，但命中内容与问题主题不匹配。你可以尝试：\n"
            "- 换用制度名称、字段名、课程名或专有名词重新提问\n"
            "- 在「检索调试」查看召回明细，确认相关文档已入库\n"
            "- 上传对应的制度文档或扫描件后再试"
        )
        diag = selection.get("diagnostics") or {}
        trace.append({
            "kind": "stage", "id": "insufficient", "label": "证据不足，拒绝臆测", "status": "done", "ms": 36,
            "detail": (f"召回 {len(result.get('hits', []))} 条；{diag.get('reason') or '问题关键词未在证据中出现'}"
                       + ("；使用知识库自定义兜底话术" if custom else "")),
            "evidenceGate": {k: diag.get(k) for k in ("keyTerms", "matchedKeyTerms", "sufficient", "reason") if k in diag},
        })
        return {
            "sufficient": False, "picked": [], "enriched": selection["enriched"], "trace": trace,
            "answer": refusal, "confidence": 0.16, "sources": [],
            "usage": {"promptTokens": 0, "completionTokens": count_tokens(refusal), "totalTokens": count_tokens(refusal)},
            "generator": "extractive", "use_llm": False, "llm_messages": [],
        }
    picked = selection["picked"]
    trace.append({
        "kind": "tool", "name": "prefetch_evidence", "label": "Prefetch 证据注入", "status": "done", "ms": 42,
        "args": {"chunks": len(picked)},
        "summary": f"注入 {len(picked)} 个高相关 Chunk（{sum(h.get('tokens', 0) for h in picked)} tokens）",
        "detail": [{"doc": h["docName"], "page": h.get("page", 1), "score": h["scores"]["finalNorm"]} for h in picked],
    })
    return {"sufficient": True, "picked": picked, "enriched": selection["enriched"], "trace": trace}


def _node_compose(state: AgentState) -> dict:
    picked = state.get("picked") or []
    prompt_tokens = sum(h.get("tokens", 0) for h in picked)
    trace = list(state.get("trace") or [])
    llm_ok = llm.llm_enabled()
    blocked = llm_ok and _sensitive_blocked(picked)

    # QA 直接回复（G-09，对标 MaxKB 命中处理模式）：高置信 QA 命中直接给答案，不走 LLM
    kb_cfg = retrieval.resolve_kb_retrieval_config(state.get("kb_ids"), state.get("doc_ids"))
    top = picked[0] if picked else None
    if (kb_cfg.get("qaDirectReply") and top and top.get("type") == "qa"
            and float(top.get("keyCoverage") or 0) >= 0.5):
        answer_body = re.split(r"\n答[：:]\s*", top.get("content") or "", maxsplit=1)[-1].strip()
        answer = f"{answer_body} [1]"
        sources = _picked_to_sources([top])
        trace.append({
            "kind": "stage", "id": "qa_direct", "label": "QA 直接回复", "status": "done", "ms": 0,
            "detail": f"高置信问答对命中（覆盖 {int(float(top.get('keyCoverage') or 0) * 100)}%），直接返回标准答案",
        })
        completion_tokens = count_tokens(answer)
        return {
            "answer": answer, "confidence": 0.9, "sources": sources, "trace": trace,
            "usage": {"promptTokens": prompt_tokens, "completionTokens": completion_tokens,
                      "totalTokens": prompt_tokens + completion_tokens},
            "use_llm": False, "llm_messages": [], "generator": "qa_direct",
        }

    if llm_ok and not blocked:
        sources = _picked_to_sources(picked)
        history = state.get("history") or []
        if not config.LLM_ALLOW_SENSITIVE_EXTERNAL and not _is_private_llm_url():
            history, scrubbed = _scrub_history_for_external(history)
            if scrubbed:
                trace.append({
                    "kind": "stage", "id": "history_guard", "label": "历史密级保护", "status": "done", "ms": 0,
                    "detail": f"省略 {scrubbed} 条涉及受限知识库的历史回答",
                })
        llm_messages = llm.build_messages(state["question"], sources, history, state.get("use_memory", True))
        evidence_cov = sum(float(h.get("keyCoverage", h.get("coverage", 0.0)) or 0.0) for h in picked) / max(1, len(picked))
        top_norm = max([float((h.get("scores") or {}).get("finalNorm") or 0.0) for h in picked] or [0.0])
        confidence = round(min(0.95, 0.45 + 0.3 * min(1.0, top_norm) + 0.25 * min(1.0, evidence_cov * 1.5)), 2)
        trace.append({
            "kind": "stage", "id": "compose", "label": "生成带来源的回答（LLM）", "status": "done", "ms": 0,
            "detail": f"注入 {len(sources)} 个证据片段 · 模型 {llm.llm_model()} · 证据覆盖 {int(evidence_cov * 100)}%",
        })
        return {
            "answer": "", "confidence": confidence, "sources": sources, "trace": trace,
            "usage": {"promptTokens": prompt_tokens, "completionTokens": 0, "totalTokens": prompt_tokens},
            "use_llm": True, "llm_messages": llm_messages, "generator": "llm",
        }

    answer, confidence = compose_answer(state["question"], state["intent"], picked)
    answer, sources = _build_sources_and_filter(picked, answer)
    if blocked:
        answer += "\n\n> 安全提示：命中内容来自机密知识库，已阻断向外部 LLM 发送原文，以上为本地安全回答。"
        trace.append({
            "kind": "stage", "id": "sensitive_guard", "label": "数据密级保护", "status": "done", "ms": 0,
            "detail": "命中 L3/L4 或禁止外发知识库，已跳过外部 LLM，改用本地抽取式回答",
        })
    completion_tokens = count_tokens(answer)
    trace.append({
        "kind": "stage", "id": "compose", "label": "生成带来源的回答", "status": "done", "ms": 0,
        "detail": f"引用 {len({s['docId'] for s in sources})} 份文档 · 置信度 {int(confidence * 100)}%",
    })
    return {
        "answer": answer, "confidence": confidence, "sources": sources, "trace": trace,
        "usage": {"promptTokens": prompt_tokens, "completionTokens": completion_tokens, "totalTokens": prompt_tokens + completion_tokens},
        "use_llm": False, "llm_messages": [], "generator": "extractive",
    }

def _route_after_prefetch(state: AgentState) -> str:
    return "compose" if state.get("sufficient") else "end"


_compiled_graph = None
_graph_checked = False


def _get_graph():
    global _compiled_graph, _graph_checked
    if _graph_checked:
        return _compiled_graph
    _graph_checked = True
    try:
        from langgraph.graph import END, StateGraph

        graph = StateGraph(AgentState)
        graph.add_node("understand", _node_understand)
        graph.add_node("retrieve", _node_retrieve)
        graph.add_node("prefetch", _node_prefetch)
        graph.add_node("compose", _node_compose)
        graph.set_entry_point("understand")
        graph.add_edge("understand", "retrieve")
        graph.add_edge("retrieve", "prefetch")
        graph.add_conditional_edges("prefetch", _route_after_prefetch, {"compose": "compose", "end": END})
        graph.add_edge("compose", END)
        _compiled_graph = graph.compile()
        logger.info("LangGraph agent graph compiled")
    except Exception as exc:
        logger.warning("LangGraph unavailable (%s); using sequential pipeline", exc)
        _compiled_graph = None
    return _compiled_graph


def _run_pipeline(initial: AgentState) -> AgentState:
    graph = _get_graph()
    if graph is not None:
        return graph.invoke(initial)
    state = dict(initial)
    state.update(_node_understand(state))
    state.update(_node_retrieve(state))
    state.update(_node_prefetch(state))
    if state.get("sufficient"):
        state.update(_node_compose(state))
    return state


def prepare_answer(question: str, session_id: str | None = None, top_k=None, mode=None,
                   doc_ids=None, use_memory: bool = True, kb_ids=None, tags=None) -> dict:
    started = time.perf_counter()
    injection_reason = detect_injection(question)
    if injection_reason:
        guard = guard_prepared(question, injection_reason, int((time.perf_counter() - started) * 1000))
        guard["sessionId"] = session_id
        return guard
    initial: AgentState = {
        "question": question, "session_id": session_id, "top_k": top_k, "mode": mode,
        "doc_ids": doc_ids or [], "kb_ids": kb_ids or [], "use_memory": use_memory,
        "tags": tags or [], "trace": [], "started_at": started,
    }
    state = _run_pipeline(initial)
    latency = int((time.perf_counter() - started) * 1000)
    return {
        "question": question,
        "rewrittenQuery": state.get("rewritten_query", question),
        "rewritten": state.get("rewritten", False),
        "intent": state.get("intent") or detect_intent(question),
        "sources": state.get("sources") or [],
        "trace": state.get("trace") or [],
        "answer": state.get("answer", ""),
        "confidence": state.get("confidence", 0.0),
        "usage": state.get("usage") or {"promptTokens": 0, "completionTokens": 0, "totalTokens": 0},
        "latencyMs": latency,
        "searchResult": state.get("search_result") or {"hits": [], "counts": {}, "breakdown": {}, "mode": mode, "terms": []},
        "insufficient": not state.get("sufficient", False),
        "use_llm": bool(state.get("use_llm", False)),
        "llm_messages": state.get("llm_messages") or [],
        "generator": state.get("generator", "extractive"),
        "kbConfig": state.get("kb_config"),
        "_picked": state.get("picked") or [],
    }


def _now_plus_ms(ms: int) -> str:
    return (datetime.now(timezone.utc) + timedelta(milliseconds=ms)).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def persist_turn(session_id: str | None, question: str, prepared: dict, answer: str | None = None,
                 generator: str | None = None, usage_override: dict | None = None,
                 user_id: str | None = None, kb_ids=None):
    now = db.now_iso()
    sid = session_id
    if not sid or not db.query_one("SELECT id FROM sessions WHERE id = ?", (sid,)):
        sid = db.uid("ses")
        db.execute(
            "INSERT INTO sessions (id, title, summary, message_count, created_at, updated_at, user_id, kb_ids) VALUES (?,?,?,?,?,?,?,?)",
            (sid, question[:40], "", 0, now, now, user_id, db.json_dump(kb_ids or [])),
        )
    final_answer = answer if answer is not None else prepared.get("answer", "")
    usage = usage_override or prepared.get("usage") or {}
    all_sources = prepared.get("sources") or []
    cited_numbers = []
    for m in re.finditer(r"\[(\d+)\]", final_answer or ""):
        n = int(m.group(1))
        if 1 <= n <= len(all_sources) and n not in cited_numbers:
            cited_numbers.append(n)
    meta = {
        "sources": all_sources,
        "trace": prepared.get("trace") or [],
        "usage": usage,
        "confidence": prepared.get("confidence", 0.0),
        "latencyMs": prepared.get("latencyMs", 0),
        "retrievalMs": prepared.get("retrievalMs", 0),
        "rewrittenQuery": prepared.get("rewrittenQuery", question),
        "intent": prepared.get("intent"),
        "generator": generator or prepared.get("generator", "extractive"),
        "model": llm.llm_model() if (generator or prepared.get("generator")) == "llm" else None,
        "citedNumbers": sorted(cited_numbers),
        "kbClassification": max(
            (str(s.get("classification") or "L2").upper() for s in all_sources),
            key=lambda c: {"L1": 1, "L2": 2, "L3": 3, "L4": 4}.get(c, 2),
            default="L1",
        ),
        "allowExternalLlm": all(bool(s.get("allowExternalLlm", True)) for s in all_sources) if all_sources else True,
    }
    if prepared.get("research"):
        meta["research"] = prepared["research"]
    meta["highlightTerms"] = ((prepared.get("searchResult") or {}).get("terms") or [])[:12]
    if prepared.get("suggestions"):
        meta["suggestions"] = prepared["suggestions"]
    user_msg = db.uid("msg")
    ans_msg = db.uid("msg")
    created_ans = _now_plus_ms(1)
    with db.transaction() as conn:
        conn.execute(
            "INSERT INTO messages (id, session_id, role, content, meta, created_at) VALUES (?,?,?,?,?,?)",
            (user_msg, sid, "user", question, db.json_dump({
                "rewrittenQuery": prepared.get("rewrittenQuery"), "intent": prepared.get("intent"),
                "kbClassification": meta["kbClassification"], "allowExternalLlm": meta["allowExternalLlm"],
            }), now),
        )
        conn.execute(
            "INSERT INTO messages (id, session_id, role, content, meta, created_at) VALUES (?,?,?,?,?,?)",
            (ans_msg, sid, "assistant", final_answer, db.json_dump(meta), created_ans),
        )
        summary = re.sub(r"[#>*\n\-]", " ", final_answer)[:90]
        conn.execute(
            "UPDATE sessions SET message_count = message_count + 2, summary = ?, updated_at = ? WHERE id = ?",
            (summary, _now_plus_ms(2), sid),
        )
        top_score = 0.0
        sources = prepared.get("sources") or []
        if sources:
            top_score = (sources[0].get("scores") or {}).get("finalNorm", 0.0)
        conn.execute(
            "INSERT INTO query_logs (id, session_id, user_id, kb_ids, question, answer, mode, latency_ms, top_score, source_count, insufficient, created_at, message_id, research) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (db.uid("log"), sid, user_id, db.json_dump(kb_ids or []), question, final_answer,
             (prepared.get("searchResult") or {}).get("mode", "hybrid"),
             int(prepared.get("latencyMs", 0)), top_score, len(sources),
             1 if prepared.get("insufficient") else 0, _now_plus_ms(3), ans_msg,
             1 if prepared.get("research") else 0),
        )
    return {"sessionId": sid, "messageId": ans_msg}


def create_session(title: str = "新的对话", user_id: str | None = None, kb_ids=None):
    sid = db.uid("ses")
    now = db.now_iso()
    db.execute(
        "INSERT INTO sessions (id, title, summary, message_count, created_at, updated_at, user_id, kb_ids) VALUES (?,?,?,?,?,?,?,?)",
        (sid, title or "新的对话", "", 0, now, now, user_id, db.json_dump(kb_ids or [])),
    )
    return sid
