import json
import logging
import threading
import time
import urllib.parse

import httpx

from . import config, db, ingest
from .connectors.crypto import decrypt_credentials, encrypt_credentials
from .embeddings import get_embedding_provider
from .text import vector_to_blob
from .vector_store import create_vector_store

logger = logging.getLogger("ragagent.model_config")
META_KEY = "model_config_enc"
UPDATED_AT_KEY = "model_config_updated_at"


def _bool(v):
    if isinstance(v, bool):
        return v
    return str(v).lower() in ("1", "true", "yes", "on")


def _num(v, default):
    try:
        if v is None or v == "":
            return default
        return float(v)
    except (TypeError, ValueError):
        return default


def _default_settings():
    return {
        "llm": {
            "enabled_mode": getattr(config, "LLM_ENABLED_MODE", "auto"),
            "base_url": config.LLM_BASE_URL,
            "model": config.LLM_MODEL,
            "api_key": config.LLM_API_KEY,
            "temperature": config.LLM_TEMPERATURE,
            "timeout": config.LLM_TIMEOUT,
            "context_chars": config.LLM_CONTEXT_CHARS,
            "allow_sensitive_external": config.LLM_ALLOW_SENSITIVE_EXTERNAL,
        },
        "embedding": {
            "provider": config.EMBEDDING_PROVIDER,
            "base_url": config.EMBEDDING_BASE_URL,
            "model": config.EMBEDDING_MODEL,
            "api_key": config.EMBEDDING_API_KEY,
        },
        "reranker": {
            "provider": config.RERANKER_PROVIDER,
            "base_url": config.RERANKER_BASE_URL,
            "model": config.RERANKER_MODEL,
            "api_key": config.RERANKER_API_KEY,
            "top_n": config.RERANK_TOP_N,
        },
    }


def get_effective_settings():
    return _default_settings()


def _mask(secret: str):
    if not secret:
        return ""
    tail = secret[-4:] if len(secret) > 4 else "****"
    return f"****{tail}"


def public_settings():
    s = get_effective_settings()
    llm = s["llm"]
    emb = s["embedding"]
    rer = s["reranker"]
    provider = get_embedding_provider()
    active_dim = provider.known_dim()
    return {
        "llm": {
            "enabled_mode": llm["enabled_mode"],
            "base_url": llm["base_url"],
            "model": llm["model"],
            "api_key_configured": bool(llm["api_key"]),
            "api_key_masked": _mask(llm["api_key"]),
            "temperature": llm["temperature"],
            "timeout": llm["timeout"],
            "context_chars": llm["context_chars"],
            "allow_sensitive_external": bool(llm["allow_sensitive_external"]),
            "active": bool(config.LLM_ENABLED),
        },
        "embedding": {
            "provider": emb["provider"],
            "base_url": emb["base_url"],
            "model": emb["model"],
            "api_key_configured": bool(emb["api_key"]),
            "api_key_masked": _mask(emb["api_key"]),
            "active_provider": provider.provider,
            "active_model": provider.model,
            "active_dim": active_dim,
            "degraded": provider.degraded,
        },
        "reranker": {
            "provider": rer["provider"],
            "base_url": rer["base_url"],
            "model": rer["model"],
            "api_key_configured": bool(rer["api_key"]),
            "api_key_masked": _mask(rer["api_key"]),
            "top_n": rer["top_n"],
        },
    }


