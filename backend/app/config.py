import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load_env_file(path: Path):
    if not path.exists():
        return
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k = k.strip()
            v = v.strip().strip('"').strip("'")
            if k and k not in os.environ:
                os.environ[k] = v
    except Exception:
        pass


def _resolve_paths(root: Path):
    data = Path(os.getenv("DATA_DIR", str(root / "data"))).resolve()
    upload = data / "uploads"
    db_path = Path(os.getenv("DB_PATH", str(data / "rag.db"))).resolve()
    return data, upload, db_path


def bootstrap(root: Path = ROOT):
    """先加载 .env 再解析路径，保证 .env 中 DATA_DIR/DB_PATH 生效（R-05）。"""
    _load_env_file(Path(root) / ".env")
    return _resolve_paths(Path(root))


DATA_DIR, UPLOAD_DIR, DB_PATH = bootstrap()
SAMPLES_DIR = ROOT / "samples"
TOOLS_DIR = ROOT / "tools"
OCR_BIN = TOOLS_DIR / "bin" / "ocr"
ARTIFACT_BIN = TOOLS_DIR / "bin" / "make-artifacts"

DATA_DIR.mkdir(parents=True, exist_ok=True)
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)

SEED = os.getenv("SEED", "0") not in ("0", "false", "False", "no")  # 默认不注入演示数据（R-08）

# Milvus / vector store
VECTOR_BACKEND = os.getenv("VECTOR_BACKEND", "auto").lower()  # auto | milvus | sqlite
_raw_milvus_uri = os.getenv("MILVUS_URI", str(DATA_DIR / "milvus.db"))
if "://" not in _raw_milvus_uri and not os.path.isabs(_raw_milvus_uri):
    MILVUS_URI = str((ROOT / _raw_milvus_uri).resolve())
else:
    MILVUS_URI = _raw_milvus_uri
MILVUS_TOKEN = os.getenv("MILVUS_TOKEN", "")
MILVUS_COLLECTION = os.getenv("MILVUS_COLLECTION", "rag_chunks")

# OpenAI-compatible LLM
LLM_API_KEY = os.getenv("LLM_API_KEY") or os.getenv("OPENAI_API_KEY") or ""
LLM_BASE_URL = (os.getenv("LLM_BASE_URL") or os.getenv("OPENAI_BASE_URL") or "https://api.openai.com/v1").rstrip("/")
LLM_MODEL = os.getenv("LLM_MODEL", "gpt-4o-mini")
LLM_TEMPERATURE = float(os.getenv("LLM_TEMPERATURE", "0.2"))
LLM_TIMEOUT = float(os.getenv("LLM_TIMEOUT", "90"))
_llm_mode = os.getenv("LLM_ENABLED", "auto").lower()
LLM_ENABLED_MODE = "off" if _llm_mode in ("0", "false", "no", "off") else ("on" if _llm_mode in ("1", "true", "yes", "on") else "auto")
LLM_ENABLED = LLM_ENABLED_MODE == "on" or (LLM_ENABLED_MODE == "auto" and bool(LLM_API_KEY))

# Embedding: auto | openai | hash
EMBEDDING_PROVIDER = os.getenv("EMBEDDING_PROVIDER", "auto").lower()
EMBEDDING_API_KEY = os.getenv("EMBEDDING_API_KEY") or LLM_API_KEY
EMBEDDING_BASE_URL = (os.getenv("EMBEDDING_BASE_URL") or LLM_BASE_URL).rstrip("/")
EMBEDDING_MODEL = os.getenv("EMBEDDING_MODEL", "text-embedding-3-small")
EMBEDDING_TIMEOUT = float(os.getenv("EMBEDDING_TIMEOUT", "60"))
HASH_EMBED_DIM = int(os.getenv("HASH_EMBED_DIM", "512"))

# ---------- V3: Auth / RBAC / CORS ----------
CORS_ORIGINS = [x.strip() for x in os.getenv("CORS_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173,http://localhost:4173,http://127.0.0.1:4173").split(",") if x.strip()]
AUTH_SECRET = os.getenv("AUTH_SECRET", "")
AUTH_TOKEN_DAYS = int(os.getenv("AUTH_TOKEN_DAYS", "7"))
ADMIN_USERNAME = os.getenv("ADMIN_USERNAME", "admin")
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "")
SEED_DEMO_USERS = os.getenv("SEED_DEMO_USERS", "0") in ("1", "true", "True", "yes")
APP_SECRET_KEY = os.getenv("APP_SECRET_KEY", "")
LLM_ALLOW_SENSITIVE_EXTERNAL = os.getenv("LLM_ALLOW_SENSITIVE_EXTERNAL", "0") in ("1", "true", "True", "yes")
LLM_CONTEXT_CHARS = int(os.getenv("LLM_CONTEXT_CHARS", "24000"))

