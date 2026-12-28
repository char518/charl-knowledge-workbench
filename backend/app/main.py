import logging
import os
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from . import auth, config, db, ingest, jobs, llm, model_config
from .embeddings import get_embedding_provider
from .routers import auth as auth_router
from .routers import chat as chat_router
from .routers import chunks as chunks_router
from .routers import documents as documents_router
from .routers import jobs as jobs_router
from .routers import kbs as kbs_router
from .routers import misc as misc_router
from .routers import model_config as model_config_router
from .routers import recall as recall_router
from .routers import open_api as open_api_router
from .routers import im_bots as im_bots_router
from .routers import sources as sources_router
from .routers import users as users_router
from .vector_store import create_vector_store

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger("ragagent")


def ensure_embedding_consistency(provider):
    sig = provider.signature()
    rows = db.query("SELECT id, vector FROM chunks")
    if not rows:
        db.set_meta("embedding_signature", sig)
        return False
    vector_lengths = {len(r["vector"]) for r in rows if r.get("vector")}
    expected = provider.dim * 4
    stored_sig = db.get_meta("embedding_signature")
    if stored_sig == sig and (not vector_lengths or vector_lengths == {expected}):
        return False
    if stored_sig is None and provider.provider == "hash" and vector_lengths == {expected}:
        db.set_meta("embedding_signature", sig)
        return False
    logger.info("Re-embedding %d chunks for embedding provider %s", len(rows), sig)
    model_config.reembed_all_chunks(provider)
    return True


def _existing_vector_dim():
    row = db.query_one("SELECT vector FROM chunks WHERE vector IS NOT NULL AND vector != '' LIMIT 1")
    if row and row.get("vector"):
        return len(row["vector"]) // 4
    return config.HASH_EMBED_DIM


from contextlib import asynccontextmanager


@asynccontextmanager
async def lifespan(app: FastAPI):
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    config.UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    ingest.ensure_tools()
    auth.ensure_bootstrap_users()
    if model_config.load_saved_config():
        logger.info("Model configuration restored from database")
    provider = get_embedding_provider()
    reembedded = False
    dim_override = None
    try:
        reembedded = ensure_embedding_consistency(provider)
    except Exception as exc:
        provider.degraded = True
        provider.last_error = str(exc)
        dim_override = _existing_vector_dim()
        logger.warning("Embedding provider degraded at startup (%s); vector recall will use existing vectors", exc)
    store = create_vector_store(provider, dim_override=dim_override)
    ingest.set_vector_store(store)
    app.state.vector_store = store
    try:
        if reembedded and hasattr(store, "rebuild_all"):
            store.rebuild_all()
        else:
            store.ensure_synced()
    except Exception as exc:
        logger.warning("vector store sync failed: %s", exc)
    if config.SEED:
        try:
            from .seed import seed_database
            seed_database()
        except Exception as exc:
            logger.error("seed failed: %s", exc)
    auth.ensure_bootstrap_users()
    recovered = jobs.recover_interrupted_jobs()
    if recovered:
        logger.warning("Recovered %d interrupted jobs from previous run", recovered)
    jobs.start_scheduler()
    try:
        from . import readiness
        rep = readiness.report()
        for item in rep["checks"]:
            if item["status"] == "fail":
                logger.warning("[readiness FAIL] %s: %s | 修复: %s", item["label"], item["detail"], item["fix"])
            elif item["status"] == "warn":
                logger.warning("[readiness WARN] %s: %s | 建议: %s", item["label"], item["detail"], item["fix"])
    except Exception as exc:
        logger.warning("readiness check failed: %s", exc)
    logger.info(
        "RAG backend v3 ready: vector=%s embedding=%s%s llm=%s",
        store.backend, provider.signature(), " (degraded)" if provider.degraded else "",
        llm.llm_model() if llm.llm_enabled() else "extractive",
    )
    yield
    jobs.shutdown()
    from . import db_dialect
    if db_dialect.is_pg():
        from . import db_pg
        db_pg.close_pool()


app = FastAPI(title="charl 的知识工作台 API", version="3.0.0", lifespan=lifespan)


