from __future__ import annotations

from fastapi import APIRouter
from sqlalchemy import func, select

from app.api.deps import AdminDep, SessionDep
from app.core.response import NotFound, ok, page
from app.models.log import ApiCallLog
from app.models.sync import SyncFailRecord, SyncRun

router = APIRouter(tags=["run"])


def _serialize(r: SyncRun) -> dict:
    total = r.inserted + r.updated + r.skipped_dup + r.failed
    return {
        "id": r.id,
        "taskId": r.task_id,
        "taskCode": r.task_code,
        "runNo": r.run_no,
        "triggerType": r.trigger_type,
        "requestId": r.request_id,
        "status": r.status,
        "mode": r.mode,
        "watermarkFrom": r.watermark_from,
        "watermarkTo": r.watermark_to,
        "cursor": r.cursor_value,
        "resumeCount": r.resume_count,
        "pages": r.pages,
        "fetched": r.fetched,
        "inserted": r.inserted,
        "updated": r.updated,
        "skippedDup": r.skipped_dup,
        "failed": r.failed,
        "totalExpected": r.total_expected,
        "processed": total,
        "startedAt": r.started_at.strftime("%Y-%m-%d %H:%M:%S") if r.started_at else None,
        "finishedAt": r.finished_at.strftime("%Y-%m-%d %H:%M:%S") if r.finished_at else None,
        "durationMs": r.duration_ms,
        "errorMsg": r.error_msg,
    }


@router.get("/runs")
async def list_runs(
    _: AdminDep,
    session: SessionDep,
    task_id: int | None = None,
    task_code: str | None = None,
    status: str | None = None,
    request_id: str | None = None,
    page_no: int = 1,
    size: int = 20,
):
    where = []
    if task_id:
        where.append(SyncRun.task_id == task_id)
    if task_code:
        where.append(SyncRun.task_code == task_code)
    if status:
        where.append(SyncRun.status == status)
    if request_id:
        where.append(SyncRun.request_id == request_id)

    total = await session.scalar(select(func.count()).select_from(SyncRun).where(*where)) or 0
    rows = (
        await session.execute(
            select(SyncRun)
            .where(*where)
            .order_by(SyncRun.id.desc())
            .offset((page_no - 1) * size)
            .limit(size)
        )
    ).scalars().all()
    return ok(page([_serialize(r) for r in rows], int(total), page_no, size))


@router.get("/runs/{run_id}")
async def get_run(_: AdminDep, session: SessionDep, run_id: int):
    r = await session.get(SyncRun, run_id)
    if r is None:
        raise NotFound("运行记录")
    data = _serialize(r)
    data["failCount"] = await session.scalar(
        select(func.count()).select_from(SyncFailRecord).where(SyncFailRecord.run_id == run_id)
    ) or 0
    data["callCount"] = await session.scalar(
        select(func.count()).select_from(ApiCallLog).where(ApiCallLog.run_id == run_id)
    ) or 0
    return ok(data)


@router.get("/runs/{run_id}/failures")
async def run_failures(_: AdminDep, session: SessionDep, run_id: int, limit: int = 100):
    rows = (
        await session.execute(
            select(SyncFailRecord)
            .where(SyncFailRecord.run_id == run_id)
            .order_by(SyncFailRecord.id.desc())
            .limit(limit)
        )
    ).scalars().all()
    return ok(
        [
            {
                "id": f.id,
                "extId": f.ext_id,
                "bizKey": f.biz_key,
                "stage": f.stage,
                "errorType": f.error_type,
                "errorMsg": f.error_msg,
                "status": f.status,
                "rawPayload": f.raw_payload,
                "createdAt": f.created_at.strftime("%Y-%m-%d %H:%M:%S") if f.created_at else None,
            }
            for f in rows
        ]
    )


@router.get("/runs/{run_id}/calls")
async def run_calls(_: AdminDep, session: SessionDep, run_id: int, limit: int = 200):
    rows = (
        await session.execute(
            select(ApiCallLog)
            .where(ApiCallLog.run_id == run_id)
            .order_by(ApiCallLog.id.desc())
            .limit(limit)
        )
    ).scalars().all()
    return ok(
        [
            {
                "id": c.id,
                "requestId": c.request_id,
                "url": c.url,
                "httpStatus": c.http_status,
                "latencyMs": c.latency_ms,
                "attempt": c.attempt,
                "success": c.success,
                "cacheHit": c.cache_hit,
                "errorMsg": c.error_msg,
                "createdAt": c.created_at.strftime("%Y-%m-%d %H:%M:%S") if c.created_at else None,
            }
            for c in rows
        ]
    )
