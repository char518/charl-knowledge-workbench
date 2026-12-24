"""真实客户交付能力回归（R-44 ~ R-50）。"""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from app import config, db, ingest
from .conftest import auth_headers


def _upload(client, admin_token, kb_id, name, content):
    r = client.post("/api/documents/upload", headers=auth_headers(admin_token),
                    data={"kb_id": kb_id, "strategy": "auto"},
                    files=[("files", (name, content.encode(), "text/markdown"))])
    assert r.status_code in (200, 202), r.text
    body = r.json()
    if not body.get("jobIds"):
        return None, body
    jid = body["jobIds"][0]
    for _ in range(120):
        job = client.get(f"/api/jobs/{jid}", headers=auth_headers(admin_token)).json()["job"]
        if job["status"] in ("succeeded", "failed", "interrupted"):
            break
        time.sleep(0.05)
    assert job["status"] == "succeeded", job
    return job["doc_id"], body


def test_r45_upload_dedup_by_content_hash(client, admin_token):
    content = "# 去重制度\n\n同一内容重复上传不应产生第二份知识。"
    did, _ = _upload(client, admin_token, "kb_default", "dup-a.md", content)
    assert did
    row = db.query_one("SELECT content_hash FROM documents WHERE id=?", (did,))
    assert row["content_hash"]
    did2, body = _upload(client, admin_token, "kb_default", "dup-b.md", content)
    assert did2 is None
    assert body["duplicates"] and body["duplicates"][0]["documentId"] == did
    assert db.query_one("SELECT COUNT(*) AS n FROM documents WHERE name LIKE 'dup-%'")["n"] == 1
    ingest.delete_document(did)


def test_r47_rename_and_move_document(client, admin_token):
    kb = client.post("/api/kbs", headers=auth_headers(admin_token), json={
        "slug": "prod-move", "name": "prod-move", "visibility": "public"}).json()["knowledgeBase"]
    did, _ = _upload(client, admin_token, "kb_default", "move-me.md", "# 移动\n\n跨库移动要同步索引归属。")
    r = client.patch(f"/api/documents/{did}", headers=auth_headers(admin_token),
                     json={"name": "renamed.md", "kb_id": kb["id"]})
    assert r.status_code == 200, r.text
    doc = r.json()["document"]
    assert doc["name"] == "renamed.md" and doc["kb_id"] == kb["id"]
    fts = db.query_one("SELECT kb_id FROM chunks_fts WHERE doc_id=?", (did,))
    assert fts["kb_id"] == kb["id"]
    bad = client.patch(f"/api/documents/{did}", headers=auth_headers(admin_token), json={"name": "renamed.pdf"})
    assert bad.status_code == 400
    client.delete(f"/api/documents/{did}", headers=auth_headers(admin_token))
    client.delete(f"/api/kbs/{kb['id']}", headers=auth_headers(admin_token))


def test_r46_legacy_xls_parsed(tmp_path):
    import xlwt
    wb = xlwt.Workbook()
    ws = wb.add_sheet("标准")
    ws.write(0, 0, "城市")
    ws.write(0, 1, "标准")
    ws.write(1, 0, "一线")
    ws.write(1, 1, 550)
    p = tmp_path / "legacy.xls"
    wb.save(str(p))
    parsed = ingest.parse_file(p, "xls")
    assert "550" in parsed["text"] and parsed["tables"] >= 1


def test_r46_legacy_doc_clear_error(tmp_path):
    p = tmp_path / "legacy.doc"
    p.write_bytes(b"this is not a real OLE doc file")
    with pytest.raises(ValueError) as ei:
        ingest.parse_file(p, "doc")
    assert ".docx" in str(ei.value)


def test_r44_readiness_endpoint(client, admin_token):
    r = client.get("/api/admin/readiness", headers=auth_headers(admin_token))
    assert r.status_code == 200
    rep = r.json()
    ids = {c["id"] for c in rep["checks"]}
    assert {"llm", "embedding", "vector", "fts", "data", "cors", "retention"} <= ids
    assert rep["ready"] is False  # 测试环境无 LLM / hash 向量
    emb = next(c for c in rep["checks"] if c["id"] == "embedding")
    assert emb["status"] == "fail" and emb["fix"]
    member = client.post("/api/users", headers=auth_headers(admin_token), json={
        "username": "prod-member", "display_name": "m", "password": "MemberPass123!", "role": "member"})
    mt = client.post("/api/auth/login", json={"username": "prod-member", "password": "MemberPass123!"}).json()["token"]
    assert client.get("/api/admin/readiness", headers=auth_headers(mt)).status_code == 403
    client.delete(f"/api/users/{member.json()['user']['id']}", headers=auth_headers(admin_token))