def apply_settings(settings: dict):
    llm = settings.get("llm") or {}
    emb = settings.get("embedding") or {}
    rer = settings.get("reranker") or {}

    mode = str(llm.get("enabled_mode") or "auto").lower()
    if mode not in ("auto", "on", "off"):
        mode = "auto"
    config.LLM_ENABLED_MODE = mode
    config.LLM_API_KEY = str(llm.get("api_key") or "")
    config.LLM_BASE_URL = str(llm.get("base_url") or "https://api.openai.com/v1").rstrip("/")
    config.LLM_MODEL = str(llm.get("model") or "gpt-4o-mini")
    config.LLM_TEMPERATURE = max(0.0, min(2.0, _num(llm.get("temperature"), 0.2)))
    config.LLM_TIMEOUT = max(5.0, _num(llm.get("timeout"), 90.0))
    config.LLM_CONTEXT_CHARS = max(2000, int(_num(llm.get("context_chars"), 24000)))
    config.LLM_ALLOW_SENSITIVE_EXTERNAL = _bool(llm.get("allow_sensitive_external", False))
    config.LLM_ENABLED = mode == "on" or (mode == "auto" and bool(config.LLM_API_KEY))

    old_embedding = (
        config.EMBEDDING_PROVIDER, config.EMBEDDING_BASE_URL,
        config.EMBEDDING_MODEL, config.EMBEDDING_API_KEY,
    )
    config.EMBEDDING_PROVIDER = str(emb.get("provider") or "auto").lower()
    config.EMBEDDING_API_KEY = str(emb.get("api_key") or "")
    config.EMBEDDING_BASE_URL = str(emb.get("base_url") or config.LLM_BASE_URL).rstrip("/")
    config.EMBEDDING_MODEL = str(emb.get("model") or "text-embedding-3-small")
    new_embedding = (
        config.EMBEDDING_PROVIDER, config.EMBEDDING_BASE_URL,
        config.EMBEDDING_MODEL, config.EMBEDDING_API_KEY,
    )
    if new_embedding != old_embedding:
        get_embedding_provider().reload()

    rer_provider = str(rer.get("provider") or "none").lower()
    config.RERANKER_PROVIDER = rer_provider if rer_provider in ("none", "openai_compatible", "jina") else "none"
    config.RERANKER_BASE_URL = str(rer.get("base_url") or config.LLM_BASE_URL).rstrip("/")
    config.RERANKER_API_KEY = str(rer.get("api_key") or "")
    config.RERANKER_MODEL = str(rer.get("model") or "BAAI/bge-reranker-v2-m3")
    config.RERANK_TOP_N = max(1, int(_num(rer.get("top_n"), 30)))


def load_saved_config():
    token = db.get_meta(META_KEY)
    if not token:
        return False
    try:
        data = decrypt_credentials(token)
        if not isinstance(data, dict):
            return False
        merged = _merge_settings(_default_settings(), data, keep_missing_secrets=True)
        apply_settings(merged)
        logger.info("Loaded persisted model configuration")
        return True
    except Exception as exc:
        logger.warning("Failed to load persisted model config: %s", exc)
        return False


def saved_at() -> str:
    return db.get_meta(UPDATED_AT_KEY) or ""


def save_settings(settings: dict, actor: str = ""):
    old = get_effective_settings()
    db.set_meta(META_KEY, encrypt_credentials(settings))
    db.set_meta(UPDATED_AT_KEY, db.now_iso())
    apply_settings(settings)
    _append_audit(old, settings, actor)


def _append_audit(old: dict, new: dict, actor: str):
    def redact(d):
        out = json.loads(json.dumps(d))
        for sec in out.values():
            if isinstance(sec, dict) and sec.get("api_key"):
                sec["api_key"] = "****"
        return out
    try:
        logs = db.json_load(db.get_meta("model_config_audit"), []) or []
        logs.append({"at": db.now_iso(), "actor": actor, "before": redact(old), "after": redact(new)})
        db.set_meta("model_config_audit", db.json_dump(logs[-50:]))
    except Exception:
        logger.warning("model config audit write failed")


def config_audit(limit: int = 20):
    logs = db.json_load(db.get_meta("model_config_audit"), []) or []
    return logs[-limit:][::-1]


