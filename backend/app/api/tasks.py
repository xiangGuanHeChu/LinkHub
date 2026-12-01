from __future__ import annotations

import asyncio
import logging
from datetime import datetime

from fastapi import APIRouter
from sqlalchemy import func, select

from app.api.deps import AdminDep, SessionDep
from app.core.config import settings
from app.core.logging import new_request_id
from app.core.response import AppError, Conflict, NotFound, ok, page
from app.core.timeutil import next_run_at
from app.models.source import InterfaceDef
from app.models.sync import SyncRecord, SyncRun, SyncTask
from app.schemas.source import TaskIn
from app.services import reconcile as reconcile_svc
from app.services import sync_service

logger = logging.getLogger(__name__)
router = APIRouter(tags=["task"])


def _serialize(t: SyncTask, iface: InterfaceDef | None) -> dict:
    return {
        "id": t.id,
        "code": t.code,
        "name": t.name,
        "interfaceId": t.interface_id,
        "interfaceName": iface.name if iface else None,
        "interfaceCode": iface.code if iface else None,
        "mode": t.mode,
        "targetTable": t.target_table,
        "cronExpr": t.cron_expr,
        "batchSize": t.batch_size,
        "overlapSeconds": t.overlap_seconds,
        "maxPages": t.max_pages,
        "status": t.status,
        "lastRunAt": t.last_run_at.strftime("%Y-%m-%d %H:%M:%S") if t.last_run_at else None,
        "nextRunAt": t.next_run_at.strftime("%Y-%m-%d %H:%M:%S") if t.next_run_at else None,
        "description": t.description,
    }


@router.get("/tasks")
async def list_tasks(
    _: AdminDep,
    session: SessionDep,
    keyword: str | None = None,
    status: str | None = None,
    page_no: int = 1,
    size: int = 20,
):
    where = []
    if keyword:
        like = f"%{keyword}%"
        where.append((SyncTask.code.like(like)) | (SyncTask.name.like(like)))
    if status:
        where.append(SyncTask.status == status)

    total = await session.scalar(select(func.count()).select_from(SyncTask).where(*where)) or 0
    rows = (
        await session.execute(
            select(SyncTask)
            .where(*where)
            .order_by(SyncTask.id.desc())
            .offset((page_no - 1) * size)
            .limit(size)
        )
    ).scalars().all()

    iface_map = {
        i.id: i
        for i in (await session.execute(select(InterfaceDef))).scalars().all()
    }
    return ok(page([_serialize(t, iface_map.get(t.interface_id)) for t in rows], int(total), page_no, size))


@router.post("/tasks")
async def create_task(_: AdminDep, session: SessionDep, body: TaskIn):
    if await session.get(InterfaceDef, body.interface_id) is None:
        raise AppError("关联的接口定义不存在")
    if await session.scalar(select(SyncTask).where(SyncTask.code == body.code)):
        raise Conflict(f"任务标识 {body.code} 已存在")
    data = body.model_dump()
    obj = SyncTask(**data, next_run_at=next_run_at(body.cron_expr) if body.status == "enabled" else None)
    session.add(obj)
    await session.commit()
    await session.refresh(obj)
    return ok({"id": obj.id})


@router.put("/tasks/{task_id}")
async def update_task(_: AdminDep, session: SessionDep, task_id: int, body: TaskIn):
    obj = await session.get(SyncTask, task_id)
    if obj is None:
        raise NotFound("同步任务")
    dup = await session.scalar(select(SyncTask).where(SyncTask.code == body.code, SyncTask.id != task_id))
    if dup:
        raise Conflict(f"任务标识 {body.code} 已被占用")
    for kk, vv in body.model_dump().items():
        setattr(obj, kk, vv)
    obj.next_run_at = next_run_at(body.cron_expr) if body.status == "enabled" else None
    await session.commit()
    return ok({"id": task_id})


@router.delete("/tasks/{task_id}")
async def delete_task(_: AdminDep, session: SessionDep, task_id: int):
    obj = await session.get(SyncTask, task_id)
    if obj is None:
        raise NotFound("同步任务")
    await session.delete(obj)
    await session.commit()
    return ok({"id": task_id})


@router.post("/tasks/{task_id}/toggle")
async def toggle_task(_: AdminDep, session: SessionDep, task_id: int):
    obj = await session.get(SyncTask, task_id)
    if obj is None:
        raise NotFound("同步任务")
    obj.status = "paused" if obj.status == "enabled" else "enabled"
    obj.next_run_at = next_run_at(obj.cron_expr) if obj.status == "enabled" else None
    await session.commit()
    return ok({"id": task_id, "status": obj.status})


@router.post("/tasks/{task_id}/run")
async def run_task_now(
    _: AdminDep, session: SessionDep, task_id: int, full: bool = False
):
    """立即触发一次同步。异步执行，前端轮询运行记录。"""
    task = await session.get(SyncTask, task_id)
    if task is None:
        raise NotFound("同步任务")

    running = await session.scalar(
        select(func.count()).select_from(SyncRun).where(
            SyncRun.task_id == task_id, SyncRun.status == "running"
        )
    )
    if running:
        raise Conflict("该任务正在执行中，请等待完成")

    rid = new_request_id()
    last_no = await session.scalar(
        select(SyncRun.run_no).where(SyncRun.task_id == task_id).order_by(SyncRun.run_no.desc()).limit(1)
    )
    run = SyncRun(
        task_id=task_id,
        task_code=task.code,
        run_no=(last_no or 0) + 1,
        trigger_type="manual",
        request_id=rid,
        status="running",
        mode="full" if full else task.mode,
        started_at=datetime.now(),
    )
    session.add(run)
    await session.commit()
    await session.refresh(run)

    async def _bg() -> None:
        try:
            await sync_service.run_task(task_id, trigger="manual", request_id=rid, force_full=full)
        except Exception:  # noqa: BLE001
            logger.exception("background run failed for task %s", task.code)
            from app.core.db import SessionLocal
            from sqlalchemy import update

            async with SessionLocal() as s:
                await s.execute(
                    update(SyncRun)
                    .where(SyncRun.id == run.id)
                    .values(status="failed", finished_at=datetime.now(), error_msg="任务启动失败")
                )
                await s.commit()

    asyncio.create_task(_bg())
    return ok({"runId": run.id, "requestId": rid, "mode": run.mode})


@router.post("/tasks/{task_id}/reconcile")
async def reconcile(_: AdminDep, session: SessionDep, task_id: int):
    result = await reconcile_svc.reconcile_task(session, task_id)
    return ok(result)


@router.get("/tasks/{task_id}/records")
async def task_records(_: AdminDep, session: SessionDep, task_id: int, limit: int = 5):
    task = await session.get(SyncTask, task_id)
    if task is None:
        raise NotFound("同步任务")
    iface = await session.get(InterfaceDef, task.interface_id)
    if iface is None:
        raise NotFound("接口定义")
    rows = (
        await session.execute(
            select(SyncRecord)
            .where(SyncRecord.interface_code == iface.code)
            .order_by(SyncRecord.synced_at.desc())
            .limit(limit)
        )
    ).scalars().all()
    return ok(
        [
            {
                "id": r.id,
                "extId": r.ext_id,
                "bizKey": r.biz_key,
                "payload": r.payload,
                "syncedAt": r.synced_at.strftime("%Y-%m-%d %H:%M:%S") if r.synced_at else None,
            }
            for r in rows
        ]
    )
