import hashlib
import json
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

from . import config, db_dialect, tenant

config.DATA_DIR.mkdir(parents=True, exist_ok=True)
config.UPLOAD_DIR.mkdir(parents=True, exist_ok=True)

_local = threading.local()
_fts_available = True

DEFAULT_SAMPLE_QUESTIONS = [
    "专业版一年多少钱？包含多少知识库容量？",
    "一线城市普通员工住宿标准是多少？",
    "客户 P1 故障多久内要恢复？",
    "访客的临时通行卡可以带进研发区吗？",
]


def _get_conn() -> sqlite3.Connection:
    conn = getattr(_local, "conn", None)
    if conn is None:
        conn = sqlite3.connect(str(config.DB_PATH), timeout=30)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA synchronous = NORMAL")
        conn.execute("PRAGMA busy_timeout = 15000")
        conn.execute("PRAGMA foreign_keys = ON")
        _local.conn = conn
    return conn


def uid(prefix: str = "") -> str:
    s = uuid.uuid4().hex
    return f"{prefix}_{s}" if prefix else s


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def json_load(v, fallback=None):
    if v is None:
        return fallback
    try:
        return json.loads(v)
    except Exception:
        return fallback


def json_dump(v) -> str:
    return json.dumps(v, ensure_ascii=False, separators=(",", ":"))


class _PgCompatConn:
    """包装 psycopg connection，让现有 `with db.transaction() as conn:` 自动转换 `?` → `%s`。"""

    def __init__(self, conn):
        self._conn = conn

    def execute(self, sql: str, params=()):
        return self._conn.execute(db_dialect.translate_placeholders(sql), tuple(params))

    def executemany(self, sql: str, seq):
        with self._conn.cursor() as cur:
            cur.executemany(db_dialect.translate_placeholders(sql), list(seq))
            return cur


def query(sql: str, params=()) -> list[dict]:
    if db_dialect.is_pg():
        from . import db_pg
        return db_pg.query(sql, params)
    rows = _get_conn().execute(sql, params).fetchall()
    return [dict(r) for r in rows]


def query_one(sql: str, params=()):
    if db_dialect.is_pg():
        from . import db_pg
        return db_pg.query_one(sql, params)
    r = _get_conn().execute(sql, params).fetchone()
    return dict(r) if r else None


def execute(sql: str, params=()):
    if db_dialect.is_pg():
        from . import db_pg
        return None, db_pg.execute(sql, params)
    conn = _get_conn()
    cur = conn.execute(sql, params)
    conn.commit()
    return cur.lastrowid, cur.rowcount


def executemany(sql: str, seq):
    if db_dialect.is_pg():
        from . import db_pg
        db_pg.executemany(sql, seq)
        return None
    conn = _get_conn()
    cur = conn.executemany(sql, seq)
    conn.commit()
    return cur.rowcount


@contextmanager
def transaction():
    if db_dialect.is_pg():
        from . import db_pg
        with db_pg.transaction() as conn:
            yield _PgCompatConn(conn)
        return
    conn = _get_conn()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise


def log_event(doc_id, stage, status, detail, ms=0):
    execute(
        "INSERT INTO ingest_events (id, doc_id, stage, status, detail, ms, created_at) VALUES (?,?,?,?,?,?,?)",
        (uid("evt"), doc_id, stage, status, detail, int(ms), now_iso()),
    )


def purge_query_logs(days: int) -> int:
    if not days or days <= 0:
        return 0
    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    _, n = execute("DELETE FROM query_logs WHERE created_at < ?", (cutoff,))
    return n


def get_meta(key: str, default=None):
    row = query_one("SELECT value FROM app_meta WHERE key = ?", (key,))
    return row["value"] if row else default


def set_meta(key: str, value: str):
    execute(
        "INSERT INTO app_meta (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, str(value)),
    )


def _table_columns(conn, table: str) -> set[str]:
    try:
        return {r[1] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}
    except Exception:
        return set()


def _add_column(conn, table: str, col: str, ddl: str):
    if col not in _table_columns(conn, table):
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {ddl}")


