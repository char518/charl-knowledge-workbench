import logging
import math
import time

from . import db, db_dialect
from .embeddings import get_embedding_provider
from .text import blob_to_vector, cosine, query_fts_terms, tokenize

logger = logging.getLogger(__name__)


_CHUNK_SELECT = """SELECT c.id, c.doc_id, c.idx, c.content, c.tokens, c.page, c.chunk_type, c.protected,
                  c.vector, c.keywords, c.section_id, c.parent_id, c.qa_question, s.title AS section_title, s.path AS section_path,
                  d.name AS doc_name, d.ext, d.parse_mode, COALESCE(d.kb_id,'kb_default') AS kb_id,
                  kb.name AS kb_name, kb.classification, kb.allow_external_llm,
                  d.source_url, d.source_type, d.external_id, d.source_id
           FROM chunks c JOIN documents d ON d.id = c.doc_id
           LEFT JOIN knowledge_bases kb ON kb.id = d.kb_id
           LEFT JOIN sections s ON s.id = c.section_id"""


def _scope_where(doc_ids=None, kb_ids=None, tags=None):
    where = ["c.enabled = 1", "d.status = 'ready'"]
    params = []
    for t in (tags or []):
        where.append("d.tags LIKE ?")
        params.append('%"' + str(t).replace('"', '') + '"%')
    if doc_ids:
        where.append("c.doc_id IN (" + ",".join("?" for _ in doc_ids) + ")")
        params.extend(doc_ids)
    if kb_ids:
        where.append("d.kb_id IN (" + ",".join("?" for _ in kb_ids) + ")")
        params.extend(kb_ids)
    return where, params


def load_chunk_index(doc_ids=None, kb_ids=None, tags=None):
    """轻量索引：只取 id，用于 RRF 排名（R-07 避免全量回表）。"""
    where, params = _scope_where(doc_ids, kb_ids, tags)
    return db.query(
        "SELECT c.id FROM chunks c JOIN documents d ON d.id = c.doc_id WHERE " + " AND ".join(where)
        + " AND c.chunk_type != 'parent'",
        params,
    )


def load_chunks_by_ids(ids):
    if not ids:
        return []
    marks = ",".join("?" for _ in ids)
    return db.query(_CHUNK_SELECT + f" WHERE c.id IN ({marks})", list(ids))


def load_chunks(doc_ids=None, kb_ids=None):
    where, params = _scope_where(doc_ids, kb_ids)
    return db.query(_CHUNK_SELECT + " WHERE " + " AND ".join(where), params)


def bm25_scores_python(chunks, query_tokens):
    n = len(chunks)
    df = {}
    docs = []
    for c in chunks:
        toks = tokenize(c["content"])
        tf = {}
        for t in toks:
            tf[t] = tf.get(t, 0) + 1
        for t in set(toks):
            df[t] = df.get(t, 0) + 1
        docs.append((c, tf, len(toks)))
    avg = sum(d[2] for d in docs) / max(1, n)
    k1, b = 1.35, 0.72
    unique_q = list(dict.fromkeys(query_tokens))
    out = []
    for c, tf, dl in docs:
        score = 0.0
        for t in unique_q:
            f = tf.get(t, 0)
            if not f:
                continue
            dfi = df.get(t, 0)
            idf = math.log(1 + (n - dfi + 0.5) / (dfi + 0.5))
            score += idf * (f * (k1 + 1)) / (f + k1 * (1 - b + b * dl / max(1, avg)))
        if score > 0:
            out.append((c, score))
    out.sort(key=lambda x: -x[1])
    return out


