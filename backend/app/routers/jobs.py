import asyncio
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse

from .. import auth, db, ingest, jobs, services

router = APIRouter(prefix="/api/jobs", tags=["jobs"])


@router.get("")
def list_jobs(limit: int = 50, user: dict = Depends(auth.require_admin)):
    return {"jobs": jobs.list_jobs(min(200, max(1, limit)))}


@router.get("/{job_id}")
def get_job(job_id: str, user: dict = Depends(auth.require_admin)):
    job = jobs.get_job(job_id)
    if not job:
        raise HTTPException(404, "任务不存在")
    return {"job": job}


@router.get("/{job_id}/events")
async def job_events(job_id: str, request: Request, user: dict = Depends(auth.require_admin)):
    if not jobs.get_job(job_id):
        raise HTTPException(404, "任务不存在")

    async def gen():
        last = None
        while True:
            if await request.is_disconnected():
                break
            job = jobs.get_job(job_id)
            if not job:
                yield services.sse("error", {"error": "任务不存在"})
                break
            snapshot = {k: job.get(k) for k in ("id", "status", "progress", "stage", "total_items", "done_items", "detail", "error", "doc_id")}
            if snapshot != last:
                yield services.sse("job", snapshot)
                last = snapshot
            if job.get("status") in ("succeeded", "failed"):
                break
            await asyncio.sleep(0.4)

    return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"})


@router.post("/{job_id}/retry")
def retry_job(job_id: str, user: dict = Depends(auth.require_admin)):
    job = jobs.get_job(job_id)
    if not job:
        raise HTTPException(404, "任务不存在")
    if job.get("status") not in ("interrupted", "failed"):
        raise HTTPException(400, "仅中断/失败任务可重试")
    jtype = job.get("job_type")
    if jtype == "source_sync" and job.get("source_id"):
        from ..connectors import sync_engine
        nid = jobs.submit_job("source_sync", lambda jid, sid=job["source_id"]: sync_engine.sync_source(sid, jid),
                              kb_id=job.get("kb_id"), source_id=job["source_id"], created_by=user["id"], detail="重试同步")
        return {"ok": True, "jobId": nid}
    if jtype == "reindex" and job.get("doc_id"):
        def work(jid, did=job["doc_id"]):
            ingest.reindex_document(did)
        nid = jobs.submit_job("reindex", work, kb_id=job.get("kb_id"), doc_id=job["doc_id"], created_by=user["id"], detail="重试重建")
        return {"ok": True, "jobId": nid}
    raise HTTPException(400, "该任务类型不支持自动重试，请重新上传")
