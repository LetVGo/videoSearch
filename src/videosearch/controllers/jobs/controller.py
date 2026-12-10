from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator
from typing import Any

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from videosearch.core.deps import get_db
from videosearch.schemas.common import HuntJobCreateRequest, UrlIngestRequest
from videosearch.services.collection.event_stream import format_sse_frame, job_event_broker
from videosearch.services.collection.service import (
    create_pending_job,
    execute_background_job_worker,
    get_job_dto,
    list_jobs_dto,
)

router = APIRouter(prefix="/api/v1/jobs", tags=["jobs"])


@router.get("")
def handle_list_jobs(db: Session = Depends(get_db)) -> dict[str, Any]:
    return list_jobs_dto(db)


@router.get("/{job_id}")
def handle_get_job(job_id: str, db: Session = Depends(get_db)) -> dict[str, Any]:
    dto = get_job_dto(db, job_id)
    if not dto:
        raise HTTPException(status_code=404, detail="Job not found")
    return dto


@router.post("/hunt")
def handle_launch_hunt_job(
    req: HuntJobCreateRequest,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    q = req.query.strip()
    if not q:
        raise HTTPException(status_code=400, detail="query is required")
    job = create_pending_job(
        db,
        query_prompt=f"{req.source}:{q}",
        categories=[req.category] if req.category else [],
        connectors=[req.source],
    )
    background_tasks.add_task(execute_background_job_worker, job.id, "hunt", req.model_dump())
    return {"status": "accepted", "job_id": job.id, "task_id": job.id}


@router.post("/ingest-url")
def handle_launch_ingest_url_job(
    req: UrlIngestRequest,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    u = req.video_url.strip()
    if not u.startswith(("http://", "https://")):
        raise HTTPException(status_code=400, detail="Valid http/https video_url is required")
    job = create_pending_job(
        db,
        query_prompt=f"url:{u}",
        categories=[req.category] if req.category else [],
        connectors=["single_url"],
    )
    background_tasks.add_task(execute_background_job_worker, job.id, "url", req.model_dump())
    return {"status": "accepted", "job_id": job.id, "task_id": job.id}


@router.get("/{job_id}/events")
async def handle_stream_job_events(
    job_id: str,
    db: Session = Depends(get_db),
) -> StreamingResponse:
    """True Server-Sent Events (SSE) stream replaying persisted history + live pub/sub events."""
    dto = get_job_dto(db, job_id)
    if not dto:
        raise HTTPException(status_code=404, detail="Job not found")

    initial_events = list(dto.get("events") or [])
    already_terminal = dto.get("status") in ("completed", "failed")

    async def _event_gen() -> AsyncGenerator[str, None]:
        sub = job_event_broker.subscribe(job_id)
        _, queue = sub
        try:
            for ev in initial_events:
                yield format_sse_frame(ev.get("event", "progress"), ev)
            if already_terminal:
                return
            while True:
                try:
                    ev = await asyncio.wait_for(queue.get(), timeout=15.0)
                    ev_name = str(ev.get("event") or "progress")
                    yield format_sse_frame(ev_name, ev)
                    if ev_name in ("job_completed", "job_failed"):
                        break
                except asyncio.TimeoutError:
                    yield ": keep-alive\n\n"
        finally:
            job_event_broker.unsubscribe(job_id, sub)

    return StreamingResponse(
        _event_gen(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