def _merge_settings(current: dict, payload: dict, keep_missing_secrets: bool = False):
    merged = json.loads(json.dumps(current))
    for section in ("llm", "embedding", "reranker"):
        src = payload.get(section) or {}
        dst = merged.setdefault(section, {})
        secret_key = "api_key"
        for k, v in src.items():
            if k in ("clear_api_key", "api_key_configured", "api_key_masked", "active", "active_provider", "active_model", "active_dim", "degraded"):
                continue
            if k == secret_key:
                if str(v or "").strip():
                    dst[k] = str(v).strip()
                elif src.get("clear_api_key"):
                    dst[k] = ""
                elif not keep_missing_secrets:
                    # blank means keep existing unless explicitly cleared
                    pass
                continue
            dst[k] = v
        if src.get("clear_api_key"):
            dst["api_key"] = ""
    # normalize
    llm = merged["llm"]
    llm["base_url"] = str(llm.get("base_url") or "").rstrip("/")
    emb = merged["embedding"]
    if not emb.get("base_url"):
        emb["base_url"] = llm.get("base_url") or ""
    rer = merged["reranker"]
    if not rer.get("base_url"):
        rer["base_url"] = llm.get("base_url") or ""
    return merged


def merge_payload(payload: dict):
    current = get_effective_settings()
    return _merge_settings(current, payload)


def embedding_changed(old: dict, new: dict):
    a = old.get("embedding") or {}
    b = new.get("embedding") or {}
    for k in ("provider", "base_url", "model", "api_key"):
        if str(a.get(k) or "") != str(b.get(k) or ""):
            return True
    return False


def _resolved_llm(overrides: dict | None = None):
    base = get_effective_settings()["llm"]
    if overrides:
        for k, v in overrides.items():
            if k in ("api_key_configured", "api_key_masked", "active", "clear_api_key"):
                continue
            if k == "api_key":
                if str(v or "").strip():
                    base[k] = str(v).strip()
                continue
            base[k] = v
    return base


def _resolved_embedding(overrides: dict | None = None):
    base = get_effective_settings()["embedding"]
    if overrides:
        for k, v in overrides.items():
            if k in ("api_key_configured", "api_key_masked", "active_provider", "active_model", "active_dim", "degraded", "clear_api_key"):
                continue
            if k == "api_key":
                if str(v or "").strip():
                    base[k] = str(v).strip()
                continue
            base[k] = v
    if not base.get("base_url"):
        base["base_url"] = get_effective_settings()["llm"]["base_url"]
    return base


def _resolved_reranker(overrides: dict | None = None):
    base = get_effective_settings()["reranker"]
    if overrides:
        for k, v in overrides.items():
            if k in ("api_key_configured", "api_key_masked", "clear_api_key"):
                continue
            if k == "api_key":
                if str(v or "").strip():
                    base[k] = str(v).strip()
                continue
            base[k] = v
    if not base.get("base_url"):
        base["base_url"] = get_effective_settings()["llm"]["base_url"]
    return base


_METADATA_HOSTS = {"169.254.169.254", "100.100.100.200", "metadata.google.internal", "metadata"}


def _assert_not_metadata(url: str):
    host = (urllib.parse.urlparse(url).hostname or "").lower()
    if host in _METADATA_HOSTS:
        raise ValueError("禁止指向云元数据地址")


