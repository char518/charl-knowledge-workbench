"""IM 渠道适配器（飞书 / 钉钉）。

包含：
- 飞书：AES-256-CBC 事件解密、verification_token 校验、消息解析、Interactive Card 构建与回复 API
- 钉钉：HMAC-SHA256 签名校验（含防重放时间戳）、消息解析、Markdown 回复构建与 sessionWebhook 发送
"""
import base64
import hashlib
import hmac
import json
import logging
import re
import time
from typing import Optional

import httpx

logger = logging.getLogger("ragagent.im")

# ---------- 公共工具 ----------

def _clean_text(text: str) -> str:
    """移除 @机器人 占位符并压缩首尾空白。"""
    s = re.sub(r"@_user_\d+", "", text or "")
    s = re.sub(r"@\S+", "", s, count=1) if s.strip().startswith("@") else s
    return s.strip()


def format_sources_markdown(sources: list[dict], max_items: int = 5) -> str:
    """将命中的知识来源格式化为紧凑的 Markdown 引用列表。"""
    if not sources:
        return ""
    lines = ["**参考来源**"]
    for s in sources[:max_items]:
        n = s.get("n")
        name = s.get("docName") or "未知文档"
        meta = []
        if s.get("kbName"):
            meta.append(str(s["kbName"]))
        if s.get("page"):
            meta.append(f"p.{s['page']}")
        if s.get("section"):
            meta.append(str(s["section"]))
        suffix = f"（{' · '.join(meta)}）" if meta else ""
        url = s.get("sourceUrl") or ""
        if url:
            lines.append(f"- [{n}] [{name}]({url}){suffix}")
        else:
            lines.append(f"- [{n}] {name}{suffix}")
    return "\n".join(lines)


# ---------- 飞书（Feishu / Lark） ----------

def feishu_decrypt(encrypt_b64: str, encrypt_key: str) -> dict:
    """按飞书开放平台规范用 AES-256-CBC 解密事件体。"""
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

    key = hashlib.sha256(encrypt_key.encode("utf-8")).digest()
    raw = base64.b64decode(encrypt_b64)
    iv, ct = raw[:16], raw[16:]
    cipher = Cipher(algorithms.AES(key), modes.CBC(iv))
    decryptor = cipher.decryptor()
    padded = decryptor.update(ct) + decryptor.finalize()
    pad_len = padded[-1]
    if not (1 <= pad_len <= 16):
        raise ValueError("invalid PKCS7 padding")
    plaintext = padded[:-pad_len].decode("utf-8")
    return json.loads(plaintext)


def feishu_verify_token(payload: dict, expected_token: str) -> bool:
    if not expected_token:
        return True
    actual = (
        (payload.get("header") or {}).get("token")
        or payload.get("token")
        or ""
    )
    return hmac.compare_digest(str(actual), str(expected_token))


def feishu_extract_event(payload: dict) -> dict:
    """从飞书事件回调中提取标准化消息字段。"""
    header = payload.get("header") or {}
    event_type = header.get("event_type") or ""
    event_id = header.get("event_id") or payload.get("uuid") or ""
    if event_type != "im.message.receive_v1":
        return {"kind": "ignore", "event_id": event_id, "event_type": event_type}

    event = payload.get("event") or {}
    msg = event.get("message") or {}
    msg_type = msg.get("message_type") or ""
    msg_id = msg.get("message_id") or ""
    chat_id = msg.get("chat_id") or ""
    sender_id = (((event.get("sender") or {}).get("sender_id")) or {}).get("open_id") or "unknown"

    if msg_type != "text":
        return {"kind": "unsupported", "event_id": event_id, "message_id": msg_id, "sender_id": sender_id}

    try:
        content = json.loads(msg.get("content") or "{}")
        raw_text = content.get("text") or ""
    except Exception:
        raw_text = ""

    return {
        "kind": "message",
        "event_id": event_id,
        "message_id": msg_id,
        "chat_id": chat_id,
        "sender_id": sender_id,
        "text": _clean_text(raw_text),
    }


def feishu_build_card(answer: str, sources: list[dict], show_sources: bool = True,
                      title: str = "知识库助手", insufficient: bool = False,
                      log_id: str = "") -> dict:
    """构建飞书互动卡片（Interactive Card JSON），可选附带赞/踩反馈按钮。"""
    elements = [
        {"tag": "markdown", "content": (answer or "暂未检索到相关内容。").strip()[:3500]}
    ]
    if show_sources and sources:
        src_md = format_sources_markdown(sources)
        if src_md:
            elements.append({"tag": "hr"})
            elements.append({"tag": "markdown", "content": src_md})
    if log_id:
        elements.append({
            "tag": "action",
            "actions": [
                {
                    "tag": "button",
                    "text": {"tag": "plain_text", "content": "👍 有帮助"},
                    "type": "default",
                    "value": {"action": "feedback", "logId": log_id, "rating": 1},
                },
                {
                    "tag": "button",
                    "text": {"tag": "plain_text", "content": "👎 需改进"},
                    "type": "default",
                    "value": {"action": "feedback", "logId": log_id, "rating": -1},
                },
            ],
        })
    return {
        "config": {"wide_screen_mode": True},
        "header": {
            "title": {"tag": "plain_text", "content": title},
            "template": "orange" if insufficient else "indigo",
        },
        "elements": elements,
    }