def bm25_scores_fts(query: str, limit=500, doc_ids=None, kb_ids=None, tags=None):
    """Return ordered [(chunk_id, score)] using PG tsvector or SQLite FTS5; None on failure/unavailable."""
    terms = [t for t in query_fts_terms(query) if t]
    if db_dialect.is_pg():
        if not terms:
            return []
        try:
            from . import db_pg
            return db_pg.search_tsv(terms, limit=limit, kb_ids=kb_ids, doc_ids=doc_ids, tags=tags)
        except Exception as exc:
            logger.warning("PG tsvector BM25 query failed, falling back to Python BM25: %s", exc)
            return None
    if not db.fts_available():
        return None
    if not terms:
        return []
    match = " OR ".join('"' + t.replace('"', '""') + '"' for t in terms[:24])
    where = ["chunks_fts MATCH ?", "c.enabled = 1", "d.status = 'ready'"]
    params = [match]
    if doc_ids:
        where.append("c.doc_id IN (" + ",".join("?" for _ in doc_ids) + ")")
        params.extend(doc_ids)
    if kb_ids:
        where.append("d.kb_id IN (" + ",".join("?" for _ in kb_ids) + ")")
        params.extend(kb_ids)
    for t in (tags or []):
        where.append("d.tags LIKE ?")
        params.append('%"' + str(t).replace('"', '') + '"%')
    try:
        rows = db.query(
            """SELECT chunks_fts.chunk_id AS chunk_id, bm25(chunks_fts) AS rank
               FROM chunks_fts
               JOIN chunks c ON c.id = chunks_fts.chunk_id
               JOIN documents d ON d.id = c.doc_id
               WHERE """ + " AND ".join(where) + " ORDER BY rank ASC LIMIT ?",
            params + [limit],
        )
    except Exception as exc:
        logger.warning("FTS5 BM25 query failed, falling back to Python BM25: %s", exc)
        return None
    out = []
    for r in rows:
        rank = float(r.get("rank") or 0.0)
        score = -rank if rank < 0 else (1.0 / (1.0 + rank))
        out.append((r["chunk_id"], max(0.0001, score)))
    return out


class RerankError(Exception):
    pass


def maybe_rerank(query: str, items: list[dict], top_n: int):
    """Optional reranker. Returns ordered [(item, score)] or None when disabled/failed."""
    from . import config
    if config.RERANKER_PROVIDER in ("", "none", "off"):
        return None
    try:
        import httpx
        candidates = items[: config.RERANK_TOP_N]
        if config.RERANKER_PROVIDER in ("jina",):
            url = config.RERANKER_BASE_URL.rstrip("/") + "/rerank"
            headers = {"Authorization": f"Bearer {config.RERANKER_API_KEY}"}
            payload = {"model": config.RERANKER_MODEL, "query": query, "documents": [c["content"] for c in candidates], "top_n": top_n}
        elif config.RERANKER_PROVIDER == "openai_compatible":
            url = config.RERANKER_BASE_URL.rstrip("/") + "/rerank"
            headers = {"Authorization": f"Bearer {config.RERANKER_API_KEY}"} if config.RERANKER_API_KEY else {}
            payload = {"model": config.RERANKER_MODEL, "query": query, "documents": [c["content"] for c in candidates], "top_n": top_n}
        else:
            return None
        with httpx.Client(timeout=config.RERANK_TIMEOUT) as client:
            resp = client.post(url, headers=headers, json=payload)
            resp.raise_for_status()
            data = resp.json()
        results = data.get("results") or data.get("data") or []
        out = []
        for r in results:
            idx = int(r.get("index", -1))
            score = float(r.get("relevance_score", r.get("score", 0.0)))
            if 0 <= idx < len(candidates):
                out.append((candidates[idx], score))
        out.sort(key=lambda x: -x[1])
        return out if out else None
    except Exception as exc:
        logger.warning("reranker %s failed: %s", config.RERANKER_PROVIDER, exc)
        return None