@app.middleware("http")
async def request_id_middleware(request: Request, call_next):
    import re
    from . import tenant
    rid = request.headers.get("x-request-id") or db.uid("req")[:12]
    request.state.request_id = rid
    raw_tid = (request.headers.get(config.TENANT_HEADER) or request.query_params.get("tenant") or "").strip()
    if raw_tid and not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", raw_tid):
        return JSONResponse(status_code=400, content={"error": "非法的租户标识"})
    tid = raw_tid or tenant.DEFAULT_TENANT_ID
    request.state.tenant_explicit = bool(raw_tid)
    with tenant.tenant_scope(tid):
        request.state.tenant_id = tid
        response = await call_next(request)
        final_tid = getattr(request.state, "tenant_id", tid) or tid
    response.headers["X-Request-Id"] = rid
    response.headers["X-Tenant-Id"] = final_tid
    from .routers.misc import bump_metrics
    bump_metrics(response.status_code)
    return response
_origins = config.CORS_ORIGINS or ["http://localhost:5173"]
if "*" in _origins:
    app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_credentials=False, allow_methods=["*"], allow_headers=["*"])
else:
    app.add_middleware(
        CORSMiddleware, allow_origins=_origins, allow_credentials=True,
        allow_methods=["*"], allow_headers=["*"],
    )


@app.exception_handler(HTTPException)
async def http_exception_handler(request: Request, exc: HTTPException):
    return JSONResponse(status_code=exc.status_code, content={"error": exc.detail})


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    return JSONResponse(status_code=422, content={"error": f"请求参数错误: {exc.errors()[:2]}"})


@app.exception_handler(Exception)
async def generic_exception_handler(request: Request, exc: Exception):
    error_id = db.uid("err")[:10]
    logger.exception("unhandled API error [%s]", error_id)
    return JSONResponse(status_code=500, content={"error": f"服务器内部错误 (参考码: {error_id})"})


app.include_router(auth_router.router)
app.include_router(users_router.router)
app.include_router(kbs_router.router)
app.include_router(sources_router.router)
app.include_router(sources_router.integrations_router)
app.include_router(jobs_router.router)
app.include_router(documents_router.router)
app.include_router(chunks_router.router)
app.include_router(misc_router.router)
app.include_router(model_config_router.router)
app.include_router(recall_router.router)
app.include_router(open_api_router.router)
app.include_router(open_api_router.admin_router)
app.include_router(im_bots_router.router)
app.include_router(im_bots_router.admin_router)
app.include_router(chat_router.router)


# ---------------------------------------------------------------- 单容器交付（R-93）
# 托管前端构建产物（SPA fallback），与 /api 同源，免 CORS/Cookie 跨域问题。
# 开发模式仍可用 npm run dev（Vite 5173 代理 /api → 8787）。
_FRONTEND_DIST = Path(__file__).resolve().parent.parent.parent / "frontend" / "dist"
if _FRONTEND_DIST.is_dir():
    from fastapi.responses import FileResponse
    from fastapi.staticfiles import StaticFiles

    if (_FRONTEND_DIST / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory=_FRONTEND_DIST / "assets"), name="spa-assets")

    _SPA_RESERVED = ("/api/", "/docs", "/redoc", "/openapi.json", "/metrics")

    # 中间件兜底而非 catch-all 路由：不抢占路由匹配优先级，
    # 运行期动态注册的 /api 路由与 404 JSON 语义均不受影响。
    @app.middleware("http")
    async def spa_fallback_middleware(request: Request, call_next):
        response = await call_next(request)
        if (response.status_code == 404 and request.method in ("GET", "HEAD")
                and not request.url.path.startswith(_SPA_RESERVED)):
            rel = request.url.path.lstrip("/")
            candidate = (_FRONTEND_DIST / rel).resolve()
            if rel and candidate.is_file() and str(candidate).startswith(str(_FRONTEND_DIST.resolve())):
                return FileResponse(candidate)
            return FileResponse(_FRONTEND_DIST / "index.html")
        return response


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("app.main:app", host="127.0.0.1", port=int(os.getenv("PORT", "8787")), reload=False)
