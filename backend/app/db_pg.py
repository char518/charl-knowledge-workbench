"""PostgreSQL 16 + RLS 连接池适配层（配合 DATABASE_URL=postgresql://... 使用）。

依赖 `psycopg[binary,pool]`（见 backend/requirements-saas.txt）。
默认 SQLite 单机模式下不会被导入，零额外运行时开销。
"""
import json
import logging
import threading
from contextlib import contextmanager
from typing import Any, Iterable, Optional

from . import config, db_dialect, tenant

logger = logging.getLogger("ragagent.db_pg")

_pool = None
_pool_lock = threading.Lock()


def _get_pool():
    global _pool
    if _pool is not None:
        return _pool
    with _pool_lock:
        if _pool is not None:
            return _pool
        try:
            from psycopg.rows import dict_row
            from psycopg_pool import ConnectionPool
        except ImportError as exc:
            raise RuntimeError(
                "DATABASE_URL 指向 PostgreSQL，但未安装 psycopg / psycopg_pool。"
                "请执行：pip install -r backend/requirements-saas.txt"
            ) from exc
        min_size = int(getattr(config, "PG_POOL_MIN", 2))
        max_size = int(getattr(config, "PG_POOL_MAX", 16))
        _pool = ConnectionPool(
            conninfo=config.DATABASE_URL,
            min_size=min_size,
            max_size=max_size,
            kwargs={"row_factory": dict_row, "autocommit": False},
        )
        logger.info("PostgreSQL pool ready (min=%d, max=%d)", min_size, max_size)
        return _pool


def _apply_tenant_guc(conn, tenant_id: Optional[str] = None):
    """在当前事务内设置 RLS 租户变量（is_local=true，归还连接池后自动失效防串租户）。"""
    if tenant.is_system_scope() and tenant_id is None:
        conn.execute("SELECT set_config('app.current_tenant_id', '', true)")
        return
    tid = tenant_id or tenant.current_tenant_id()
    conn.execute("SELECT set_config('app.current_tenant_id', %s, true)", (tid,))


@contextmanager
def transaction(tenant_id: Optional[str] = None):
    pool = _get_pool()
    with pool.connection() as conn:
        _apply_tenant_guc(conn, tenant_id)
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise


def query(sql: str, params: Iterable[Any] = (), tenant_id: Optional[str] = None) -> list[dict]:
    pg_sql = db_dialect.translate_placeholders(sql)
    with transaction(tenant_id) as conn:
        return list(conn.execute(pg_sql, tuple(params)).fetchall())


def query_one(sql: str, params: Iterable[Any] = (), tenant_id: Optional[str] = None) -> Optional[dict]:
    pg_sql = db_dialect.translate_placeholders(sql)
    with transaction(tenant_id) as conn:
        return conn.execute(pg_sql, tuple(params)).fetchone()


def execute(sql: str, params: Iterable[Any] = (), tenant_id: Optional[str] = None) -> int:
    pg_sql = db_dialect.translate_placeholders(sql)
    with transaction(tenant_id) as conn:
        cur = conn.execute(pg_sql, tuple(params))
        return cur.rowcount or 0


def executemany(sql: str, seq_params: Iterable[Iterable[Any]], tenant_id: Optional[str] = None):
    pg_sql = db_dialect.translate_placeholders(sql)
    with transaction(tenant_id) as conn:
        with conn.cursor() as cur:
            cur.executemany(pg_sql, list(seq_params))


def search_tsv(terms: Iterable[str], limit: int = 40, kb_ids: Optional[list[str]] = None,
               doc_ids: Optional[list[str]] = None, tags: Optional[list[str]] = None,
               tenant_id: Optional[str] = None) -> list[tuple[str, float]]:
    """使用 PostgreSQL 内置 `tsvector` + GIN 索引检索 jieba 分词文本，替代 SQLite FTS5。"""
    tsq = db_dialect.build_pg_tsquery(terms)
    if not tsq:
        return []
    where = ["c.enabled = 1", "d.status = 'ready'", "c.search_tsv @@ to_tsquery('simple', %s)"]
    params: list[Any] = [tsq, tsq]
    if kb_ids:
        ph = ",".join("%s" for _ in kb_ids)
        where.append(f"d.kb_id IN ({ph})")
        params.extend(kb_ids)
    if doc_ids:
        ph = ",".join("%s" for _ in doc_ids)
        where.append(f"c.doc_id IN ({ph})")
        params.extend(doc_ids)
    for tag in (tags or []):
        where.append("d.tags @> %s::jsonb")
        params.append(json.dumps([str(tag)], ensure_ascii=False))
    params.append(int(limit))
    sql = (
        "SELECT c.id AS chunk_id, ts_rank_cd(c.search_tsv, to_tsquery('simple', %s)) AS rank "
        "FROM chunks c JOIN documents d ON d.id = c.doc_id "
        "WHERE " + " AND ".join(where) + " ORDER BY rank DESC LIMIT %s"
    )
    with transaction(tenant_id) as conn:
        rows = conn.execute(sql, tuple(params)).fetchall()
    return [(r["chunk_id"], float(r["rank"])) for r in rows]


def close_pool():
    global _pool
    if _pool is not None:
        _pool.close()
        _pool = None