def test_target(target: str, overrides: dict | None = None):
    t0 = time.perf_counter()
    if target == "llm":
        cfg = _resolved_llm(overrides)
        url = (cfg.get("base_url") or "https://api.openai.com/v1").rstrip("/") + "/chat/completions"
        try:
            _assert_not_metadata(url)
        except ValueError as exc:
            return {"ok": False, "target": target, "latencyMs": 0, "error": str(exc)}
        headers = {"Content-Type": "application/json"}
        if cfg.get("api_key"):
            headers["Authorization"] = f"Bearer {cfg['api_key']}"
        payload = {
            "model": cfg.get("model") or "gpt-4o-mini",
            "messages": [{"role": "user", "content": "请回复：pong"}],
            "temperature": 0,
            "max_tokens": 16,
            "stream": False,
        }
        try:
            with httpx.Client(timeout=min(30, float(cfg.get("timeout") or 30))) as client:
                resp = client.post(url, headers=headers, json=payload)
            elapsed = int((time.perf_counter() - t0) * 1000)
            if resp.status_code >= 400:
                return {"ok": False, "target": target, "latencyMs": elapsed, "error": f"HTTP {resp.status_code}: {resp.text[:240]}"}
            data = resp.json()
            content = ""
            try:
                content = (data.get("choices") or [{}])[0].get("message", {}).get("content") or ""
            except Exception:
                pass
            return {"ok": True, "target": target, "latencyMs": elapsed, "model": cfg.get("model"), "sample": str(content)[:80]}
        except Exception as exc:
            return {"ok": False, "target": target, "latencyMs": int((time.perf_counter() - t0) * 1000), "error": str(exc)}
    if target == "embedding":
        cfg = _resolved_embedding(overrides)
        provider_mode = str(cfg.get("provider") or "auto").lower()
        use_openai = provider_mode == "openai" or (provider_mode == "auto" and bool(cfg.get("api_key")))
        if not use_openai:
            return {"ok": True, "target": target, "latencyMs": int((time.perf_counter() - t0) * 1000), "message": f"本地哈希向量（{config.HASH_EMBED_DIM} 维），无需远程连接"}
        url = (cfg.get("base_url") or "https://api.openai.com/v1").rstrip("/") + "/embeddings"
        try:
            _assert_not_metadata(url)
        except ValueError as exc:
            return {"ok": False, "target": target, "latencyMs": 0, "error": str(exc)}
        headers = {"Content-Type": "application/json"}
        if cfg.get("api_key"):
            headers["Authorization"] = f"Bearer {cfg['api_key']}"
        try:
            with httpx.Client(timeout=30) as client:
                resp = client.post(url, headers=headers, json={"model": cfg.get("model") or "text-embedding-3-small", "input": ["ping"]})
            elapsed = int((time.perf_counter() - t0) * 1000)
            if resp.status_code >= 400:
                return {"ok": False, "target": target, "latencyMs": elapsed, "error": f"HTTP {resp.status_code}: {resp.text[:240]}"}
            data = resp.json()
            vectors = data.get("data") or []
            dim = len(vectors[0].get("embedding") or []) if vectors else 0
            return {"ok": True, "target": target, "latencyMs": elapsed, "model": cfg.get("model"), "dim": dim}
        except Exception as exc:
            return {"ok": False, "target": target, "latencyMs": int((time.perf_counter() - t0) * 1000), "error": str(exc)}
    if target == "reranker":
        cfg = _resolved_reranker(overrides)
        prov = str(cfg.get("provider") or "none").lower()
        if prov == "none":
            return {"ok": True, "target": target, "latencyMs": 0, "message": "未启用 Reranker"}
        url = (cfg.get("base_url") or "https://api.openai.com/v1").rstrip("/") + "/rerank"
        try:
            _assert_not_metadata(url)
        except ValueError as exc:
            return {"ok": False, "target": target, "latencyMs": 0, "error": str(exc)}
        headers = {"Content-Type": "application/json"}
        if cfg.get("api_key"):
            headers["Authorization"] = f"Bearer {cfg['api_key']}"
        try:
            with httpx.Client(timeout=30) as client:
                resp = client.post(url, headers=headers, json={"model": cfg.get("model") or "BAAI/bge-reranker-v2-m3", "query": "ping", "documents": ["ping", "pong"], "top_n": 2})
            elapsed = int((time.perf_counter() - t0) * 1000)
            if resp.status_code >= 400:
                return {"ok": False, "target": target, "latencyMs": elapsed, "error": f"HTTP {resp.status_code}: {resp.text[:240]}"}
            return {"ok": True, "target": target, "latencyMs": elapsed, "model": cfg.get("model")}
        except Exception as exc:
            return {"ok": False, "target": target, "latencyMs": int((time.perf_counter() - t0) * 1000), "error": str(exc)}
    return {"ok": False, "target": target, "error": "不支持的测试目标"}


# ---------- Runtime status / embedding rebuild ----------

