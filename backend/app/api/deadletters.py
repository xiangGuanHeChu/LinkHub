from __future__ import annotations

from fastapi import APIRouter
from sqlalchemy import func, select

from app.api.deps import AdminDep, SessionDep
from app.core.response import ok, page
from app.models.sync import SyncFailRecord
from app.schemas.source import ReplayIn
from app.services import sync_service

router = APIRouter(tags=["deadletter"])


def _serialize(f: SyncFailRecord) -> dict:
    return {
        "id": f.id,
        "runId": f.run_id,
        "taskCode": f.task_code,
        "interfaceCode": f.interface_code,
        "extId": f.ext_id,
        "bizKey": f.biz_key,
        "stage": f.stage,
        "errorType": f.error_type,
        "errorMsg": f.error_msg,
        "rawPayload": f.raw_payload,
        "retryCount": f.retry_count,
        "status": f.status,
        "lastReplayAt": f.last_replay_at.strftime("%Y-%m-%d %H:%M:%S") if f.last_replay_at else None,
        "createdAt": f.created_at.strftime("%Y-%m-%d %H:%M:%S") if f.created_at else None,
    }


@router.get("/deadletters")
async def list_deadletters(
    _: AdminDep,
    session: SessionDep,
    task_code: str | None = None,
    status: str | None = None,
    stage: str | None = None,
    keyword: str | None = None,
    page_no: int = 1,
    size: int = 20,
):
    where = []
    if task_code:
        where.append(SyncFailRecord.task_code == task_code)
    if status:
        where.append(SyncFailRecord.status == status)
    if stage:
        where.append(SyncFailRecord.stage == stage)
    if keyword:
        like = f"%{keyword}%"
        where.append((SyncFailRecord.ext_id.like(like)) | (SyncFailRecord.biz_key.like(like)))

    total = await session.scalar(select(func.count()).select_from(SyncFailRecord).where(*where)) or 0
    rows = (
        await session.execute(
            select(SyncFailRecord)
            .where(*where)
            .order_by(SyncFailRecord.id.desc())
            .offset((page_no - 1) * size)
            .limit(size)
        )
    ).scalars().all()
    return ok(page([_serialize(f) for f in rows], int(total), page_no, size))


@router.get("/deadletters/stats")
async def deadletter_stats(_: AdminDep, session: SessionDep):
    rows = (
        await session.execute(
            select(SyncFailRecord.status, func.count(SyncFailRecord.id)).group_by(SyncFailRecord.status)
        )
    ).all()
    by_status = {s: int(c) for s, c in rows}

    by_stage = {
        s: int(c)
        for s, c in (
            await session.execute(
                select(SyncFailRecord.stage, func.count(SyncFailRecord.id))
                .where(SyncFailRecord.status == "pending")
                .group_by(SyncFailRecord.stage)
            )
        ).all()
    }
    by_type = [
        {"type": t, "count": int(c)}
        for t, c in (
            await session.execute(
                select(SyncFailRecord.error_type, func.count(SyncFailRecord.id))
                .where(SyncFailRecord.status == "pending")
                .group_by(SyncFailRecord.error_type)
                .order_by(func.count(SyncFailRecord.id).desc())
                .limit(10)
            )
        ).all()
    ]
    return ok({"byStatus": by_status, "byStage": by_stage, "byType": by_type})


@router.post("/deadletters/replay")
async def replay(_: AdminDep, session: SessionDep, body: ReplayIn):
    """一键重放：按 id 列表或按任务批量取 pending 记录重新写入。"""
    ids = list(body.ids or [])
    if not ids and body.task_code:
        ids = list(
            (
                await session.execute(
                    select(SyncFailRecord.id)
                    .where(
                        SyncFailRecord.task_code == body.task_code,
                        SyncFailRecord.status == "pending",
                    )
                    .order_by(SyncFailRecord.id)
                    .limit(body.limit or 200)
                )
            ).scalars().all()
        )
    if not ids:
        return ok({"replayed": 0, "failed": 0, "total": 0, "message": "没有待重放的记录"})
    result = await sync_service.replay_failures(ids)
    return ok(result)