def test_r49_logs_export_and_purge(client, admin_token):
    did, _ = _upload(client, admin_token, "kb_default", "log-src.md", "# 日志\n\n导出与保留期清理。")
    client.post("/api/chat", headers=auth_headers(admin_token), json={"message": "导出与保留期清理？", "kbIds": ["kb_default"]})
    r = client.get("/api/logs/export?limit=10", headers=auth_headers(admin_token))
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/csv")
    assert "问题" in r.text and "导出与保留期清理" in r.text
    old = db.now_iso()
    db.execute("INSERT INTO query_logs (id, session_id, question, answer, mode, latency_ms, top_score, source_count, created_at) VALUES (?,?,?,?,?,?,?,?,?)",
               ("log_old", None, "old", "old", "hybrid", 1, 0, 0, "2020-01-01T00:00:00.000Z"))
    pr = client.post("/api/admin/purge-logs?days=30", headers=auth_headers(admin_token))
    assert pr.status_code == 200 and pr.json()["purged"] >= 1
    assert db.query_one("SELECT id FROM query_logs WHERE id='log_old'") is None
    ingest.delete_document(did)


def test_r50_metrics_and_health_checks(client, admin_token):
    m = client.get("/api/metrics")
    assert m.status_code == 200 and "rag_documents" in m.text and "rag_requests_total" in m.text
    h = client.get("/api/health").json()
    assert {c["id"] for c in h["checks"]} >= {"db", "fts", "vector", "embedding", "uploads"}


def test_r48_memory_turns_config(monkeypatch):
    from app import agent
    monkeypatch.setattr(config, "MEMORY_TURNS", 2)
    sid = agent.create_session("mem-turns")
    for i in range(5):
        db.execute("INSERT INTO messages (id, session_id, role, content, meta, created_at) VALUES (?,?,?,?,?,?)",
                   (f"m{i}", sid, "user", f"q{i}", "{}", db.now_iso()))
    hist = agent.memory_context(sid)
    assert len(hist) == 2
    db.execute("DELETE FROM sessions WHERE id=?", (sid,))


def test_r48_restore_script_roundtrip(tmp_path):
    backup = tmp_path / "bk"
    backup.mkdir()
    import sqlite3
    src = sqlite3.connect(str(config.DB_PATH))
    dst = sqlite3.connect(str(backup / "rag.db"))
    with dst:
        src.backup(dst)
    dst.close()
    src.close()
    import tarfile
    with tarfile.open(backup / "uploads.tar.gz", "w:gz") as tar:
        tar.add(config.UPLOAD_DIR, arcname="uploads")
    target = tmp_path / "restored-data"
    env = dict(os.environ, DATA_DIR=str(target), DB_PATH=str(target / "rag.db"))
    script = Path(__file__).resolve().parents[2] / "scripts" / "restore.py"
    r = subprocess.run([sys.executable, str(script), str(backup), "--force"], env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert (target / "rag.db").exists()
    assert (target / "uploads").exists()


def test_r28_no_fake_pages_for_pageless_formats(tmp_path):
    md = ingest.ingest_buffer("r28.md", "# 无页\n\nmarkdown 没有页概念。".encode(), kb="default")
    row = db.query_one("SELECT page_count FROM documents WHERE id=?", (md["id"],))
    assert row["page_count"] == 0
    pages = {r["page"] for r in db.query("SELECT page FROM chunks WHERE doc_id=?", (md["id"],))}
    assert pages == {0}
    ingest.delete_document(md["id"])
    csv = ingest.ingest_buffer("r28.csv", "a,b\n1,2\n".encode(), kb="default")
    assert db.query_one("SELECT page_count FROM documents WHERE id=?", (csv["id"],))["page_count"] == 0
    ingest.delete_document(csv["id"])
    import pymupdf
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), "pdf has real pages " * 10)
    p = tmp_path / "r28.pdf"
    doc.save(str(p))
    doc.close()
    pdf = ingest.ingest_buffer("r28.pdf", p.read_bytes(), kb="default")
    assert db.query_one("SELECT page_count FROM documents WHERE id=?", (pdf["id"],))["page_count"] == 1
    assert {r["page"] for r in db.query("SELECT page FROM chunks WHERE doc_id=?", (pdf["id"],))} == {1}
    ingest.delete_document(pdf["id"])
