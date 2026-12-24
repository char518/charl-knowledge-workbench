"""SQLite / PostgreSQL 方言兼容辅助函数。

让业务查询在 SQLite（单机轻量交付）与 PostgreSQL（多副本 / 多租户 SaaS）
之间保持单一源码，避免把 300+ 处调用点复制成两份。
"""
import re
from typing import Iterable

from . import config


def db_backend() -> str:
    url = (getattr(config, "DATABASE_URL", "") or "").strip().lower()
    if url.startswith("postgresql://") or url.startswith("postgres://"):
        return "postgres"
    return "sqlite"


def is_pg() -> bool:
    return db_backend() == "postgres"


def translate_placeholders(sql: str) -> str:
    """将 SQLite 位置占位符 `?` 转换为 PostgreSQL `%s`（跳过单引号字符串字面量与注释）。"""
    out = []
    in_single = False
    i = 0
    n = len(sql)
    while i < n:
        ch = sql[i]
        if in_single:
            out.append(ch)
            if ch == "'":
                if i + 1 < n and sql[i + 1] == "'":
                    out.append("'")
                    i += 2
                    continue
                in_single = False
            i += 1
            continue
        if ch == "'":
            in_single = True
            out.append(ch)
            i += 1
            continue
        if ch == "-" and i + 1 < n and sql[i + 1] == "-":
            end = sql.find("\n", i)
            if end == -1:
                out.append(sql[i:])
                break
            out.append(sql[i:end + 1])
            i = end + 1
            continue
        if ch == "?":
            out.append("%s")
        else:
            out.append(ch)
        i += 1
    return "".join(out)


def json_int_expr(column: str, path: Iterable[str], backend: str | None = None) -> str:
    """跨方言提取 JSON 嵌套整数值，缺失时返回 0。

    示例：json_int_expr("meta", ("usage", "totalTokens"))
    - SQLite:   COALESCE(json_extract(meta, '$.usage.totalTokens'), 0)
    - Postgres: COALESCE((meta::jsonb #>> '{usage,totalTokens}')::bigint, 0)
    """
    keys = [str(k) for k in path]
    mode = backend or db_backend()
    if mode == "postgres":
        pg_path = ",".join(keys)
        return f"COALESCE(({column}::jsonb #>> '{{{pg_path}}}')::bigint, 0)"
    sq_path = "$." + ".".join(keys)
    return f"COALESCE(json_extract({column}, '{sq_path}'), 0)"


def day_expr(column: str, backend: str | None = None) -> str:
    """跨方言按 YYYY-MM-DD 截取日期表达式。"""
    mode = backend or db_backend()
    if mode == "postgres":
        return f"TO_CHAR(({column})::timestamptz AT TIME ZONE 'UTC', 'YYYY-MM-DD')"
    return f"substr({column}, 1, 10)"


def build_pg_tsquery(terms: Iterable[str]) -> str:
    """将 jieba 分词列表安全地拼装为 PostgreSQL `to_tsquery('simple', ...)` OR 表达式。"""
    cleaned = []
    seen = set()
    for raw in terms:
        t = re.sub(r"[^\w\u4e00-\u9fff]+", "", str(raw or "")).strip().lower()
        if not t or t in seen:
            continue
        seen.add(t)
        cleaned.append(t)
    return " | ".join(cleaned[:32])