def runtime_info():
    provider = get_embedding_provider()
    llm_active = bool(config.LLM_ENABLED)
    dim = provider.known_dim()
    return {
        "llmMode": "llm" if llm_active else "extractive",
        "llmEnabled": llm_active,
        "llmModel": config.LLM_MODEL if llm_active else None,
        "enabledMode": config.LLM_ENABLED_MODE,
        "embeddingProvider": provider.provider,
        "embeddingModel": provider.model,
        "embeddingDim": dim,
        "embeddingDegraded": bool(provider.degraded),
        "rerankerProvider": config.RERANKER_PROVIDER,
    }


_rebuild_lock = threading.Lock()
_rebuild_pending = False
_rebuild_state = {
    "running": False,
    "stage": "idle",
    "progress": 0,
    "total": 0,
    "error": "",
    "startedAt": "",
    "finishedAt": "",
}


def get_rebuild_state():
    with _rebuild_lock:
        return dict(_rebuild_state)


def _set_rebuild(**fields):
    with _rebuild_lock:
        _rebuild_state.update(fields)


def reembed_all_chunks(provider, on_progress=None):
    # 父块不参与检索（无向量）；QA 块按问题文本向量化（G-05）
    rows = db.query("SELECT id, content, chunk_type, qa_question FROM chunks WHERE chunk_type != 'parent' ORDER BY id")
    total = len(rows)
    if not total:
        db.set_meta("embedding_signature", provider.signature())
        return 0
    computed = []
    batch = 64
    for i in range(0, total, batch):
        part = rows[i:i + batch]
        vectors = provider.embed_batch([r.get("qa_question") or r.get("content") or "" for r in part])
        computed.extend((r["id"], vector_to_blob(v)) for r, v in zip(part, vectors))
        if on_progress:
            on_progress(min(80, int((i + len(part)) / total * 80)), f"重新向量化 {i + len(part)}/{total}")
    with db.transaction() as conn:
        for cid, blob in computed:
            conn.execute("UPDATE chunks SET vector = ? WHERE id = ?", (blob, cid))
    db.set_meta("embedding_signature", provider.signature())
    return total


def _embedding_rebuild_worker():
    global _rebuild_pending
    while True:
        provider = get_embedding_provider()
        try:
            provider.reload()
            total = reembed_all_chunks(
                provider,
                on_progress=lambda pct, detail="": _set_rebuild(progress=pct, stage=detail or "重新向量化"),
            )
            _set_rebuild(progress=88, stage="重建向量索引", total=total)
            store = create_vector_store(provider)
            if hasattr(store, "rebuild_all"):
                store.rebuild_all()
            else:
                store.ensure_synced()
            ingest.set_vector_store(store)
            logger.info("embedding rebuild finished: %s chunks (%s)", total, provider.signature())
        except Exception as exc:
            provider.degraded = True
            provider.last_error = str(exc)
            with _rebuild_lock:
                _rebuild_pending = False
                _rebuild_state.update(running=False, stage="失败", error=str(exc)[:500], finishedAt=db.now_iso())
            logger.warning("embedding rebuild failed: %s", exc)
            return
        with _rebuild_lock:
            if _rebuild_pending:
                _rebuild_pending = False
                _rebuild_state.update(progress=0, stage="准备重建", error="", startedAt=db.now_iso(), finishedAt="")
                continue
            _rebuild_state.update(running=False, progress=100, stage="完成", finishedAt=db.now_iso())
            return


def start_embedding_rebuild():
    global _rebuild_pending
    with _rebuild_lock:
        if _rebuild_state["running"]:
            _rebuild_pending = True
            return False
        total = db.query_one("SELECT COUNT(*) AS n FROM chunks")["n"]
        _rebuild_state.update({
            "running": True, "stage": "准备重建", "progress": 0, "total": total,
            "error": "", "startedAt": db.now_iso(), "finishedAt": "",
        })
    threading.Thread(target=_embedding_rebuild_worker, name="embedding-rebuild", daemon=True).start()
    return True