def feishu_extract_card_feedback(payload: dict) -> Optional[dict]:
    """解析飞书卡片点赞/点踩回调（兼容 2.0 event.action 与旧版顶层 action）。"""
    header = payload.get("header") or {}
    event_type = header.get("event_type") or ""
    action = ((payload.get("event") or {}).get("action")) or payload.get("action")
    if event_type != "card.action.trigger" and not action:
        return None
    val = (action or {}).get("value") or {}
    if isinstance(val, str):
        try:
            val = json.loads(val)
        except Exception:
            return None
    if val.get("action") != "feedback":
        return None
    log_id = str(val.get("logId") or "").strip()
    try:
        rating = int(val.get("rating"))
    except Exception:
        return None
    if not log_id or rating not in (1, -1):
        return None
    return {"log_id": log_id, "rating": rating}


_feishu_token_cache: dict[str, tuple[str, float]] = {}


async def _feishu_tenant_token(app_id: str, app_secret: str, base_url: str = "https://open.feishu.cn") -> str:
    from .. import redis_store
    cache_key = f"{base_url}:{app_id}"
    r_cached = redis_store.cache_get(f"feishu_token:{cache_key}")
    if r_cached:
        return r_cached
    cached = _feishu_token_cache.get(cache_key)
    if cached and cached[1] > time.time() + 60:
        return cached[0]
    url = base_url.rstrip("/") + "/open-apis/auth/v3/tenant_access_token/internal"
    async with httpx.AsyncClient(timeout=15) as client:
        resp = await client.post(url, json={"app_id": app_id, "app_secret": app_secret})
        data = resp.json()
        if data.get("code") != 0 or not data.get("tenant_access_token"):
            raise RuntimeError(f"feishu auth failed: {data.get('msg') or resp.status_code}")
        token = data["tenant_access_token"]
        ttl = int(data.get("expire") or 3600)
        _feishu_token_cache[cache_key] = (token, time.time() + ttl)
        redis_store.cache_set(f"feishu_token:{cache_key}", token, max(60, ttl - 60))
        return token


async def feishu_reply_card(message_id: str, card: dict, creds: dict) -> bool:
    """调用飞书消息回复接口发送互动卡片。"""
    app_id = (creds.get("app_id") or "").strip()
    app_secret = (creds.get("app_secret") or "").strip()
    base_url = (creds.get("base_url") or "https://open.feishu.cn").strip()
    if not (app_id and app_secret and message_id):
        return False
    token = await _feishu_tenant_token(app_id, app_secret, base_url)
    url = f"{base_url.rstrip('/')}/open-apis/im/v1/messages/{message_id}/reply"
    async with httpx.AsyncClient(timeout=15) as client:
        resp = await client.post(
            url,
            headers={"Authorization": f"Bearer {token}"},
            json={"msg_type": "interactive", "content": json.dumps(card, ensure_ascii=False)},
        )
        data = resp.json()
        if data.get("code") != 0:
            logger.warning("feishu reply failed: %s", data)
            return False
        return True


# ---------- 钉钉（DingTalk） ----------

def dingtalk_verify_sign(timestamp: str, sign: str, app_secret: str, max_skew_s: int = 3600) -> bool:
    """按钉钉机器人规范校验 timestamp + HMAC-SHA256 签名。"""
    if not app_secret:
        return True
    if not timestamp or not sign:
        return False
    try:
        ts_ms = int(timestamp)
    except ValueError:
        return False
    if abs(time.time() * 1000 - ts_ms) > max_skew_s * 1000:
        return False
    string_to_sign = f"{timestamp}\n{app_secret}".encode("utf-8")
    digest = hmac.new(app_secret.encode("utf-8"), string_to_sign, hashlib.sha256).digest()
    expected = base64.b64encode(digest).decode("utf-8")
    return hmac.compare_digest(expected, sign)


def dingtalk_extract_event(payload: dict) -> dict:
    """从钉钉机器人回调 JSON 提取标准化消息字段。"""
    msg_id = str(payload.get("msgId") or payload.get("id") or "")
    msg_type = str(payload.get("msgtype") or "text").lower()
    sender_id = str(payload.get("senderStaffId") or payload.get("senderId") or "unknown")
    session_webhook = str(payload.get("sessionWebhook") or "")
    if msg_type != "text":
        return {"kind": "unsupported", "event_id": msg_id, "sender_id": sender_id, "session_webhook": session_webhook}
    raw_text = ((payload.get("text") or {}).get("content")) or ""
    return {
        "kind": "message",
        "event_id": msg_id,
        "sender_id": sender_id,
        "session_webhook": session_webhook,
        "text": _clean_text(raw_text),
    }


def dingtalk_build_markdown(answer: str, sources: list[dict], show_sources: bool = True,
                            title: str = "知识库助手") -> dict:
    """构建钉钉 Markdown 消息体。"""
    body = (answer or "暂未检索到相关内容。").strip()[:3500]
    if show_sources and sources:
        src_md = format_sources_markdown(sources)
        if src_md:
            body = f"{body}\n\n---\n\n{src_md}"
    return {
        "msgtype": "markdown",
        "markdown": {
            "title": title,
            "text": body,
        },
    }


async def dingtalk_reply_webhook(session_webhook: str, body: dict) -> bool:
    """通过钉钉回调提供的 sessionWebhook 异步回复消息。"""
    if not session_webhook or not session_webhook.startswith("https://"):
        return False
    async with httpx.AsyncClient(timeout=15) as client:
        resp = await client.post(session_webhook, json=body)
        if resp.status_code >= 400:
            logger.warning("dingtalk sessionWebhook reply failed: %s %s", resp.status_code, resp.text[:200])
            return False
        return True
