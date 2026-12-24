"""可选 Redis 共享状态封装（限流 / 事件去重 / IM Token 缓存）。

未配置 `REDIS_URL` 时所有函数自动返回 None/no-op，保持单机 SQLite/内存零依赖可用。
"""
import logging
import threading
from typing import Optional

from . import config

logger = logging.getLogger("ragagent.redis")

_client = None
_client_lock = threading.Lock()


def is_configured() -> bool:
    return bool((getattr(config, "REDIS_URL", "") or "").strip())


def set_client_for_test(client):
    """供单元测试注入 Mock Redis 客户端。"""
    global _client
    _client = client


def get_client():
    global _client
    if _client is not None:
        return _client
    if not is_configured():
        return None
    with _client_lock:
        if _client is not None:
            return _client
        try:
            import redis
        except ImportError as exc:
            logger.warning("REDIS_URL 已设置但未安装 redis 包，回退本地存储: %s", exc)
            return None
        _client = redis.from_url(config.REDIS_URL, decode_responses=True, socket_timeout=3)
        return _client


def check_rate_limit(key: str, limit: int, window_s: int) -> tuple[bool, int]:
    """固定/近似滑动窗口限流。返回 `(allowed, retry_after_s)`；Redis 不可用返回 `(True, 0)`。"""
    client = get_client()
    if client is None:
        return True, 0
    rkey = f"rag:rl:{key}"
    pipe = client.pipeline()
    pipe.incr(rkey)
    pipe.ttl(rkey)
    count, ttl = pipe.execute()
    if ttl is None or ttl < 0:
        client.expire(rkey, int(window_s))
        ttl = int(window_s)
    if int(count) > int(limit):
        return False, max(1, int(ttl))
    return True, 0


def claim_dedup(key: str, ttl_s: int = 86400) -> Optional[bool]:
    """原子去重（SET NX EX）。返回 True=首次领取、False=重复、None=Redis 未启用。"""
    client = get_client()
    if client is None:
        return None
    return bool(client.set(f"rag:dedup:{key}", "1", nx=True, ex=int(ttl_s)))


def cache_get(key: str) -> Optional[str]:
    client = get_client()
    if client is None:
        return None
    try:
        return client.get(f"rag:cache:{key}")
    except Exception:
        return None


def cache_set(key: str, value: str, ttl_s: int) -> bool:
    client = get_client()
    if client is None:
        return False
    try:
        client.set(f"rag:cache:{key}", value, ex=max(1, int(ttl_s)))
        return True
    except Exception:
        return False
