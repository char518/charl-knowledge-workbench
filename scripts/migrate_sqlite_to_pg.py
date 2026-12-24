#!/usr/bin/env python3
"""幂等 ETL：将存量 SQLite 数据迁移到 PostgreSQL 16 + RLS 多租户库。

用法：
  # 仅盘点行数与完整性校验（不连接 PG）
  python scripts/migrate_sqlite_to_pg.py --sqlite backend/data/rag.db --dry-run

  # 执行迁移（需先运行 backend/sql/postgres/001_init_multi_tenant.sql 并安装 psycopg）
  python scripts/migrate_sqlite_to_pg.py \
    --sqlite backend/data/rag.db \
    --pg "postgresql://user:pass@127.0.0.1:5432/rag" \
    --tenant-id tnt_default
"""
import argparse
import json
import sqlite3
import sys
from pathlib import Path

# 按外键拓扑顺序迁移
TABLES_ORDER = [
    "users",
    "knowledge_bases",
    "kb_permissions",
    "auth_audit",
    "api_keys",
    "data_sources",
    "documents",
    "sections",
    "chunks",
    "ingest_jobs",
    "ingest_events",
    "sessions",
    "messages",
    "message_feedback",
    "query_logs",
    "recall_tests",
    "recall_runs",
    "answer_corrections",
    "im_bots",
]

JSON_COLUMNS = {
    "knowledge_bases": {"sample_questions", "retrieval_config"},
    "api_keys": {"scopes", "kb_ids"},
    "data_sources": {"config_json"},
    "documents": {"tags", "metadata", "meta"},
    "chunks": {"keywords"},
    "sessions": {"kb_ids"},
    "messages": {"meta"},
    "query_logs": {"kb_ids"},
    "recall_tests": {"expected_terms"},
    "recall_runs": {"results"},
    "im_bots": {"kb_ids"},
}


def _existing_tables(sq: sqlite3.Connection) -> set[str]:
    return {r[0] for r in sq.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}


def _table_columns(sq: sqlite3.Connection, table: str) -> list[str]:
    return [r[1] for r in sq.execute(f"PRAGMA table_info({table})").fetchall()]


def _load_fts_tokens(sq: sqlite3.Connection, existing: set[str]) -> dict[str, str]:
    if "chunks_fts" not in existing:
        return {}
    try:
        rows = sq.execute("SELECT chunk_id, tokens_text FROM chunks_fts").fetchall()
        return {str(r[0]): str(r[1] or "") for r in rows}
    except Exception:
        return {}


def _coerce_json(val):
    if val is None or val == "":
        return "{}"
    if isinstance(val, (dict, list)):
        return json.dumps(val, ensure_ascii=False)
    try:
        json.loads(val)
        return val
    except Exception:
        return json.dumps(val, ensure_ascii=False)


def inspect_sqlite(sqlite_path: Path) -> dict:
    sq = sqlite3.connect(str(sqlite_path))
    sq.row_factory = sqlite3.Row
    try:
        existing = _existing_tables(sq)
        summary = {}
        for t in TABLES_ORDER:
            if t not in existing:
                summary[t] = {"exists": False, "rows": 0}
                continue
            n = sq.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
            summary[t] = {"exists": True, "rows": int(n)}
        fts_rows = 0
        if "chunks_fts" in existing:
            try:
                fts_rows = int(sq.execute("SELECT COUNT(*) FROM chunks_fts").fetchone()[0])
            except Exception:
                fts_rows = -1
        return {"tables": summary, "chunks_fts_rows": fts_rows}
    finally:
        sq.close()


def migrate(sqlite_path: Path, pg_url: str, tenant_id: str, dry_run: bool = False) -> dict:
    if dry_run:
        info = inspect_sqlite(sqlite_path)
        print(json.dumps({"dryRun": True, "tenantId": tenant_id, **info}, ensure_ascii=False, indent=2))
        return info

    try:
        import psycopg
    except ImportError as exc:
        raise SystemExit("缺少 psycopg，请先执行：pip install -r backend/requirements-saas.txt") from exc

    sq = sqlite3.connect(str(sqlite_path))
    sq.row_factory = sqlite3.Row
    existing = _existing_tables(sq)
    fts_map = _load_fts_tokens(sq, existing)
    report = {}

    with psycopg.connect(pg_url, autocommit=False) as pg:
        pg.execute("SELECT set_config('app.current_tenant_id', %s, true)", (tenant_id,))
        pg.execute(
            "INSERT INTO tenants (id, slug, name, status, plan) VALUES (%s, %s, %s, 'active', 'enterprise') "
            "ON CONFLICT (id) DO NOTHING",
            (tenant_id, tenant_id.replace("tnt_", ""), "Migrated Tenant"),
        )
        for table in TABLES_ORDER:
            if table not in existing:
                report[table] = {"sqlite": 0, "pg": 0, "skipped": True}
                continue
            cols = _table_columns(sq, table)
            target_cols = ["tenant_id", *cols]
            if table == "chunks" and "tokens_text" not in target_cols:
                target_cols.append("tokens_text")
            json_cols = JSON_COLUMNS.get(table, set())
            rows = sq.execute(f"SELECT * FROM {table}").fetchall()
            placeholders = ",".join("%s" for _ in target_cols)
            col_sql = ",".join(target_cols)
            sql = f"INSERT INTO {table} ({col_sql}) VALUES ({placeholders}) ON CONFLICT DO NOTHING"

            batch = []
            for r in rows:
                vals = [tenant_id]
                for c in cols:
                    v = r[c]
                    if c in json_cols:
                        v = _coerce_json(v)
                    vals.append(v)
                if table == "chunks" and "tokens_text" not in cols:
                    vals.append(fts_map.get(str(r["id"]), ""))
                batch.append(tuple(vals))

            if batch:
                with pg.cursor() as cur:
                    cur.executemany(sql, batch)
            pg_count = pg.execute(f"SELECT COUNT(*) FROM {table} WHERE tenant_id = %s", (tenant_id,)).fetchone()[0]
            report[table] = {"sqlite": len(rows), "pg": int(pg_count)}
            print(f"[{table}] sqlite={len(rows)} pg={pg_count}")
        pg.commit()
    sq.close()
    return report


def main():
    p = argparse.ArgumentParser(description="Migrate SQLite rag.db to multi-tenant PostgreSQL 16")
    p.add_argument("--sqlite", required=True, help="SQLite 数据库文件路径")
    p.add_argument("--pg", default="", help="PostgreSQL 连接串 postgresql://...")
    p.add_argument("--tenant-id", default="tnt_default", help="目标租户 ID")
    p.add_argument("--dry-run", action="store_true", help="仅盘点 SQLite 数据量，不写入 PG")
    args = p.parse_args()
    sqlite_path = Path(args.sqlite).resolve()
    if not sqlite_path.exists():
        print(f"SQLite 文件不存在: {sqlite_path}", file=sys.stderr)
        sys.exit(1)
    if not args.dry_run and not args.pg:
        print("非 dry-run 模式必须指定 --pg", file=sys.stderr)
        sys.exit(1)
    migrate(sqlite_path, args.pg, args.tenant_id, dry_run=args.dry_run)


if __name__ == "__main__":
    main()