def normalize_retrieval_config(raw) -> dict:
    """校验/归一 per-KB 检索配置（G-04）。非法字段直接抛 ValueError。"""
    cfg = {}
    if not raw:
        return cfg
    if not isinstance(raw, dict):
        raise ValueError("retrievalConfig 必须是对象")
    if "mode" in raw and raw["mode"] not in (None, "", "hybrid", "vector", "bm25"):
        raise ValueError("mode 仅支持 hybrid / vector / bm25")
    if raw.get("mode"):
        cfg["mode"] = raw["mode"]
    if raw.get("topK") is not None:
        try:
            tk = int(raw["topK"])
        except Exception:
            raise ValueError("topK 必须是整数")
        if not 1 <= tk <= 12:
            raise ValueError("topK 范围 1~12")
        cfg["topK"] = tk
    if raw.get("minScore") is not None:
        try:
            ms = float(raw["minScore"])
        except Exception:
            raise ValueError("minScore 必须是数字")
        if not 0 <= ms <= 1:
            raise ValueError("minScore 范围 0~1")
        cfg["minScore"] = round(ms, 3)
    if raw.get("rrfK") is not None:
        try:
            rk = int(raw["rrfK"])
        except Exception:
            raise ValueError("rrfK 必须是整数")
        if not 10 <= rk <= 200:
            raise ValueError("rrfK 范围 10~200")
        cfg["rrfK"] = rk
    if raw.get("rerank") is not None:
        if not isinstance(raw["rerank"], bool):
            raise ValueError("rerank 必须是布尔值（null=跟随全局）")
        cfg["rerank"] = raw["rerank"]
    if raw.get("qaDirectReply") is not None:
        if not isinstance(raw["qaDirectReply"], bool):
            raise ValueError("qaDirectReply 必须是布尔值")
        cfg["qaDirectReply"] = raw["qaDirectReply"]
    return cfg


def resolve_kb_retrieval_config(kb_ids=None, doc_ids=None) -> dict:
    """单库作用域 → 该库配置；多库/未指定 → 全局默认（避免跨库参数歧义，文档已说明）。"""
    ids = [k for k in (kb_ids or []) if k]
    if not ids and doc_ids:
        marks = ",".join("?" for _ in doc_ids)
        rows = db.query(f"SELECT DISTINCT COALESCE(kb_id,'kb_default') AS kb_id FROM documents WHERE id IN ({marks})", list(doc_ids))
        ids = [r["kb_id"] for r in rows]
    ids = list(dict.fromkeys(ids))
    if len(ids) != 1:
        return {}
    row = db.query_one("SELECT retrieval_config FROM knowledge_bases WHERE id = ?", (ids[0],))
    if not row:
        return {}
    try:
        return normalize_retrieval_config(db.json_load(row.get("retrieval_config"), {}) or {})
    except ValueError:
        return {}


