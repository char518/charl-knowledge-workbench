import html
import math
import re
import struct
import threading

EMBED_DIM = 512

STOP = {
    "的", "了", "是", "在", "和", "与", "及", "或", "有", "为", "对", "中", "上", "下", "个",
    "我们", "你们", "他们", "这个", "那个", "如何", "怎么", "什么", "哪些", "可以", "是否",
    "需要", "请问", "一下", "对于", "以及", "还是",
    "the", "a", "an", "of", "to", "and", "or", "is", "are", "for", "in", "on",
}

_HTML_RE = re.compile(r"<[^>]+>")
_CLEAN_RE = re.compile(r"[^\u4e00-\u9fffA-Za-z0-9.%]+")
_WORD_RE = re.compile(r"[a-z][a-z0-9._-]*|\d+(?:[.,]\d+)?%?")
_HAN_RUN_RE = re.compile(r"[\u4e00-\u9fff]+")
_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


def normalize_text(text) -> str:
    s = str(text or "").replace("\r\n", "\n").replace("\r", "\n")
    s = s.replace("\u00a0", " ")
    return _CTRL_RE.sub(" ", s)


def tokenize(text) -> list[str]:
    clean = normalize_text(text).lower()
    clean = _HTML_RE.sub(" ", clean)
    clean = _CLEAN_RE.sub(" ", clean)
    tokens = []
    tokens.extend(_WORD_RE.findall(clean))
    for run in _HAN_RUN_RE.findall(clean):
        if len(run) == 1:
            if run not in STOP:
                tokens.append(run)
            continue
        for i in range(len(run) - 1):
            bg = run[i:i + 2]
            if bg not in STOP:
                tokens.append(bg)
        for ch in run:
            if ch not in STOP:
                tokens.append(ch)
    return tokens


def _fnv1a(s: str) -> int:
    h = 2166136261
    for ch in s:
        h ^= ord(ch)
        h = (h * 16777619) & 0xFFFFFFFF
    return h


def embed_hash(text, dim: int = EMBED_DIM) -> list[float]:
    vec = [0.0] * dim
    tf = {}
    for t in tokenize(text):
        tf[t] = tf.get(t, 0) + 1
    for tok, count in tf.items():
        h = _fnv1a(tok)
        idx = h % dim
        sign = 1.0 if (h >> 31) == 0 else -1.0
        weight = 1.35 if len(tok) >= 2 else 0.45
        vec[idx] += sign * (1.0 + math.log(count)) * weight
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [v / norm for v in vec]


def vector_to_blob(vec) -> bytes:
    return struct.pack(f"<{len(vec)}f", *vec)


def blob_to_vector(blob) -> list[float]:
    if not blob:
        return []
    n = len(blob) // 4
    return list(struct.unpack(f"<{n}f", blob[: n * 4]))


def cosine(a, b) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    return float(sum(x * y for x, y in zip(a, b)))


def count_tokens(text) -> int:
    s = normalize_text(text)
    han = len(re.findall(r"[\u4e00-\u9fff]", s))
    latin = len(re.findall(r"[a-zA-Z0-9]+", s))
    return int(math.ceil(han * 0.9 + latin * 0.4))


def keywords_of(text, limit: int = 8) -> list[str]:
    tf = {}
    for t in tokenize(text):
        if len(t) < 2:
            continue
        if re.fullmatch(r"[\d\s.,%]+", t):
            continue
        tf[t] = tf.get(t, 0) + 1
    items = sorted(tf.items(), key=lambda kv: (-kv[1], -len(kv[0])))
    return [k for k, _ in items[:limit]]


def split_sentences(text) -> list[str]:
    plain = normalize_text(_HTML_RE.sub(" ", str(text or "")))
    parts = re.split(r"(?<=[。！？!?；;])|\n+", plain)
    return [p.strip() for p in parts if len(p.strip()) >= 4]


def excerpt(text, n: int = 180) -> str:
    s = re.sub(r"\s+", " ", _HTML_RE.sub(" ", normalize_text(str(text or "")))).strip()
    return s[: n - 1] + "…" if len(s) > n else s


def escape_html(s) -> str:
    return html.escape(str(s or ""), quote=True)


def decode_entities(s) -> str:
    return html.unescape(str(s or ""))


