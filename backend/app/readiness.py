"""生产就绪检查（R-44）：交付真实客户前的配置/数据/依赖体检。"""
import time

from . import config, db

_STARTED = time.time()


def checks() -> list[dict]:
    from . import llm, model_config
    from .embeddings import get_embedding_provider
    from .ingest import get_vector_store
    provider = get_embedding_provider()
    store = get_vector_store()
    docs = db.query_one("SELECT COUNT(*) AS n FROM documents WHERE status='ready'")["n"]
    chunks = db.query_one("SELECT COUNT(*) AS n FROM chunks")["n"]
    items = []

    def add(cid, label, status, detail, fix=""):
        items.append({"id": cid, "label": label, "status": status, "detail": detail, "fix": fix})

    if llm.llm_enabled():
        add("llm", "LLM 生成", "ok", f"已启用：{llm.llm_model()}")
    else:
        add("llm", "LLM 生成", "fail", "未启用大模型，当前为本地抽取式回答",
            "管理后台 → 模型配置：填写 Base URL/模型/API Key（或强制启用本地模型）")
    if provider.provider != "hash":
        add("embedding", "语义向量", "ok", f"{provider.provider}:{provider.model}")
    else:
        add("embedding", "语义向量", "fail", "仍为本地哈希向量（仅词面匹配，无语义召回）",
            "模型配置 → Embedding：接入真实向量模型（如 bge-m3 / text-embedding-3-small）")
    if config.RERANKER_PROVIDER not in ("", "none", "off"):
        add("reranker", "精排", "ok", config.RERANKER_PROVIDER)
    else:
        add("reranker", "精排", "warn", "未启用 Reranker，标题词/字段名场景排序可能不稳",
            "模型配置 → Reranker：启用 bge-reranker / jina")
    add("seed", "演示数据", "ok" if not config.SEED else "warn",
        "SEED 关闭" if not config.SEED else "SEED 开启：新环境会自动注入演示文档", "生产设置 SEED=0")
    add("auth_secret", "会话密钥", "ok" if config.AUTH_SECRET else "warn",
        "AUTH_SECRET 已显式配置" if config.AUTH_SECRET else "AUTH_SECRET 缺省（随机存库）；多副本必须显式同值",
        "环境变量 AUTH_SECRET 设置强随机值")
    add("app_secret", "凭证主密钥", "ok" if config.APP_SECRET_KEY else "warn",
        "APP_SECRET_KEY 已显式配置" if config.APP_SECRET_KEY else "主密钥与密文同库，仅防明文列泄露",
        "环境变量/KMS 提供 APP_SECRET_KEY，并用 rotate_master_key 轮换")
    cors_bad = "*" in config.CORS_ORIGINS
    add("cors", "CORS", "fail" if cors_bad else "ok",
        "CORS 为通配符" if cors_bad else "CORS 白名单：" + ",".join(config.CORS_ORIGINS),
        "CORS_ORIGINS 设置为实际前端域名")
    add("cookie", "Cookie 安全", "ok" if config.COOKIE_SECURE else "warn",
        "Secure 已启用" if config.COOKIE_SECURE else "Cookie 未加 Secure（仅 HTTP 部署）",
        "HTTPS 部署后设置 COOKIE_SECURE=1 或 FRONTEND_URL=https://…")
    backend = getattr(store, "backend", "unavailable")
    if backend == "milvus" and not str(config.MILVUS_URI).startswith("http"):
        add("vector", "向量库", "warn", "Milvus Lite 单进程文件锁：不可多 worker/多副本",
            "生产改用远程 Milvus（MILVUS_URI=http://…）")
    elif backend == "sqlite":
        add("vector", "向量库", "warn", "回退 SQLite 向量（演示/降级模式）", "检查 Milvus 可用性")
    else:
        add("vector", "向量库", "ok", f"{backend} · {config.MILVUS_URI}")
    add("fts", "全文索引", "ok" if db.fts_available() else "fail",
        "FTS5 可用" if db.fts_available() else "FTS5 不可用（BM25 回退 Python）",
        "POST /api/admin/rebuild-fts 或 python -m app.rebuild_fts")
    add("data", "知识数据", "ok" if docs and chunks else "warn",
        f"{docs} 篇就绪文档 / {chunks} 个 Chunk" if docs else "知识库为空：员工端将无可用知识",
        "上传业务文档或配置在线数据源同步")
    add("retention", "日志保留", "ok" if config.LOG_RETENTION_DAYS else "warn",
        f"保留 {config.LOG_RETENTION_DAYS} 天" if config.LOG_RETENTION_DAYS else "未配置保留期：问答日志无限增长",
        "LOG_RETENTION_DAYS 设置合规保留期（如 180）")
    return items


def report() -> dict:
    items = checks()
    fails = [i for i in items if i["status"] == "fail"]
    warns = [i for i in items if i["status"] == "warn"]
    return {
        "ready": not fails,
        "productionReady": not fails and not warns,
        "checks": items,
        "failCount": len(fails),
        "warnCount": len(warns),
        "uptimeSeconds": int(time.time() - _STARTED),
    }
