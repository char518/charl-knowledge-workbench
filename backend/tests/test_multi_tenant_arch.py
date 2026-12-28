"""多租户架构演进回归测试：PG 路由、租户鉴权绑定、对象存储兼容、租户密钥隔离。"""
import tempfile
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app import auth, config, db, db_dialect, storage, tenant
from app.connectors import crypto


def test_db_dialect_translate_placeholders_skips_literals_and_comments():
    sql = "SELECT * FROM docs WHERE name = 'a?b' AND id = ? -- what?\nAND status = ?"
    assert db_dialect.translate_placeholders(sql) == (
        "SELECT * FROM docs WHERE name = 'a?b' AND id = %s -- what?\nAND status = %s"
    )


def test_db_routes_to_db_pg_when_postgres_url_configured(monkeypatch):
    from app import db_pg

    calls = []
    monkeypatch.setattr(config, "DATABASE_URL", "postgresql://user:pass@localhost:5432/rag")
    monkeypatch.setattr(db_pg, "query", lambda sql, params=(): calls.append(("query", sql, params)) or [{"ok": 1}])
    monkeypatch.setattr(db_pg, "query_one", lambda sql, params=(): calls.append(("query_one", sql, params)) or {"ok": 1})
    monkeypatch.setattr(db_pg, "execute", lambda sql, params=(): calls.append(("execute", sql, params)) or 2)

    assert db_dialect.is_pg() is True
    assert db.fts_available() is True
    assert db.query("SELECT 1 WHERE x=?", (1,)) == [{"ok": 1}]
    assert db.query_one("SELECT 1 WHERE x=?", (2,)) == {"ok": 1}
    assert db.execute("UPDATE t SET a=?", (3,)) == (None, 2)
    assert [c[0] for c in calls] == ["query", "query_one", "execute"]


def test_enforce_tenant_binding_blocks_cross_tenant_header():
    req = SimpleNamespace(
        state=SimpleNamespace(tenant_explicit=True, tenant_id="tnt_evil"),
        url=SimpleNamespace(path="/api/documents"),
    )
    with pytest.raises(HTTPException) as exc:
        auth._enforce_tenant_binding(req, "tnt_alice")
    assert exc.value.status_code == 403

    req_same = SimpleNamespace(
        state=SimpleNamespace(tenant_explicit=True, tenant_id="tnt_alice"),
        url=SimpleNamespace(path="/api/documents"),
    )
    assert auth._enforce_tenant_binding(req_same, "tnt_alice") == "tnt_alice"

    req_implicit = SimpleNamespace(
        state=SimpleNamespace(tenant_explicit=False, tenant_id="tnt_default"),
        url=SimpleNamespace(path="/api/documents"),
    )
    assert auth._enforce_tenant_binding(req_implicit, "tnt_bob") == "tnt_bob"
    assert req_implicit.state.tenant_id == "tnt_bob"


def test_local_storage_tenant_key_and_legacy_fallback():
    with tempfile.TemporaryDirectory() as tmp:
        st = storage.LocalStorage(root=Path(tmp))
        with tenant.tenant_scope("tnt_acme"):
            key = storage.build_key("doc_1.txt")
        assert key == "tenants/tnt_acme/uploads/doc_1.txt"
        st.save_bytes(key, b"hello tenant")
        assert st.exists(key) is True
        assert st.read_bytes(key) == b"hello tenant"
        assert st.local_path(key) is not None
        assert st.delete(key) is True
        assert st.exists(key) is False

        # 兼容历史扁平路径 uploads/<doc_id>.<ext>
        legacy_file = Path(tmp) / "doc_legacy.txt"
        legacy_file.write_bytes(b"legacy data")
        assert st.exists("tenants/tnt_default/uploads/doc_legacy.txt") is True
        assert st.read_bytes("tenants/tnt_default/uploads/doc_legacy.txt") == b"legacy data"
        assert st.delete("tenants/tnt_default/uploads/doc_legacy.txt") is True
        assert not legacy_file.exists()


def test_crypto_tenant_isolation_and_legacy_compat(monkeypatch):
    monkeypatch.setattr(config, "APP_SECRET_KEY", "test-master-secret-key-for-hkdf-12345")
    secret = {"api_key": "sk-tenant-secret"}
    with tenant.tenant_scope("tnt_a"):
        enc = crypto.encrypt_credentials(secret)
        assert enc.startswith(crypto.TENANT_PREFIX)
        assert crypto.decrypt_credentials(enc) == secret
    with tenant.tenant_scope("tnt_b"):
        assert crypto.decrypt_credentials(enc) == {}

    # 兼容存量无前缀全局密文
    legacy_raw = crypto._fernet().encrypt(b'{"api_key":"legacy"}').decode("ascii")
    with tenant.tenant_scope("tnt_b"):
        assert crypto.decrypt_credentials(legacy_raw) == {"api_key": "legacy"}


def test_upsert_chunk_fts_pg_updates_tokens_text_without_chunks_fts(monkeypatch):
    executed = []

    class DummyConn:
        def execute(self, sql, params=()):
            executed.append((sql, params))

    monkeypatch.setattr(config, "DATABASE_URL", "postgresql://user:pass@localhost:5432/rag")
    db.upsert_chunk_fts(DummyConn(), "chk_1", "doc_1", "kb_1", "年假 天数", replace=True)
    db.delete_chunk_fts(DummyConn(), "chk_1")
    db.delete_doc_fts(DummyConn(), "doc_1")
    assert executed == [("UPDATE chunks SET tokens_text = ? WHERE id = ?", ("年假 天数", "chk_1"))]


def test_jobs_run_job_restores_tenant_scope(monkeypatch):
    from app import jobs

    seen = []
    monkeypatch.setattr(jobs, "update_job", lambda *a, **kw: None)
    monkeypatch.setattr(jobs, "get_job", lambda jid: {"progress": 10, "status": "running", "stage": "running"})
    jobs._run_job("job_1", lambda jid: seen.append((jid, tenant.current_tenant_id())), tenant_id="tnt_worker")
    assert seen == [("job_1", "tnt_worker")]
    assert tenant.current_tenant_id() == tenant.DEFAULT_TENANT_ID