# ---------- V3: Retrieval / Reranker ----------
RERANKER_PROVIDER = os.getenv("RERANKER_PROVIDER", "none").lower()  # none | openai_compatible | jina | bge
RERANKER_BASE_URL = (os.getenv("RERANKER_BASE_URL") or LLM_BASE_URL).rstrip("/")
RERANKER_API_KEY = os.getenv("RERANKER_API_KEY") or LLM_API_KEY
RERANKER_MODEL = os.getenv("RERANKER_MODEL", "BAAI/bge-reranker-v2-m3")
RERANK_TOP_N = int(os.getenv("RERANK_TOP_N", "30"))
RERANK_TIMEOUT = float(os.getenv("RERANK_TIMEOUT", "30"))
EMBEDDING_BATCH_SIZE = int(os.getenv("EMBEDDING_BATCH_SIZE", "32"))
EMBEDDING_MAX_RETRIES = int(os.getenv("EMBEDDING_MAX_RETRIES", "3"))
OCR_ENGINE = os.getenv("OCR_ENGINE", "auto").lower()  # auto | vision | rapidocr | tesseract
OCR_AUTO_BUILD = os.getenv("OCR_AUTO_BUILD", "0") in ("1", "true", "True", "yes")
FRONTEND_URL = os.getenv("FRONTEND_URL", "http://localhost:5173").rstrip("/")
SYNC_TZ = os.getenv("SYNC_TZ", "UTC")
MEMORY_TURNS = int(os.getenv("MEMORY_TURNS", "6"))

# DeepResearch / Agentic RAG（G-11）：研究循环护栏
RESEARCH_ENABLED = os.getenv("RESEARCH_ENABLED", "1").lower() in ("1", "true", "yes", "on")
RESEARCH_MAX_ROUNDS = int(os.getenv("RESEARCH_MAX_ROUNDS", "3"))        # 检索-评估最大轮数
RESEARCH_MAX_SUBQUESTIONS = int(os.getenv("RESEARCH_MAX_SUBQUESTIONS", "5"))
RESEARCH_MAX_QUERIES = int(os.getenv("RESEARCH_MAX_QUERIES", "12"))     # 全程检索调用上限
RESEARCH_TIME_BUDGET_S = float(os.getenv("RESEARCH_TIME_BUDGET_S", "180"))  # 墙钟预算
RESEARCH_STEP_TIMEOUT_S = float(os.getenv("RESEARCH_STEP_TIMEOUT_S", "45")) # 规划/评估单次 LLM 超时

# ---------- Multi-tenant / PostgreSQL / Redis / S3 (可选，默认保持 SQLite 单机模式) ----------
DATABASE_URL = os.getenv("DATABASE_URL", "")  # postgresql://... 时启用 db_pg
PG_POOL_MIN = int(os.getenv("PG_POOL_MIN", "2"))
PG_POOL_MAX = int(os.getenv("PG_POOL_MAX", "16"))
REDIS_URL = os.getenv("REDIS_URL", "")
STORAGE_BACKEND = os.getenv("STORAGE_BACKEND", "local").lower()  # local | s3
S3_BUCKET = os.getenv("S3_BUCKET", "")
S3_REGION = os.getenv("S3_REGION", "us-east-1")
S3_ENDPOINT = os.getenv("S3_ENDPOINT", "")
S3_ACCESS_KEY = os.getenv("S3_ACCESS_KEY", "")
S3_SECRET_KEY = os.getenv("S3_SECRET_KEY", "")
TENANT_HEADER = os.getenv("TENANT_HEADER", "X-Tenant-Id")
STRICT_TENANT_HEADER = os.getenv("STRICT_TENANT_HEADER", "0").lower() in ("1", "true", "yes", "on")

# 问答体验（G-09）与运营（G-08）
CHAT_SUGGESTIONS = os.getenv("CHAT_SUGGESTIONS", "1").lower() in ("1", "true", "yes", "on")
SUGGESTIONS_TIMEOUT_S = float(os.getenv("SUGGESTIONS_TIMEOUT_S", "20"))
USAGE_PRICE_PER_1K = float(os.getenv("USAGE_PRICE_PER_1K", "0"))  # 每 1K token 估算单价（0=未配置）
RATELIMIT_BACKEND = os.getenv("RATELIMIT_BACKEND", "sqlite").lower()  # sqlite | memory
LOG_RETENTION_DAYS = int(os.getenv("LOG_RETENTION_DAYS", "0"))
COOKIE_SECURE = os.getenv("COOKIE_SECURE", "").lower() in ("1", "true", "yes") or FRONTEND_URL.startswith("https://")