def search(query: str, top_k=None, mode=None, doc_ids=None, kb_ids=None, vector_store=None, tags=None):
    """混合检索。top_k/mode 传 None 时按 per-KB 检索配置 → 全局默认解析（G-04）；tags 为文档标签过滤（G-06）。"""
    from .ingest import get_vector_store

    t0 = time.perf_counter()
    kb_cfg = resolve_kb_retrieval_config(kb_ids, doc_ids)
    top_k = int(top_k or kb_cfg.get("topK") or 8)
    mode = mode or kb_cfg.get("mode") or "hybrid"
    tags = [str(t) for t in (tags or []) if str(t).strip()]
    index_rows = load_chunk_index(doc_ids, kb_ids, tags)
    if not index_rows:
        return {
            "query": query, "mode": mode, "terms": [], "hits": [], "took": 0.0,
            "breakdown": {"vectorMs": 0.0, "bm25Ms": 0.0},
            "counts": {"chunks": 0, "vector": 0, "bm25": 0},
        }
    id_set = {r["id"] for r in index_rows}
    store = vector_store or get_vector_store()

    vec_map, vec_rank, vec_order = {}, {}, []
    t_vec_ms = 0.0
    vector_degraded = False
    if mode in ("hybrid", "vector"):
        tv0 = time.perf_counter()
        query_vec = None
        try:
            query_vec = get_embedding_provider().embed(query)
        except Exception as exc:
            vector_degraded = True
            logger.warning("query embedding failed, vector recall skipped: %s", exc)
        if query_vec is not None and store is not None:
            limit = None if getattr(store, "backend", "sqlite") == "sqlite" else max(50, top_k * 5)
            try:
                vec_results = store.search(query_vec, top_k=limit, doc_ids=doc_ids, kb_ids=kb_ids)
            except Exception as exc:
                vector_degraded = True
                logger.warning("vector search failed: %s", exc)
                vec_results = []
            for rank, (cid, score) in enumerate(vec_results, start=1):
                if cid not in id_set:
                    continue
                vec_map[cid] = float(score)
                vec_rank[cid] = rank
                vec_order.append(cid)
        t_vec_ms = (time.perf_counter() - tv0) * 1000

    bm_scores, bm_rank = {}, {}
    bm_error = False
    t_bm_ms = 0.0
    if mode in ("hybrid", "bm25"):
        tb0 = time.perf_counter()
        fts = bm25_scores_fts(query, doc_ids=doc_ids, kb_ids=kb_ids, tags=tags)
        if fts is not None:
            for rank, (cid, score) in enumerate(fts, start=1):
                if cid in id_set:
                    bm_scores[cid] = score
                    bm_rank[cid] = rank
        else:
            full = load_chunks_by_ids(sorted(id_set))
            q_tokens = tokenize(query)
            scored = bm25_scores_python(full, q_tokens)
            for rank, (c, score) in enumerate(scored, start=1):
                bm_scores[c["id"]] = float(score)
                bm_rank[c["id"]] = rank
        t_bm_ms = (time.perf_counter() - tb0) * 1000

    k = float(kb_cfg.get("rrfK") or 60)
    candidate_ids = list(dict.fromkeys(vec_order + list(bm_scores.keys())))
    ranked = []
    for cid in candidate_ids:
        vr = vec_rank.get(cid)
        br = bm_rank.get(cid)
        rrf = (1.0 / (k + vr) if vr else 0.0) + (1.0 / (k + br) if br else 0.0)
        ranked.append({
            "id": cid, "final": rrf, "rrf": rrf,
            "vectorScore": vec_map.get(cid, 0.0), "bm25Score": bm_scores.get(cid, 0.0),
            "vectorRank": vr, "bm25Rank": br,
        })
    if mode == "vector":
        for r in ranked:
            r["final"] = r["vectorScore"]
    elif mode == "bm25":
        for r in ranked:
            r["final"] = r["bm25Score"]
    ranked.sort(key=lambda x: -x["final"])

    # 仅对候选块回表取内容（R-07）
    need = config_rerank_top_n() if config_reranker_enabled() else top_k
    need_ids = [r["id"] for r in ranked[:max(top_k, need)]]
    chunk_map = {c["id"]: c for c in load_chunks_by_ids(need_ids)}
    for r in ranked:
        r["chunk"] = chunk_map.get(r["id"])
    ranked = [r for r in ranked if r["chunk"] is not None]

    # optional reranker on top candidates（KB 配置可显式关闭；开启仍需全局已配置）
    rerank_on = config_reranker_enabled() and kb_cfg.get("rerank") is not False
    if rerank_on and ranked:
        rr = maybe_rerank(query, [r["chunk"] for r in ranked[: config_rerank_top_n()]], top_k)
        if rr:
            by_id = {r["id"]: r for r in ranked}
            ranked = [{
                "id": chunk["id"], "chunk": chunk, "final": score,
                "rrf": (by_id.get(chunk["id"]) or {}).get("rrf", 0.0),
                "vectorScore": vec_map.get(chunk["id"], 0.0), "bm25Score": bm_scores.get(chunk["id"], 0.0),
                "vectorRank": vec_rank.get(chunk["id"]), "bm25Rank": bm_rank.get(chunk["id"]),
                "rerankScore": score,
            } for chunk, score in rr]

    final_items = ranked[:top_k]
    max_final = max([0.0001] + [r["final"] for r in final_items]) if final_items else 0.0001
    max_vec = max([0.0001] + [v for v in vec_map.values()]) if vec_map else 0.0001
    max_bm = max([0.0001] + [v for v in bm_scores.values()]) if bm_scores else 0.0001

    hits = []
    for i, r in enumerate(final_items):
        c = r["chunk"]
        scores = {
            "final": round(r["final"], 6),
            "finalNorm": round(r["final"] / max_final, 4),
            "vector": round(r["vectorScore"], 4),
            "vectorNorm": round(r["vectorScore"] / max_vec, 4),
            "bm25": round(r["bm25Score"], 4),
            "bm25Norm": round(r["bm25Score"] / max_bm, 4),
            "rrf": round(r["rrf"], 6),
        }
        if "rerankScore" in r:
            scores["rerank"] = round(r["rerankScore"], 4)
        hits.append({
            "rank": i + 1,
            "chunkId": c["id"],
            "docId": c["doc_id"],
            "docName": c["doc_name"],
            "ext": c.get("ext"),
            "kbId": c.get("kb_id"),
            "kbName": c.get("kb_name"),
            "classification": c.get("classification") or "L2",
            "allowExternalLlm": bool(c.get("allow_external_llm", 1)),
            "sourceUrl": c.get("source_url") or "",
            "sourceType": c.get("source_type") or "upload",
            "externalId": c.get("external_id") or "",
            "sourceId": c.get("source_id"),
            "idx": c["idx"],
            "page": c["page"],
            "section": c.get("section_title"),
            "sectionPath": c.get("section_path"),
            "type": c.get("chunk_type") or "text",
            "parentId": c.get("parent_id"),
            "qaQuestion": c.get("qa_question"),
            "protected": bool(c.get("protected")),
            "tokens": c.get("tokens") or 0,
            "content": c["content"],
            "keywords": db.json_load(c.get("keywords"), []) or [],
            "scores": scores,
            "ranks": {"vector": r["vectorRank"], "bm25": r["bm25Rank"]},
        })

    min_score = float(kb_cfg.get("minScore") or 0.0)
    if min_score > 0:
        hits = [h for h in hits if h["scores"]["finalNorm"] >= min_score]

    # 父子分段：子块命中 → 返回父块上下文（G-05，对标 Dify parent-child recall）
    parent_ids = list({h["parentId"] for h in hits if h.get("parentId")})
    if parent_ids:
        marks = ",".join("?" for _ in parent_ids)
        parents = {r["id"]: r for r in db.query(
            f"SELECT id, content, tokens FROM chunks WHERE id IN ({marks})", parent_ids)}
        for h in hits:
            p = parents.get(h.get("parentId"))
            if not p:
                continue
            h["childContent"] = h["content"]
            pc = p["content"] or ""
            h["content"] = pc if len(pc) <= 2400 else pc[:2400] + "\n…（父块已截断，完整内容见 Chunk 管理）"
            h["tokens"] = p.get("tokens") or h["tokens"]

    terms = []
    for t in query_fts_terms(query) + tokenize(query):
        if len(t) > 1 and t not in terms:
            terms.append(t)
    return {
        "query": query,
        "mode": mode,
        "kbConfig": kb_cfg,
        "topK": top_k,
        "tags": tags,
        "terms": terms[:16],
        "hits": hits,
        "took": round((time.perf_counter() - t0) * 1000, 1),
        "breakdown": {"vectorMs": round(t_vec_ms, 1), "bm25Ms": round(t_bm_ms, 1)},
        "counts": {
            "chunks": len(index_rows),
            "vector": sum(1 for v in vec_map.values() if v > 0.02),
            "bm25": len(bm_scores),
        },
        "vectorDegraded": vector_degraded,
        "bm25Engine": "pg_tsvector" if db_dialect.is_pg() else ("fts5" if db.fts_available() else "python"),
    }


def config_reranker_enabled() -> bool:
    from . import config
    return config.RERANKER_PROVIDER not in ("", "none", "off")


def config_rerank_top_n() -> int:
    from . import config
    return config.RERANK_TOP_N
