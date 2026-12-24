"""飞书 / 钉钉 IM 机器人 + Web 体验接口（标签列表 / 文档批量操作 / 看板 KPI）测试。"""
import base64
import hashlib
import hmac
import json
import time

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from app import ingest
from app.im import adapters
from .conftest import auth_headers


def _feishu_encrypt(payload: dict, encrypt_key: str) -> str:
    key = hashlib.sha256(encrypt_key.encode("utf-8")).digest()
    iv = b"0123456789abcdef"
    raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    pad = 16 - (len(raw) % 16)
    padded = raw + bytes([pad] * pad)
    enc = Cipher(algorithms.AES(key), modes.CBC(iv)).encryptor()
    ct = enc.update(padded) + enc.finalize()
    return base64.b64encode(iv + ct).decode("ascii")


def _dingtalk_sign(ts: str, secret: str) -> str:
    msg = f"{ts}\n{secret}".encode("utf-8")
    return base64.b64encode(hmac.new(secret.encode("utf-8"), msg, hashlib.sha256).digest()).decode("utf-8")


def test_im_bot_crud_masking_and_simulator(client, admin_token):
    doc = ingest.ingest_buffer("im-test.md", "# 报销规范\n\n员工差旅津贴每天 180 元。".encode(), kb="default", strategy="structure")
    try:
        r = client.post("/api/admin/im-bots", headers=auth_headers(admin_token), json={
            "name": "飞书测试助手",
            "provider": "feishu",
            "credentials": {
                "app_id": "cli_demo123",
                "app_secret": "sec_very_secret_9876",
                "verification_token": "tok_verify_4321",
            },
            "showSources": True,
        })
        assert r.status_code == 200, r.text
        bot = r.json()["bot"]
        bid = bot["id"]
        assert bot["credentials_masked"]["app_id"] == "cli_demo123"
        assert "sec_very_secret_9876" not in json.dumps(bot)
        assert bot["credentials_masked"]["app_secret"] == "****9876"

        # 模拟器预览
        tr = client.post(f"/api/admin/im-bots/{bid}/test", headers=auth_headers(admin_token), json={"message": "差旅津贴多少"})
        assert tr.status_code == 200, tr.text
        data = tr.json()
        assert data["provider"] == "feishu"
        assert "elements" in data["payload"] and data["payload"]["header"]["title"]["content"] == "飞书测试助手"

        # 删除后回调返回 404
        assert client.delete(f"/api/admin/im-bots/{bid}", headers=auth_headers(admin_token)).status_code == 200
        assert client.post(f"/api/im/feishu/{bid}/webhook", json={"type": "url_verification", "challenge": "c"}).status_code == 404
    finally:
        ingest.delete_document(doc["id"])


def test_feishu_webhook_challenge_encrypt_and_dedup(client, admin_token, monkeypatch):
    sent = []

    async def fake_reply(msg_id, card, creds):
        sent.append((msg_id, card))
        return True

    monkeypatch.setattr(adapters, "feishu_reply_card", fake_reply)

    created = client.post("/api/admin/im-bots", headers=auth_headers(admin_token), json={
        "name": "飞书加密机器人",
        "provider": "feishu",
        "credentials": {
            "app_id": "cli_enc",
            "app_secret": "sec_enc",
            "verification_token": "vtok_abc",
            "encrypt_key": "enc_key_demo",
        },
    }).json()["bot"]
    bid = created["id"]
    try:
        # Token 错误 -> 401
        r_bad = client.post(f"/api/im/feishu/{bid}/webhook", json={"type": "url_verification", "challenge": "x", "token": "wrong"})
        assert r_bad.status_code == 401

        # 加密 challenge 握手
        enc_challenge = _feishu_encrypt({"type": "url_verification", "challenge": "chal_ok", "token": "vtok_abc"}, "enc_key_demo")
        r_ch = client.post(f"/api/im/feishu/{bid}/webhook", json={"encrypt": enc_challenge})
        assert r_ch.status_code == 200 and r_ch.json() == {"challenge": "chal_ok"}

        # 正常消息 + 重复投递去重
        event_payload = {
            "header": {"event_id": "evt_feishu_001", "event_type": "im.message.receive_v1", "token": "vtok_abc"},
            "event": {
                "sender": {"sender_id": {"open_id": "ou_test"}},
                "message": {"message_id": "om_1", "chat_id": "oc_1", "message_type": "text", "content": json.dumps({"text": "@_user_1 帮助"})},
            },
        }
        enc_evt = _feishu_encrypt(event_payload, "enc_key_demo")
        r1 = client.post(f"/api/im/feishu/{bid}/webhook", json={"encrypt": enc_evt})
        assert r1.status_code == 200 and r1.json().get("accepted") is True
        assert len(sent) == 1 and sent[0][0] == "om_1"

        r2 = client.post(f"/api/im/feishu/{bid}/webhook", json={"encrypt": enc_evt})
        assert r2.status_code == 200 and r2.json().get("duplicate") is True
        assert len(sent) == 1
    finally:
        client.delete(f"/api/admin/im-bots/{bid}", headers=auth_headers(admin_token))


