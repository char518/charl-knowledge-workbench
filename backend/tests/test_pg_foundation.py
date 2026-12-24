"""Phase 1 多租户 + PostgreSQL 底座单元测试（零外部依赖，可在 SQLite 环境下完整验证）。"""
import importlib.util
from pathlib import Path

from app import config, db_dialect, tenant


ROOT = Path(__file__).resolve().parents[2]


def test_translate_placeholders_skips_strings_and_comments():
    sql = "SELECT * FROM docs WHERE name = 'a?b' AND note = 'it''s?' -- comment ?\nAND id = ? AND kb = ?"
    out = db_dialect.translate_placeholders(sql)
    assert out == "SELECT * FROM docs WHERE name = 'a?b' AND note = 'it''s?' -- comment ?\nAND id = %s AND kb = %s"


def test_dialect_expressions_sqlite_and_postgres():
    assert db_dialect.json_int_expr("meta", ("usage", "totalTokens"), backend="sqlite") == (
        "COALESCE(json_extract(meta, '$.usage.totalTokens'), 0)"
    )
    assert db_dialect.json_int_expr("meta", ("usage", "totalTokens"), backend="postgres") == (
        "COALESCE((meta::jsonb #>> '{usage,totalTokens}')::bigint, 0)"
    )
    assert db_dialect.day_expr("created_at", backend="sqlite") == "substr(created_at, 1, 10)"
    assert "TO_CHAR(" in db_dialect.day_expr("created_at", backend="postgres")


def test_build_pg_tsquery_sanitizes_and_dedups():
    q = db_dialect.build_pg_tsquery(["差旅!", "住宿", "差旅", "foo:bar", "  "])
    assert q == "差旅 | 住宿 | foobar"
    assert db_dialect.build_pg_tsquery(["!!!", ""]) == ""


def test_tenant_context_isolation_and_reset():
    assert tenant.current_tenant_id() == tenant.DEFAULT_TENANT_ID
    assert tenant.is_system_scope() is False
    with tenant.tenant_scope("tnt_acme"):
        assert tenant.current_tenant_id() == "tnt_acme"
        with tenant.system_scope():
            assert tenant.is_system_scope() is True
        assert tenant.is_system_scope() is False
        assert tenant.current_tenant_id() == "tnt_acme"
    assert tenant.current_tenant_id() == tenant.DEFAULT_TENANT_ID


def test_postgres_ddl_covers_all_tenant_tables_and_rls():
    ddl_path = ROOT / "backend" / "sql" / "postgres" / "001_init_multi_tenant.sql"
    sql = ddl_path.read_text(encoding="utf-8")
    required = [
        "tenants", "tenant_domains", "tenant_settings",
        "users", "knowledge_bases", "kb_permissions", "auth_audit", "api_keys",
        "data_sources", "documents", "sections", "chunks", "ingest_jobs", "ingest_events",
        "sessions", "messages", "message_feedback", "query_logs",
        "recall_tests", "recall_runs", "answer_corrections",
        "im_bots", "im_event_dedup",
    ]
    for tbl in required:
        assert f"CREATE TABLE IF NOT EXISTS {tbl}" in sql, f"missing table {tbl}"
    assert "ENABLE ROW LEVEL SECURITY" in sql
    assert "FORCE ROW LEVEL SECURITY" in sql
    assert "CREATE POLICY tenant_isolation" in sql
    assert "search_tsv TSVECTOR GENERATED ALWAYS AS" in sql
    assert "USING GIN (search_tsv)" in sql


def test_migrate_script_dry_run_on_temp_sqlite():
    script_path = ROOT / "scripts" / "migrate_sqlite_to_pg.py"
    spec = importlib.util.spec_from_file_location("migrate_sqlite_to_pg", script_path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    info = mod.inspect_sqlite(config.DB_PATH)
    assert "tables" in info
    assert info["tables"]["documents"]["exists"] is True
    assert info["tables"]["chunks"]["exists"] is True