def extract_table(text):
    """Return (header, rows) for a markdown pipe table or an HTML table, else None."""
    src = str(text or "")
    if re.search(r"<table[\s>]", src, re.I):
        rows = []
        for tr in re.findall(r"<tr[^>]*>([\s\S]*?)</tr>", src, re.I):
            cells = []
            for cell in re.findall(r"<t[dh][^>]*>([\s\S]*?)</t[dh]>", tr, re.I):
                val = re.sub(r"\s+", " ", _HTML_RE.sub(" ", cell)).strip()
                cells.append(decode_entities(val))
            if any(cells):
                rows.append(cells)
        if rows:
            return rows[0], rows[1:]
    lines = src.split("\n")
    start = -1
    for i, line in enumerate(lines):
        if re.fullmatch(r"\s*\|.+\|\s*", line):
            start = i
            break
    if start >= 0:
        raw = []
        i = start
        while i < len(lines) and re.fullmatch(r"\s*\|.+\|\s*", lines[i]):
            raw.append(lines[i].strip())
            i += 1
        parse = lambda line: [c.strip() for c in line[1:-1].split("|")]
        parsed = [parse(r) for r in raw]
        if len(raw) >= 2 and re.fullmatch(r"\|[\s:|-]+\|", raw[1]):
            return parsed[0], parsed[2:]
        if len(parsed) >= 2 and len(parsed[0]) >= 2 and all(len(r) >= 2 for r in parsed[1:]):
            return parsed[0], parsed[1:]
    return None


# ------------------------- FTS5 / jieba helpers -------------------------

# 疑问/量词/泛副词：不承载业务语义，不应作为「证据门控」的关键主题词。
QUERY_STOP_TERMS = {
    "几天", "多少天", "多少年", "几小时", "几个小时", "几点", "几个", "几次", "几步", "几号", "几位",
    "多久", "多长", "多长时间", "多少", "多少元", "多少钱", "一年", "两年", "三年", "一月", "一个月",
    "以上", "以下", "以内", "以外", "之前", "之后", "以前", "以后", "左右", "之内", "之中",
    "一下", "直接", "所有", "全部", "具体", "情况", "方面", "相关", "大概", "大约", "总共", "一共",
    "合计", "是否", "能否", "可以", "需要", "应该", "必须", "请问", "告诉", "知道", "了解",
    "什么", "哪些", "哪个", "哪里", "怎么", "怎样", "如何", "为什么", "多少", "几", "呢", "吗",
}

# 内置企业制度词典：只收录 jieba 默认词典会拆成单字/碎片的词（如「年假」→「年」「假」），
# 避免核心主题词在 word_terms 阶段被单字过滤规则直接丢弃（P0-2）。
DOMAIN_WORDS = (
    "年假", "陪产假", "工伤假", "哺乳假", "护理假", "育儿假", "带薪年假", "年假天数",
    "探亲假", "婚假", "产假", "病假", "事假", "丧假",
    "值班表", "外包", "报销单", "通行卡", "响应时长",
    "入职", "离职", "转正",
)

_jieba_ready = False
_jieba_lock = threading.Lock()
_registered_words: set[str] = set()


def _ensure_jieba_dict():
    """首次使用时加载内置企业词典（线程安全，进程内只执行一次）。"""
    global _jieba_ready
    if _jieba_ready:
        return
    with _jieba_lock:
        if _jieba_ready:
            return
        try:
            import jieba
            for w in DOMAIN_WORDS:
                jieba.add_word(w, freq=200000)
                _registered_words.add(w)
        except Exception:
            pass
        _jieba_ready = True


def register_domain_words(words) -> int:
    """把知识库章节标题 / 文档标签中的领域词补充进 jieba 词典，减少主题词被拆碎。

    返回本次新增的词数。只接受 2~8 个汉字/字母数字的词，最多累计 400 个，避免词典无限膨胀。
    """
    added = 0
    try:
        import jieba
    except Exception:
        return 0
    _ensure_jieba_dict()
    with _jieba_lock:
        if len(_registered_words) >= 400:
            return 0
        for raw in words or []:
            w = _clean_term(raw)
            if not (2 <= len(w) <= 8) or w in _registered_words:
                continue
            if not re.fullmatch(r"[a-z0-9\u4e00-\u9fff]+", w):
                continue
            if re.fullmatch(r"\d+", w):
                continue
            try:
                toks = list(jieba.cut_for_search(w))
            except Exception:
                continue
            if w in toks:
                continue  # jieba 已能完整切出该词，无需补充
            if not any(len(t) == 1 and re.fullmatch(r"[\u4e00-\u9fff]", t) for t in toks):
                continue  # 已有多字合理切分（如 住宿/标准），补充反而制造重叠词
            try:
                jieba.add_word(w, freq=50000)
            except Exception:
                continue
            _registered_words.add(w)
            added += 1
            if len(_registered_words) >= 400:
                break
    return added