def test_dingtalk_webhook_signature_and_dedup(client, admin_token):
    secret = "dt_secret_xyz"
    created = client.post("/api/admin/im-bots", headers=auth_headers(admin_token), json={
        "name": "钉钉制度机器人",
        "provider": "dingtalk",
        "credentials": {"app_secret": secret},
    }).json()["bot"]
    bid = created["id"]
    try:
        payload = {"msgId": "dt_msg_001", "msgtype": "text", "senderStaffId": "u1", "text": {"content": "帮助"}}
        # 签名缺失/错误 -> 401
        assert client.post(f"/api/im/dingtalk/{bid}/webhook", json=payload).status_code == 401
        # 过期时间戳 -> 401
        old_ts = str(int((time.time() - 7200) * 1000))
        assert client.post(
            f"/api/im/dingtalk/{bid}/webhook",
            headers={"timestamp": old_ts, "sign": _dingtalk_sign(old_ts, secret)},
            json=payload,
        ).status_code == 401

        # 正确签名 -> 返回 Markdown 回复
        ts = str(int(time.time() * 1000))
        r1 = client.post(
            f"/api/im/dingtalk/{bid}/webhook",
            headers={"timestamp": ts, "sign": _dingtalk_sign(ts, secret)},
            json=payload,
        )
        assert r1.status_code == 200 and r1.json()["msgtype"] == "markdown"

        # 重复 msgId 去重
        r2 = client.post(
            f"/api/im/dingtalk/{bid}/webhook",
            headers={"timestamp": ts, "sign": _dingtalk_sign(ts, secret)},
            json=payload,
        )
        assert r2.status_code == 200 and r2.json().get("duplicate") is True
    finally:
        client.delete(f"/api/admin/im-bots/{bid}", headers=auth_headers(admin_token))


def test_kb_tags_batch_docs_and_dashboard_ops(client, admin_token):
    d1 = ingest.ingest_buffer("batch-a.md", "# A\n\n批量测试文档 A 内容。".encode(), kb="default", strategy="structure")
    d2 = ingest.ingest_buffer("batch-b.md", "# B\n\n批量测试文档 B 内容。".encode(), kb="default", strategy="structure")
    try:
        # 批量追加标签
        rb = client.post("/api/documents/batch", headers=auth_headers(admin_token), json={
            "ids": [d1["id"], d2["id"]], "action": "add_tags", "tags": ["财务", "2026"],
        })
        assert rb.status_code == 200 and rb.json()["affected"] == 2

        # 标签列表接口
        rt = client.get("/api/kbs/tags", headers=auth_headers(admin_token))
        assert rt.status_code == 200
        tags = {t["tag"]: t["count"] for t in rt.json()["tags"]}
        assert tags.get("财务", 0) >= 2 and tags.get("2026", 0) >= 2

        # 看板 ops KPI 字段
        rs = client.get("/api/stats", headers=auth_headers(admin_token))
        assert rs.status_code == 200
        ops = rs.json()["ops"]
        for k in ("queries7d", "insufficientRate7d", "pendingBadFeedback", "failedDocs", "staleDocs", "sourcesFailed"):
            assert k in ops
    finally:
        # 批量删除
        rd = client.post("/api/documents/batch", headers=auth_headers(admin_token), json={
            "ids": [d1["id"], d2["id"]], "action": "delete",
        })
        assert rd.status_code == 200 and rd.json()["affected"] == 2