def _kb_id_for_slug(slug: str) -> str:
    slug = (slug or "default").strip() or "default"
    if slug == "default":
        return "kb_default"
    return "kb_" + hashlib.sha1(slug.encode("utf-8")).hexdigest()[:12]


def _migrate(conn: sqlite3.Connection):
    # keep kb_id mapping and ensure default KB exists
    now = now_iso()
    conn.execute(
        """INSERT OR IGNORE INTO knowledge_bases
           (id, slug, name, description, visibility, classification, allow_external_llm, default_strategy, sample_questions, created_at, updated_at)
           VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
        ("kb_default", "default", "默认知识库", "系统默认企业知识库", "public", "L2", 1, "auto", json_dump(DEFAULT_SAMPLE_QUESTIONS), now, now),
    )
    slugs = [r[0] for r in conn.execute("SELECT DISTINCT kb FROM documents WHERE kb IS NOT NULL AND kb != ''").fetchall()]
    for slug in slugs:
        kid = _kb_id_for_slug(slug)
        conn.execute(
            """INSERT OR IGNORE INTO knowledge_bases
               (id, slug, name, description, visibility, classification, allow_external_llm, default_strategy, sample_questions, created_at, updated_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
            (kid, slug, slug, "", "public", "L2", 1, "auto", "[]", now, now),
        )
        conn.execute("UPDATE documents SET kb_id = ? WHERE (kb_id IS NULL OR kb_id = '') AND kb = ?", (kid, slug))
    conn.execute("UPDATE documents SET kb_id = 'kb_default' WHERE kb_id IS NULL OR kb_id = ''")
    conn.execute("UPDATE sessions SET kb_ids = '[]' WHERE kb_ids IS NULL OR kb_ids = ''")
    conn.execute("UPDATE query_logs SET kb_ids = '[]' WHERE kb_ids IS NULL OR kb_ids = ''")
    conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_docs_source_ext ON documents(source_id, external_id) WHERE source_id IS NOT NULL AND external_id != ''"
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_docs_kb_id ON documents(kb_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id)")
    conn.execute("INSERT INTO app_meta (key, value) VALUES ('schema_version','3') ON CONFLICT(key) DO UPDATE SET value='3'")
    conn.commit()


def rebuild_fts(conn=None):
    global _fts_available
    if db_dialect.is_pg():
        # PostgreSQL 模式使用内置 tsvector + GIN 索引，无需维护 SQLite FTS5 表
        _fts_available = True
        return
    owns = conn is None
    conn = conn or _get_conn()
    try:
        from .text import tokenize_fts
        rows = conn.execute("SELECT c.id, c.doc_id, COALESCE(d.kb_id,'kb_default') AS kb_id, c.content FROM chunks c LEFT JOIN documents d ON d.id = c.doc_id").fetchall()
        conn.execute("DELETE FROM chunks_fts")
        conn.executemany(
            "INSERT INTO chunks_fts (chunk_id, doc_id, kb_id, tokens_text) VALUES (?,?,?,?)",
            [(r["id"], r["doc_id"], r["kb_id"], tokenize_fts(r["content"])) for r in rows],
        )
        _fts_available = True
        if owns:
            conn.commit()
    except Exception:
        _fts_available = False
        if owns:
            conn.rollback()


def ensure_fts(conn=None):
    global _fts_available
    if db_dialect.is_pg():
        _fts_available = True
        return
    owns = conn is None
    conn = conn or _get_conn()
    try:
        chunk_count = conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
        fts_count = conn.execute("SELECT COUNT(*) FROM chunks_fts").fetchone()[0]
        if chunk_count != fts_count:
            rebuild_fts(conn)
        else:
            _fts_available = True
        if owns:
            conn.commit()
    except Exception:
        _fts_available = False


def fts_available() -> bool:
    if db_dialect.is_pg():
        return True
    return _fts_available


def upsert_chunk_fts(conn, chunk_id: str, doc_id: str, kb_id: str, tokens_text: str, replace: bool = True):
    """跨方言更新全文索引：PG 写 `chunks.tokens_text`（驱动生成列 search_tsv），SQLite 写 `chunks_fts`。"""
    if db_dialect.is_pg():
        conn.execute("UPDATE chunks SET tokens_text = ? WHERE id = ?", (tokens_text or "", chunk_id))
        return
    if not _fts_available:
        return
    if replace:
        conn.execute("DELETE FROM chunks_fts WHERE chunk_id = ?", (chunk_id,))
    conn.execute(
        "INSERT INTO chunks_fts (chunk_id, doc_id, kb_id, tokens_text) VALUES (?,?,?,?)",
        (chunk_id, doc_id, kb_id or "kb_default", tokens_text or ""),
    )


def delete_chunk_fts(conn, chunk_id: str):
    """跨方言删除单条 Chunk 全文索引（PG 随 chunks 行自动删除）。"""
    if db_dialect.is_pg() or not _fts_available:
        return
    conn.execute("DELETE FROM chunks_fts WHERE chunk_id = ?", (chunk_id,))


def delete_doc_fts(conn, doc_id: str):
    """跨方言删除文档下全部 Chunk 全文索引（PG 随 chunks 行自动删除）。"""
    if db_dialect.is_pg() or not _fts_available:
        return
    conn.execute("DELETE FROM chunks_fts WHERE doc_id = ?", (doc_id,))


def initialize():
    if db_dialect.is_pg():
        # PostgreSQL schema 与 RLS 策略由 backend/sql/postgres/001_init_multi_tenant.sql 管理
        return
    conn = _get_conn()
    conn.execute("PRAGMA journal_mode = WAL")
    conn.executescript(
        """
CREATE TABLE IF NOT EXISTS documents (
  id TEXT PRIMARY KEY,
  kb TEXT NOT NULL DEFAULT 'default',
  name TEXT NOT NULL,
  ext TEXT NOT NULL,
  size INTEGER NOT NULL DEFAULT 0,
  path TEXT,
  status TEXT NOT NULL DEFAULT 'ready',
  parse_mode TEXT DEFAULT 'native',
  strategy TEXT DEFAULT 'auto',
  page_count INTEGER DEFAULT 0,
  char_count INTEGER DEFAULT 0,
  table_count INTEGER DEFAULT 0,
  image_count INTEGER DEFAULT 0,
  chunk_count INTEGER DEFAULT 0,
  token_count INTEGER DEFAULT 0,
  error TEXT,
  meta TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sections (
  id TEXT PRIMARY KEY,
  doc_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
  idx INTEGER NOT NULL,
  title TEXT NOT NULL,
  level INTEGER DEFAULT 1,
  path TEXT,
  page INTEGER DEFAULT 1
);
CREATE TABLE IF NOT EXISTS chunks (
  id TEXT PRIMARY KEY,
  doc_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
  section_id TEXT,
  idx INTEGER NOT NULL,
  content TEXT NOT NULL,
  chunk_type TEXT DEFAULT 'text',
  protected INTEGER DEFAULT 0,
  tokens INTEGER DEFAULT 0,
  start_offset INTEGER DEFAULT 0,
  end_offset INTEGER DEFAULT 0,
  page INTEGER DEFAULT 1,
  enabled INTEGER DEFAULT 1,
  vector_id TEXT,
  vector BLOB,
  keywords TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
  id TEXT PRIMARY KEY,
  title TEXT NOT NULL,
  summary TEXT,
  message_count INTEGER DEFAULT 0,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS messages (
  id TEXT PRIMARY KEY,
  session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
  role TEXT NOT NULL,
  content TEXT NOT NULL,
  meta TEXT,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS query_logs (
  id TEXT PRIMARY KEY,
  session_id TEXT,
  question TEXT NOT NULL,
  answer TEXT,
  mode TEXT,
  latency_ms INTEGER DEFAULT 0,
  top_score REAL DEFAULT 0,
  source_count INTEGER DEFAULT 0,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS ingest_events (
  id TEXT PRIMARY KEY,
  doc_id TEXT,
  stage TEXT,
  status TEXT,
  detail TEXT,
  ms INTEGER DEFAULT 0,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS app_meta (
  key TEXT PRIMARY KEY,
  value TEXT
);
CREATE TABLE IF NOT EXISTS users (
  id TEXT PRIMARY KEY,
  username TEXT NOT NULL UNIQUE,
  display_name TEXT NOT NULL,
  password_hash TEXT NOT NULL,
  role TEXT NOT NULL DEFAULT 'member',
  department TEXT DEFAULT '',
  status TEXT NOT NULL DEFAULT 'active',
  last_login_at TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS knowledge_bases (
  id TEXT PRIMARY KEY,
  slug TEXT NOT NULL UNIQUE,
  name TEXT NOT NULL,
  description TEXT DEFAULT '',
  visibility TEXT NOT NULL DEFAULT 'public',
  classification TEXT NOT NULL DEFAULT 'L2',
  allow_external_llm INTEGER NOT NULL DEFAULT 1,
  default_strategy TEXT NOT NULL DEFAULT 'auto',
  sample_questions TEXT DEFAULT '[]',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS kb_permissions (
  kb_id TEXT NOT NULL REFERENCES knowledge_bases(id) ON DELETE CASCADE,
  user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  permission TEXT NOT NULL DEFAULT 'read',
  created_at TEXT NOT NULL,
  PRIMARY KEY (kb_id, user_id)
);
CREATE TABLE IF NOT EXISTS data_sources (
  id TEXT PRIMARY KEY,
  kb_id TEXT NOT NULL REFERENCES knowledge_bases(id) ON DELETE CASCADE,
  provider TEXT NOT NULL,
  name TEXT NOT NULL,
  credentials_enc TEXT NOT NULL,
  config_json TEXT NOT NULL,
  sync_cron TEXT DEFAULT '',
  enabled INTEGER NOT NULL DEFAULT 1,
  last_sync_at TEXT,
  last_sync_status TEXT,
  last_sync_error TEXT,
  next_sync_at TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS ingest_jobs (
  id TEXT PRIMARY KEY,
  job_type TEXT NOT NULL,
  kb_id TEXT,
  source_id TEXT,
  doc_id TEXT,
  created_by TEXT,
  status TEXT NOT NULL DEFAULT 'queued',
  progress INTEGER NOT NULL DEFAULT 0,
  stage TEXT DEFAULT 'queued',
  total_items INTEGER DEFAULT 1,
  done_items INTEGER DEFAULT 0,
  detail TEXT DEFAULT '',
  error TEXT,
  created_at TEXT NOT NULL,
  started_at TEXT,
  finished_at TEXT
);
CREATE TABLE IF NOT EXISTS scheduler_leader (
  id TEXT PRIMARY KEY,
  holder TEXT NOT NULL,
  heartbeat REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS rate_limits (
  key TEXT PRIMARY KEY,
  window_start REAL NOT NULL,
  count INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS rate_locks (
  key TEXT PRIMARY KEY,
  failures INTEGER NOT NULL DEFAULT 0,
  lock_until REAL NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS auth_audit (
  id TEXT PRIMARY KEY,
  username TEXT DEFAULT '',
  user_id TEXT DEFAULT '',
  event TEXT NOT NULL,
  ip TEXT DEFAULT '',
  detail TEXT DEFAULT '',
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS message_feedback (
  id TEXT PRIMARY KEY,
  message_id TEXT NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
  session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
  user_id TEXT NOT NULL,
  rating INTEGER NOT NULL,
  reason TEXT DEFAULT '',
  created_at TEXT NOT NULL,
  UNIQUE(message_id, user_id)
);
CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
  chunk_id UNINDEXED,
  doc_id UNINDEXED,
  kb_id UNINDEXED,
  tokens_text
);
CREATE INDEX IF NOT EXISTS idx_chunks_doc ON chunks(doc_id);
CREATE INDEX IF NOT EXISTS idx_chunks_enabled ON chunks(enabled);
CREATE INDEX IF NOT EXISTS idx_messages_session ON messages(session_id);
CREATE INDEX IF NOT EXISTS idx_logs_created ON query_logs(created_at);
CREATE TABLE IF NOT EXISTS recall_tests (
  id TEXT PRIMARY KEY,
  kb_id TEXT NOT NULL REFERENCES knowledge_bases(id) ON DELETE CASCADE,
  query TEXT NOT NULL,
  expected_doc_id TEXT,
  expected_chunk_id TEXT,
  expected_terms TEXT DEFAULT '[]',
  note TEXT DEFAULT '',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_recall_tests_kb ON recall_tests(kb_id);
CREATE TABLE IF NOT EXISTS recall_runs (
  id TEXT PRIMARY KEY,
  kb_id TEXT NOT NULL,
  total INTEGER NOT NULL DEFAULT 0,
  hit_count INTEGER NOT NULL DEFAULT 0,
  hit_rate REAL NOT NULL DEFAULT 0,
  results TEXT DEFAULT '[]',
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_recall_runs_kb ON recall_runs(kb_id);
CREATE TABLE IF NOT EXISTS answer_corrections (
  id TEXT PRIMARY KEY,
  message_id TEXT NOT NULL,
  session_id TEXT,
  kb_id TEXT,
  question TEXT,
  corrected_answer TEXT NOT NULL,
  add_to_kb INTEGER DEFAULT 0,
  chunk_id TEXT,
  created_by TEXT,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_corrections_msg ON answer_corrections(message_id);
CREATE TABLE IF NOT EXISTS api_keys (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  key_prefix TEXT NOT NULL,
  key_hash TEXT NOT NULL UNIQUE,
  scopes TEXT DEFAULT '[]',
  kb_ids TEXT DEFAULT '[]',
  rate_limit INTEGER DEFAULT 60,
  expires_at TEXT,
  enabled INTEGER DEFAULT 1,
  last_used_at TEXT,
  use_count INTEGER DEFAULT 0,
  created_by TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS im_bots (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  provider TEXT NOT NULL,
  kb_ids TEXT DEFAULT '[]',
  credentials_enc TEXT DEFAULT '',
  enabled INTEGER DEFAULT 1,
  rate_limit INTEGER DEFAULT 60,
  greeting TEXT DEFAULT '',
  show_sources INTEGER DEFAULT 1,
  last_event_at TEXT,
  use_count INTEGER DEFAULT 0,
  created_by TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS im_event_dedup (
  event_id TEXT PRIMARY KEY,
  provider TEXT NOT NULL,
  created_at TEXT NOT NULL
);
"""
    )
    # additive columns on legacy tables
    _add_column(conn, "documents", "kb_id", "TEXT")
    _add_column(conn, "documents", "source_id", "TEXT")
    _add_column(conn, "documents", "source_type", "TEXT DEFAULT 'upload'")
    _add_column(conn, "documents", "external_id", "TEXT DEFAULT ''")
    _add_column(conn, "documents", "source_url", "TEXT DEFAULT ''")
    _add_column(conn, "documents", "external_version", "TEXT DEFAULT ''")
    _add_column(conn, "documents", "content_hash", "TEXT DEFAULT ''")
    _add_column(conn, "documents", "last_synced_at", "TEXT")
    _add_column(conn, "users", "token_version", "INTEGER DEFAULT 0")
    _add_column(conn, "documents", "stale", "INTEGER DEFAULT 0")
    _add_column(conn, "query_logs", "message_id", "TEXT DEFAULT ''")
    _add_column(conn, "sessions", "user_id", "TEXT")
    _add_column(conn, "sessions", "kb_ids", "TEXT DEFAULT '[]'")
    _add_column(conn, "query_logs", "user_id", "TEXT")
    _add_column(conn, "query_logs", "kb_ids", "TEXT DEFAULT '[]'")
    _add_column(conn, "query_logs", "insufficient", "INTEGER DEFAULT 0")
    _add_column(conn, "query_logs", "feedback", "INTEGER DEFAULT 0")
    _add_column(conn, "query_logs", "research", "INTEGER DEFAULT 0")
    _add_column(conn, "chunks", "parent_id", "TEXT")
    _add_column(conn, "chunks", "qa_question", "TEXT")
    _add_column(conn, "knowledge_bases", "retrieval_config", "TEXT DEFAULT '{}'")
    _add_column(conn, "documents", "tags", "TEXT DEFAULT '[]'")
    _add_column(conn, "documents", "metadata", "TEXT DEFAULT '{}'")
    _add_column(conn, "knowledge_bases", "fallback_text", "TEXT DEFAULT ''")
    conn.commit()
    _migrate(conn)
    ensure_fts(conn)


initialize()
