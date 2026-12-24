"""Phase 2/3 单元测试：对象存储、Redis 共享状态、租户 HKDF 密钥派生与请求租户中间件。"""
import io
import pytest
from fastapi import HTTPException

from app import config, ratelimit, redis_store, storage
from app.connectors import crypto


class _FakeRedisPipe:
    def __init__(self, store):
        self.store = store
        self.ops = []

    def incr(self, k):
        self.ops.append(("incr", k))
        return self

    def ttl(self, k):
        self.ops.append(("ttl", k))
        return self

    def execute(self):
        out = []
        for op, k in self.ops:
            if op == "incr":
                self.store.counts[k] = self.store.counts.get(k, 0) + 1
                out.append(self.store.counts[k])
            elif op == "ttl":
                out.append(self.store.ttls.get(k, -1))
        return out


class _FakeRedis:
    def __init__(self):
        self.counts = {}
        self.ttls = {}
        self.kv = {}

    def pipeline(self):
        return _FakeRedisPipe(self)

    def expire(self, k, s):
        self.ttls[k] = s
        return True

    def set(self, k, v, nx=False, ex=None):
        if nx and k in self.kv:
            return False
        self.kv[k] = v
        if ex:
            self.ttls[k] = ex
        return True

    def get(self, k):
        return self.kv.get(k)


def test_local_storage_tenant_key_and_legacy_fallback(tmp_path):
    st = storage.LocalStorage(root=tmp_path)
    key = storage.build_key("policy.pdf", tenant_id="tnt_acme")
    assert key == "tenants/tnt_acme/uploads/policy.pdf"
    st.save_bytes(key, b"hello-tenant")
    assert st.exists(key) is True
    assert st.read_bytes(key) == b"hello-tenant"

    # 路径穿越防护
    with pytest.raises(ValueError):
        st.save_bytes("../../etc/passwd", b"bad")

    # 兼容历史扁平路径
    legacy = tmp_path / "legacy.md"
    legacy.write_bytes(b"old-doc")
    assert st.exists("tenants/tnt_default/uploads/legacy.md") is True
    assert st.read_bytes("tenants/tnt_default/uploads/legacy.md") == b"old-doc"

    assert st.delete(key) is True
    assert st.exists(key) is False


def test_s3_storage_with_mock_client():
    blobs = {}

    class _MockS3:
        def put_object(self, Bucket, Key, Body, **kw):
            blobs[(Bucket, Key)] = Body

        def get_object(self, Bucket, Key):
            return {"Body": io.BytesIO(blobs[(Bucket, Key)])}

        def head_object(self, Bucket, Key):
            if (Bucket, Key) not in blobs:
                raise RuntimeError("404")

        def delete_object(self, Bucket, Key):
            blobs.pop((Bucket, Key), None)

        def generate_presigned_url(self, op, Params, ExpiresIn):
            return f"https://oss.example/{Params['Bucket']}/{Params['Key']}?exp={ExpiresIn}"

    s3 = storage.S3Storage(client=_MockS3())
    s3.bucket = "rag-bucket"
    key = "tenants/tnt_a/uploads/x.pdf"
    s3.save_bytes(key, b"pdf-bytes", content_type="application/pdf")
    assert s3.exists(key) is True
    assert s3.read_bytes(key) == b"pdf-bytes"
    assert "exp=120" in s3.presign_url(key, 120)
    assert s3.delete(key) is True
    assert s3.exists(key) is False


def test_redis_store_rate_limit_dedup_and_cache(monkeypatch):
    fake = _FakeRedis()
    redis_store.set_client_for_test(fake)
    monkeypatch.setattr(config, "RATELIMIT_BACKEND", "redis")
    monkeypatch.setattr(ratelimit, "ENABLED", True)
    try:
        # 限流：前 2 次放行，第 3 次抛 429
        ratelimit.check("u1", 2, 60, "提问")
        ratelimit.check("u1", 2, 60, "提问")
        with pytest.raises(HTTPException) as exc:
            ratelimit.check("u1", 2, 60, "提问")
        assert exc.value.status_code == 429

        # 去重：首次 True，重复 False
        assert redis_store.claim_dedup("evt_1", 60) is True
        assert redis_store.claim_dedup("evt_1", 60) is False

        # 缓存
        assert redis_store.cache_set("feishu_token:k", "tok_123", 300) is True
        assert redis_store.cache_get("feishu_token:k") == "tok_123"
    finally:
        redis_store.set_client_for_test(None)


def test_crypto_per_tenant_hkdf_isolation():
    secret = {"app_secret": "top-secret-value"}
    ct_a = crypto.encrypt_for_tenant(secret, "tnt_alpha")
    assert crypto.decrypt_for_tenant(ct_a, "tnt_alpha") == secret
    # 跨租户解密必须失败返回空字典
    assert crypto.decrypt_for_tenant(ct_a, "tnt_beta") == {}


def test_tenant_middleware_header_propagation_and_sanitization(client):
    r1 = client.get("/api/branding", headers={"X-Tenant-Id": "tnt_acme"})
    assert r1.status_code == 200
    assert r1.headers.get("X-Tenant-Id") == "tnt_acme"

    # 非法字符自动回退默认租户，防止 header 注入
    r2 = client.get("/api/branding", headers={"X-Tenant-Id": "bad;tenant'id"})
    assert r2.status_code == 200
    assert r2.headers.get("X-Tenant-Id") == "tnt_default"
