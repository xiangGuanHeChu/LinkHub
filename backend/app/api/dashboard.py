from __future__ import annotations

from fastapi import APIRouter
from sqlalchemy import select

from app.api.deps import AdminDep, SessionDep
from app.core.response import ok
from app.models.sync import SyncRun
from app.services import metrics
from app.services import reconcile as reconcile_svc

router = APIRouter(tags=["dashboard"])


@router.get("/dashboard/overview")
async def overview(_: AdminDep, session: SessionDep):
    return ok(await metrics.overview(session))


@router.get("/dashboard/trend")
async def trend(_: AdminDep, session: SessionDep, days: int = 7):
    return ok(await metrics.trend(session, days))


@router.get("/dashboard/task-stats")
async def task_stats(_: AdminDep, session: SessionDep, limit: int = 8):
    return ok(await metrics.task_stats(session, limit))


@router.get("/dashboard/recent-runs")
async def recent_runs(_: AdminDep, session: SessionDep, limit: int = 8):
    rows = (
        await session.execute(select(SyncRun).order_by(SyncRun.id.desc()).limit(limit))
    ).scalars().all()
    return ok(
        [
            {
                "id": r.id,
                "taskCode": r.task_code,
                "status": r.status,
                "mode": r.mode,
                "triggerType": r.trigger_type,
                "inserted": r.inserted,
                "updated": r.updated,
                "skippedDup": r.skipped_dup,
                "failed": r.failed,
                "fetched": r.fetched,
                "durationMs": r.duration_ms,
                "startedAt": r.started_at.strftime("%m-%d %H:%M:%S") if r.started_at else None,
            }
            for r in rows
        ]
    )


@router.get("/dashboard/reconcile")
async def reconcile_board(_: AdminDep):
    return ok({"history": await reconcile_svc.history(20), "alert": await reconcile_svc.latest_alert()})
