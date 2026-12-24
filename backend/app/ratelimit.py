"""限流与登录失败锁定（R-02 / R-52）。

backend=sqlite（默认）：计数落 SQLite，单节点多 worker 共享；
backend=memory：进程内滑动窗口，性能最好但仅单 worker 正确。
多节点部署请替换为 Redis 等共享存储实现同一接口。
"""
import threading
import time
from collections import defaultdict, deque

from fastapi import HTTPException

from . import config, db, redis_store

ENABLED = True
LOGIN_RATE = 10          # 次 / 窗口 / IP
LOGIN_WINDOW = 60
LOGIN_LOCK_FAILURES = 10  # 连续失败次数阈值
LOGIN_LOCK_SECONDS = 900
CHAT_RATE = 30           # 次 / 窗口 / 用户
CHAT_WINDOW = 60
RESEARCH_RATE = 10       # 深度研究：次 / 窗口 / 用户（重负载，单独限流）
RESEARCH_WINDOW = 3600
UPLOAD_RATE = 20
UPLOAD_WINDOW = 60
TEST_RATE = 10
TEST_WINDOW = 60

_lock = threading.Lock()
_hits: dict[str, deque] = defaultdict(deque)
_failures: dict[str, list] = {}   # key -> [count, lock_until]


def _now() -> float:
    return time.time()


def _backend() -> str:
    return getattr(config, "RATELIMIT_BACKEND", "sqlite") or "sqlite"


def _prune(dq: deque, now: float, window: float):
    while dq and dq[0] <= now - window:
        dq.popleft()


def check(key: str, limit: int, window: float, label: str = "请求"):
    """滑动窗口限流；超限抛 429。"""
    if not ENABLED or limit <= 0:
        return
    now = _now()
    if _backend() == "redis":
        allowed, retry = redis_store.check_rate_limit(key, limit, int(window))
        if not allowed:
            raise HTTPException(429, f"{label}过于频繁，请 {retry} 秒后再试")
        return
    if _backend() == "memory":
        with _lock:
            dq = _hits[key]
            _prune(dq, now, window)
            if len(dq) >= limit:
                retry = max(1, int(window - (now - dq[0])) + 1)
                raise HTTPException(429, f"{label}过于频繁，请 {retry} 秒后再试")
            dq.append(now)
        return
    with db.transaction() as conn:
        cur = conn.execute(
            "UPDATE rate_limits SET count = count + 1 WHERE key = ? AND window_start > ? AND count < ?",
            (key, now - window, limit),
        )
        if cur.rowcount:
            return
        row = conn.execute("SELECT window_start, count FROM rate_limits WHERE key = ?", (key,)).fetchone()
        if row and now - row["window_start"] < window:
            retry = max(1, int(window - (now - row["window_start"])) + 1)
            raise HTTPException(429, f"{label}过于频繁，请 {retry} 秒后再试")
        conn.execute(
            "INSERT INTO rate_limits (key, window_start, count) VALUES (?, ?, 1) "
            "ON CONFLICT(key) DO UPDATE SET window_start = excluded.window_start, count = 1",
            (key, now),
        )


def login_locked(key: str) -> int:
    """返回剩余锁定秒数（0 表示未锁定）。"""
    if not ENABLED:
        return 0
    if _backend() == "memory":
        with _lock:
            rec = _failures.get(key)
            if not rec or not rec[1]:
                return 0
            remain = rec[1] - _now()
            if remain <= 0:
                _failures.pop(key, None)
                return 0
            return int(remain) + 1
    row = db.query_one("SELECT lock_until FROM rate_locks WHERE key = ?", (key,))
    if not row or not row["lock_until"]:
        return 0
    remain = row["lock_until"] - _now()
    if remain <= 0:
        db.execute("DELETE FROM rate_locks WHERE key = ?", (key,))
        return 0
    return int(remain) + 1


def login_failure(key: str) -> int:
    """记录一次失败，返回当前连续失败次数；达到阈值则锁定。"""
    if not ENABLED:
        return 0
    if _backend() == "memory":
        with _lock:
            rec = _failures.setdefault(key, [0, 0.0])
            rec[0] += 1
            if rec[0] >= LOGIN_LOCK_FAILURES:
                rec[1] = _now() + LOGIN_LOCK_SECONDS
            return rec[0]
    with db.transaction() as conn:
        conn.execute(
            "INSERT INTO rate_locks (key, failures, lock_until) VALUES (?, 1, 0) "
            "ON CONFLICT(key) DO UPDATE SET failures = failures + 1",
            (key,),
        )
        n = conn.execute("SELECT failures FROM rate_locks WHERE key = ?", (key,)).fetchone()["failures"]
        if n >= LOGIN_LOCK_FAILURES:
            conn.execute("UPDATE rate_locks SET lock_until = ? WHERE key = ?", (_now() + LOGIN_LOCK_SECONDS, key))
        return n


def login_success(key: str):
    if not ENABLED:
        return
    if _backend() == "memory":
        with _lock:
            _failures.pop(key, None)
        return
    db.execute("DELETE FROM rate_locks WHERE key = ?", (key,))


def reset():
    with _lock:
        _hits.clear()
        _failures.clear()
    try:
        db.execute("DELETE FROM rate_limits")
        db.execute("DELETE FROM rate_locks")
    except Exception:
        pass
