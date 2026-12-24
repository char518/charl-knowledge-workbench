"""规模化/多 worker 相关回归（R-16/R-17/R-52）。"""
import time

import pytest

from app import config, db, ratelimit
from .conftest import auth_headers


def test_r17_sessions_pagination_and_search(client, admin_token):
    ids = []
    for i in range(3):
        r = client.post("/api/sessions", headers=auth_headers(admin_token), json={"title": f"scale-sess-{i}"})
        ids.append(r.json()["session"]["id"])
    r = client.get("/api/sessions?page=1&pageSize=2", headers=auth_headers(admin_token)).json()
    assert len(r["sessions"]) == 2 and r["hasMore"] is True and r["total"] >= 3
    r2 = client.get("/api/sessions?page=2&pageSize=2", headers=auth_headers(admin_token)).json()
    assert r2["page"] == 2
    rq = client.get("/api/sessions?q=scale-sess-1", headers=auth_headers(admin_token)).json()
    assert any(s["title"] == "scale-sess-1" for s in rq["sessions"])
    for sid in ids:
        client.delete(f"/api/sessions/{sid}", headers=auth_headers(admin_token))


def test_r16_streaming_upload_large_file(client, admin_token):
    body = "# 大文件\n\n" + ("流式落盘上传不应整份进内存。" * 40000)  # ~1.5MB
    raw = body.encode("utf-8")
    r = client.post("/api/documents/upload", headers=auth_headers(admin_token),
                    data={"kb_id": "kb_default", "strategy": "auto"},
                    files=[("files", ("big.md", raw, "text/markdown"))])
    assert r.status_code == 202, r.text
    jid = r.json()["jobIds"][0]
    for _ in range(200):
        job = client.get(f"/api/jobs/{jid}", headers=auth_headers(admin_token)).json()["job"]
        if job["status"] in ("succeeded", "failed", "interrupted"):
            break
        time.sleep(0.05)
    assert job["status"] == "succeeded", job
    doc = db.query_one("SELECT id, size, content_hash FROM documents WHERE id=?", (job["doc_id"],))
    assert doc["size"] == len(raw) and doc["content_hash"]
    # 流式哈希去重仍然生效
    r2 = client.post("/api/documents/upload", headers=auth_headers(admin_token),
                     data={"kb_id": "kb_default", "strategy": "auto"},
                     files=[("files", ("big-copy.md", raw, "text/markdown"))])
    assert r2.status_code == 200 and r2.json()["duplicates"]
    assert not list(config.DATA_DIR.glob("*.upload"))
    client.delete(f"/api/documents/{doc['id']}", headers=auth_headers(admin_token))


@pytest.mark.parametrize("backend", ["memory", "sqlite"])
def test_r52_ratelimit_backends(client, admin_token, monkeypatch, backend):
    monkeypatch.setattr(config, "RATELIMIT_BACKEND", backend)
    monkeypatch.setattr(ratelimit, "ENABLED", True)
    monkeypatch.setattr(ratelimit, "LOGIN_RATE", 1)
    ratelimit.reset()
    try:
        first = client.post("/api/auth/login", json={"username": "admin", "password": "TestAdminPass123!"})
        assert first.status_code == 200
        second = client.post("/api/auth/login", json={"username": "admin", "password": "TestAdminPass123!"})
        assert second.status_code == 429
        if backend == "sqlite":
            assert db.query_one("SELECT count FROM rate_limits WHERE key LIKE 'login:%'")["count"] >= 1
    finally:
        ratelimit.reset()
        monkeypatch.setattr(ratelimit, "ENABLED", False)
        monkeypatch.setattr(config, "RATELIMIT_BACKEND", "sqlite")


def test_r53_scheduler_leader_single_holder():
    from app import jobs
    db.execute("DELETE FROM scheduler_leader")
    assert jobs.acquire_scheduler_leader("w1") is True
    assert jobs.acquire_scheduler_leader("w2") is False  # 心跳新鲜，抢不走
    db.execute("UPDATE scheduler_leader SET heartbeat = ? WHERE id='main'", (time.time() - 120,))
    assert jobs.acquire_scheduler_leader("w2") is True  # 心跳过期可接管
    jobs.release_scheduler_leader("w2")
    assert jobs.acquire_scheduler_leader("w1") is True
    jobs.release_scheduler_leader("w1")
