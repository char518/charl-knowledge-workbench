import logging
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

from . import config, db, tenant
from .errors import public_error_message

logger = logging.getLogger("ragagent.jobs")
_executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="rag-job")
_scheduler_started = False
_scheduler_stop = threading.Event()


def get_job(job_id: str):
    return db.query_one("SELECT * FROM ingest_jobs WHERE id = ?", (job_id,))


def list_jobs(limit: int = 50):
    return db.query("SELECT * FROM ingest_jobs ORDER BY created_at DESC LIMIT ?", (limit,))


def create_job(job_type: str, kb_id=None, source_id=None, doc_id=None, created_by=None, total_items=1, detail=""):
    jid = db.uid("job")
    db.execute(
        """INSERT INTO ingest_jobs
           (id, job_type, kb_id, source_id, doc_id, created_by, status, progress, stage, total_items, done_items, detail, created_at)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (jid, job_type, kb_id, source_id, doc_id, created_by, "queued", 0, "queued", int(total_items or 1), 0, detail, db.now_iso()),
    )
    return jid


def update_job(job_id: str, **fields):
    allowed = {"status", "progress", "stage", "total_items", "done_items", "detail", "error", "started_at", "finished_at", "doc_id", "source_id", "kb_id"}
    sets, params = [], []
    for k, v in fields.items():
        if k not in allowed:
            continue
        sets.append(f"{k} = ?")
        params.append(v)
    if not sets:
        return
    params.append(job_id)
    db.execute(f"UPDATE ingest_jobs SET {', '.join(sets)} WHERE id = ?", params)


def progress_callback(job_id: str):
    def cb(stage, pct, detail=""):
        update_job(job_id, stage=stage, progress=max(0, min(100, int(pct))), detail=str(detail)[:500])
    return cb


def _run_job(job_id: str, fn, tenant_id: str | None = None):
    with tenant.tenant_scope(tenant_id or tenant.DEFAULT_TENANT_ID):
        try:
            update_job(job_id, status="running", started_at=db.now_iso(), stage="running", progress=max(1, (get_job(job_id) or {}).get("progress") or 1))
            fn(job_id)
            cur = get_job(job_id) or {}
            if cur.get("status") != "failed":
                update_job(job_id, status="succeeded", progress=100, stage=cur.get("stage") if cur.get("stage") == "ready" else "ready", finished_at=db.now_iso())
        except Exception as exc:
            logger.exception("job %s failed", job_id)
            # 错误详情（含绝对路径/底层异常）只写服务端日志，前端只看到脱敏后的人话提示（P0-4）
            update_job(job_id, status="failed", error=public_error_message(exc)[:1000], finished_at=db.now_iso())


def submit_job(job_type: str, fn, kb_id=None, source_id=None, doc_id=None, created_by=None, total_items=1, detail="", tenant_id: str | None = None):
    tid = (tenant_id or tenant.current_tenant_id()).strip() or tenant.DEFAULT_TENANT_ID
    with tenant.tenant_scope(tid):
        job_id = create_job(job_type, kb_id, source_id, doc_id, created_by, total_items, detail)
    _executor.submit(_run_job, job_id, fn, tid)
    return job_id


def _parse_cron_field(field: str, lo: int, hi: int) -> set:
    values = set()
    for part in str(field).split(","):
        part = part.strip()
        if not part:
            continue
        step = 1
        base = part
        if "/" in part:
            base, step_s = part.split("/", 1)
            step = max(1, int(step_s))
        if base in ("*", ""):
            start, end = lo, hi
        elif "-" in base:
            a, b = base.split("-", 1)
            start, end = int(a), int(b)
        else:
            start = int(base)
            end = hi if "/" in part else start
        values.update(range(start, end + 1, step))
    return {v for v in values if lo <= v <= hi}


def next_run_time(expr: str, now: datetime | None = None, tz: str | None = None) -> str | None:
    """Supports 'interval:<seconds>' and 5-field cron (minute hour dom month dow).

    支持 * , - / 与星期段（0/7=周日）；dom 与 dow 同时限定时取 OR（标准 cron 语义）。
    时区由 SYNC_TZ 配置（默认 UTC），返回 UTC ISO 秒级（R-19）。
    """
    from zoneinfo import ZoneInfo
    expr = (expr or "").strip()
    if not expr:
        return None
    now = now or datetime.now(timezone.utc)
    if expr.startswith("interval:"):
        try:
            secs = max(30, int(expr.split(":", 1)[1]))
        except Exception:
            return None
        return (now + timedelta(seconds=secs)).isoformat(timespec="seconds").replace("+00:00", "Z")
    parts = expr.split()
    if len(parts) != 5:
        return None
    try:
        minutes = _parse_cron_field(parts[0], 0, 59)
        hours = _parse_cron_field(parts[1], 0, 23)
        doms = _parse_cron_field(parts[2], 1, 31)
        months = _parse_cron_field(parts[3], 1, 12)
        dows = {v % 7 for v in _parse_cron_field(parts[4], 0, 7)}
    except Exception:
        return None
    if not (minutes and hours and doms and months and dows):
        return None
    zone = ZoneInfo(tz or getattr(config, "SYNC_TZ", "UTC") or "UTC")
    base = now.astimezone(zone).replace(second=0, microsecond=0) + timedelta(minutes=1)
    dom_restricted = parts[2].strip() != "*"
    dow_restricted = parts[4].strip() != "*"
    for _ in range(366 * 24 * 60):
        cron_dow = (base.weekday() + 1) % 7
        day_ok = base.day in doms
        dow_ok = cron_dow in dows
        date_ok = (day_ok or dow_ok) if (dom_restricted and dow_restricted) else (day_ok and dow_ok)
        if base.minute in minutes and base.hour in hours and base.month in months and date_ok:
            return base.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
        base += timedelta(minutes=1)
    return None


LEADER_TTL = 60


def acquire_scheduler_leader(holder: str) -> bool:
    """SQLite _leader 选举：多 worker 时只有一个实例跑定时同步（R-53）。"""
    now = time.time()
    with db.transaction() as conn:
        row = conn.execute("SELECT holder, heartbeat FROM scheduler_leader WHERE id = 'main'").fetchone()
        if row and row["holder"] != holder and now - row["heartbeat"] < LEADER_TTL:
            return False
        conn.execute(
            "INSERT INTO scheduler_leader (id, holder, heartbeat) VALUES ('main', ?, ?) "
            "ON CONFLICT(id) DO UPDATE SET holder = excluded.holder, heartbeat = excluded.heartbeat",
            (holder, now),
        )
        return True


def release_scheduler_leader(holder: str):
    db.execute("DELETE FROM scheduler_leader WHERE id = 'main' AND holder = ?", (holder,))


def scheduler_loop():
    last_purge = ""
    holder = f"{os.getpid()}-{threading.get_ident()}"
    is_leader = False
    while not _scheduler_stop.is_set():
        try:
            if not is_leader:
                is_leader = acquire_scheduler_leader(holder)
                if not is_leader:
                    _scheduler_stop.wait(5)
                    continue
            else:
                acquire_scheduler_leader(holder)  # renew heartbeat
            today = datetime.now(timezone.utc).date().isoformat()
            with tenant.system_scope():
                if config.LOG_RETENTION_DAYS > 0 and today != last_purge:
                    n = db.purge_query_logs(config.LOG_RETENTION_DAYS)
                    last_purge = today
                    if n:
                        logger.info("purged %d query_logs older than %d days", n, config.LOG_RETENTION_DAYS)
                now = datetime.now(timezone.utc)
                now_iso = now.isoformat(timespec="seconds").replace("+00:00", "Z")
                rows = db.query("SELECT * FROM data_sources WHERE enabled = 1 AND COALESCE(sync_cron,'') != ''")
            for src in rows:
                nxt = src.get("next_sync_at")
                if nxt and nxt > now_iso:
                    continue
                src_tid = (src.get("tenant_id") or tenant.DEFAULT_TENANT_ID).strip() or tenant.DEFAULT_TENANT_ID
                with tenant.tenant_scope(src_tid):
                    # avoid duplicate running sync for same source
                    running = db.query_one(
                        "SELECT id FROM ingest_jobs WHERE source_id = ? AND job_type = 'source_sync' AND status IN ('queued','running') LIMIT 1",
                        (src["id"],),
                    )
                    if running:
                        continue
                    next_at = next_run_time(src.get("sync_cron") or "", now)
                    db.execute("UPDATE data_sources SET next_sync_at = ? WHERE id = ?", (next_at, src["id"]))
                    from .connectors import sync_engine
                    submit_job("source_sync", lambda jid, sid=src["id"]: sync_engine.sync_source(sid, jid),
                               kb_id=src.get("kb_id"), source_id=src["id"], detail="定时同步", tenant_id=src_tid)
        except Exception as exc:
            logger.warning("scheduler loop error: %s", exc)
        _scheduler_stop.wait(20)
    if is_leader:
        release_scheduler_leader(holder)


def recover_interrupted_jobs() -> int:
    """启动时把上次进程遗留的 queued/running 任务标记为 interrupted（R-06）。"""
    rows = db.query("SELECT id FROM ingest_jobs WHERE status IN ('queued','running')")
    for r in rows:
        update_job(r["id"], status="interrupted", error="服务重启导致任务中断，可重试", finished_at=db.now_iso())
    return len(rows)


def shutdown():
    stop_scheduler()
    try:
        _executor.shutdown(wait=False, cancel_futures=True)
    except Exception:
        pass


def start_scheduler():
    global _scheduler_started
    if _scheduler_started:
        return
    _scheduler_started = True
    t = threading.Thread(target=scheduler_loop, name="rag-scheduler", daemon=True)
    t.start()


def stop_scheduler():
    _scheduler_stop.set()