def test_feishu_card_feedback_callback(client, admin_token, monkeypatch):
    from app import db
    captured = []

    async def fake_reply(msg_id, card, creds):
        captured.append(card)
        return True

    monkeypatch.setattr(adapters, "feishu_reply_card", fake_reply)
    bot = client.post("/api/admin/im-bots", headers=auth_headers(admin_token), json={
        "name": "飞书反馈机器人", "provider": "feishu",
        "credentials": {"app_id": "cli_fb", "app_secret": "sec_fb", "verification_token": "tok_fb"},
    }).json()["bot"]
    bid = bot["id"]
    doc = ingest.ingest_buffer("feishu-fb.md", "# 年假\n\n员工入职满一年享有 5 天年假。".encode(), kb="default", strategy="structure")
    try:
        ev = {
            "header": {"event_id": "evt_fb_1", "event_type": "im.message.receive_v1", "token": "tok_fb"},
            "event": {
                "sender": {"sender_id": {"open_id": "ou_fb"}},
                "message": {"message_id": "om_fb_1", "chat_id": "oc_1", "message_type": "text",
                            "content": json.dumps({"text": "年假几天"})},
            },
        }
        assert client.post(f"/api/im/feishu/{bid}/webhook", json=ev).status_code == 200
        assert len(captured) == 1
        action_block = next((e for e in captured[0]["elements"] if e.get("tag") == "action"), None)
        assert action_block is not None
        log_id = action_block["actions"][0]["value"]["logId"]

        # 触发点赞回调
        cb = {
            "header": {"event_type": "card.action.trigger", "token": "tok_fb"},
            "event": {"action": {"value": {"action": "feedback", "logId": log_id, "rating": -1}}},
        }
        r_cb = client.post(f"/api/im/feishu/{bid}/webhook", json=cb)
        assert r_cb.status_code == 200 and r_cb.json()["toast"]["type"] == "success"
        row = db.query_one("SELECT feedback FROM query_logs WHERE id = ?", (log_id,))
        assert row["feedback"] == -1
    finally:
        ingest.delete_document(doc["id"])
        client.delete(f"/api/admin/im-bots/{bid}", headers=auth_headers(admin_token))


def test_branding_api_and_open_stream_chat(client, admin_token):
    # 公开读取默认品牌
    r0 = client.get("/api/branding")
    assert r0.status_code == 200 and "primaryColor" in r0.json()["branding"]
    # 非法色值 400
    assert client.put("/api/admin/branding", headers=auth_headers(admin_token), json={"primaryColor": "red"}).status_code == 400
    # 更新并校验持久化
    r1 = client.put("/api/admin/branding", headers=auth_headers(admin_token), json={
        "name": "星河知识库", "mark": "XH", "primaryColor": "#0d9488",
    })
    assert r1.status_code == 200 and r1.json()["branding"]["name"] == "星河知识库"
    assert client.get("/api/branding").json()["branding"]["primaryColor"] == "#0d9488"
    # 恢复默认
    client.put("/api/admin/branding", headers=auth_headers(admin_token), json={
        "name": "charl 的知识工作台", "mark": "CK", "primaryColor": "#4f5ae8",
    })

    # 开放 API 流式问答 /api/v1/chat/stream
    key = client.post("/api/admin/api-keys", headers=auth_headers(admin_token), json={
        "name": "流式测试Key", "scopes": ["chat"],
    }).json()
    doc = ingest.ingest_buffer("stream-api.md", "# 班车\n\n早班车 8:15 从东门出发。".encode(), kb="default", strategy="structure")
    try:
        with client.stream("POST", "/api/v1/chat/stream",
                           headers={"Authorization": f"Bearer {key['secret']}"},
                           json={"message": "早班车几点出发"}) as resp:
            assert resp.status_code == 200
            body = "".join(resp.iter_text())
        assert "event: sources" in body
        assert "event: delta" in body
        assert "event: done" in body
    finally:
        ingest.delete_document(doc["id"])
        client.delete(f"/api/admin/api-keys/{key['key']['id']}", headers=auth_headers(admin_token))