_HEADING_SPLIT_RE = re.compile(r"[\s、，,。.:：;；/\\|（）()【】\[\]「」《》\-—–]+")
_HEADING_NUM_RE = re.compile(r"^[一二三四五六七八九十百0-9]+")


def heading_phrases(titles) -> list[str]:
    """从章节标题提取候选领域词：按标点拆段并去掉「一、」「1.」之类编号。"""
    phrases = []
    for title in titles or []:
        for seg in _HEADING_SPLIT_RE.split(str(title or "")):
            seg = _HEADING_NUM_RE.sub("", seg).strip()
            if 2 <= len(seg) <= 8 and not re.fullmatch(r"[\d.]+", seg):
                phrases.append(seg)
    return phrases


def _jieba_tokens(text: str) -> list[str]:
    try:
        import jieba
        _ensure_jieba_dict()
        raw = list(jieba.cut_for_search(normalize_text(text)))
    except Exception:
        raw = []
    out = []
    for t in raw:
        t = (t or "").strip().lower()
        if not t:
            continue
        if re.fullmatch(r"[a-z0-9_]+", t) or re.fullmatch(r"[\u4e00-\u9fff]+", t):
            out.append(t)
    return out


def tokenize_fts(text: str) -> str:
    """Tokens stored in chunks_fts.tokens_text. Uses jieba when available."""
    toks = _jieba_tokens(text) + tokenize(text)
    unique = []
    seen = set()
    for t in toks:
        t = re.sub(r"[^A-Za-z0-9_\u4e00-\u9fff]", "", t).lower()
        if not t or t in seen:
            continue
        seen.add(t)
        unique.append(t)
    return " ".join(unique)


def _clean_term(t: str) -> str:
    return re.sub(r"[^A-Za-z0-9_\u4e00-\u9fff]", "", str(t or "")).lower()


def _is_noise_query_term(t: str) -> bool:
    """Query-time noise: stopwords, single Han chars, 1-2 digit bare numbers, question words."""
    if not t or t in STOP or t in QUERY_STOP_TERMS:
        return True
    if re.fullmatch(r"[\u4e00-\u9fff]", t):
        return True
    if re.fullmatch(r"\d{1,2}", t):
        return True
    return False


def query_fts_terms(query: str) -> list[str]:
    """FTS5 query terms: jieba words + bigrams, with stop/single-char/short-number noise removed."""
    toks = _jieba_tokens(query) + tokenize(query)
    out = []
    seen = set()
    for raw in toks:
        t = _clean_term(raw)
        if not t or t in seen or _is_noise_query_term(t):
            continue
        seen.add(t)
        out.append(t)
    return out


def word_terms(text: str) -> list[str]:
    """Semantic-ish word terms (jieba words + latin/number words, no bigrams) for coverage scoring."""
    toks = _jieba_tokens(text) + _WORD_RE.findall(normalize_text(text).lower())
    out = []
    seen = set()
    for raw in toks:
        t = _clean_term(raw)
        if not t or t in seen or _is_noise_query_term(t):
            continue
        seen.add(t)
        out.append(t)
    return out


def highlight_raw(text: str, terms=None) -> str:
    """Backend helper mirroring frontend highlightRaw; useful for diagnostics."""
    raw = str(text or "")
    if not terms:
        return escape_html(raw)
    ordered = sorted({t for t in terms if t}, key=len, reverse=True)
    if not ordered:
        return escape_html(raw)
    pattern = re.compile("|".join(re.escape(t) for t in ordered), re.I)
    out = []
    pos = 0
    for m in pattern.finditer(raw):
        out.append(escape_html(raw[pos:m.start()]))
        out.append('<span class="hit">' + escape_html(m.group(0)) + "</span>")
        pos = m.end()
    out.append(escape_html(raw[pos:]))
    return "".join(out)
