"""统计口径：成功率、P95、吞吐。"""
from __future__ import annotations

import math
from collections.abc import Sequence
from datetime import datetime, timedelta

from sqlalchemy import and_, case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.log import ApiCallLog
from app.models.source import IntegrationSource, InterfaceDef
from app.models.sync import SyncFailRecord, SyncRecord, SyncRun, SyncTask


def percentile(values: Sequence[int], p: float) -> float:
    """线性插值分位数，避免依赖 numpy。"""
    nums = sorted(v for v in values if v is not None)
    if not nums:
        return 0.0
    if len(nums) == 1:
        return float(nums[0])
    k = (len(nums) - 1) * p
    lo, hi = math.floor(k), math.ceil(k)
    if lo == hi:
        return float(nums[int(k)])
    return nums[lo] + (nums[hi] - nums[lo]) * (k - lo)


async def overview(session: AsyncSession) -> dict:
    total_tasks = await session.scalar(select(func.count()).select_from(SyncTask)) or 0
    enabled_tasks = await session.scalar(
        select(func.count()).select_from(SyncTask).where(SyncTask.status == "enabled")
    ) or 0
    total_sources = await session.scalar(select(func.count()).select_from(IntegrationSource)) or 0
    total_interfaces = await session.scalar(select(func.count()).select_from(InterfaceDef)) or 0
    total_records = await session.scalar(select(func.count()).select_from(SyncRecord)) or 0

    agg = (
        await session.execute(
            select(
                func.count(SyncRun.id),
                func.sum(case((SyncRun.status == "success", 1), else_=0)),
                func.sum(case((SyncRun.status == "partial", 1), else_=0)),
                func.sum(case((SyncRun.status == "failed", 1), else_=0)),
                func.sum(case((SyncRun.status == "running", 1), else_=0)),
                func.sum(SyncRun.inserted),
                func.sum(SyncRun.updated),
                func.sum(SyncRun.skipped_dup),
                func.sum(SyncRun.failed),
            ).where(SyncRun.status != "running")
        )
    ).one()
    runs, ok, partial, failed, _running, ins, upd, dup, fail = agg

    durs = (
        await session.execute(
            select(SyncRun.duration_ms)
            .where(SyncRun.duration_ms.is_not(None), SyncRun.status != "running")
            .order_by(SyncRun.id.desc())
            .limit(2000)
        )
    ).scalars().all()

    pending_dlq = await session.scalar(
        select(func.count()).select_from(SyncFailRecord).where(SyncFailRecord.status == "pending")
    ) or 0

    total = int(runs or 0)
    # 两个口径分开看：run 级看「有没有跑挂」，record 级看「数据有没有丢」
    run_success_rate = round(((ok or 0) + (partial or 0)) / total * 100, 2) if total else 100.0
    processed = int((ins or 0) + (upd or 0) + (dup or 0) + (fail or 0))
    record_success_rate = (
        round((processed - int(fail or 0)) / processed * 100, 3) if processed else 100.0
    )

    return {
        "sources": total_sources,
        "interfaces": total_interfaces,
        "tasks": total_tasks,
        "enabled_tasks": enabled_tasks,
        "records": int(total_records or 0),
        "runs": total,
        "run_success": int(ok or 0),
        "run_partial": int(partial or 0),
        "run_failed": int(failed or 0),
        "run_success_rate": run_success_rate,
        "record_success_rate": record_success_rate,
        "processed": processed,
        "inserted": int(ins or 0),
        "updated": int(upd or 0),
        "deduped": int(dup or 0),
        "failed_records": int(fail or 0),
        "pending_dlq": int(pending_dlq),
        "p95_duration_ms": int(percentile(durs, 0.95)),
        "avg_duration_ms": int(sum(durs) / len(durs)) if durs else 0,
    }


async def task_stats(session: AsyncSession, limit: int = 10) -> list[dict]:
    rows = (
        await session.execute(
            select(
                SyncRun.task_code,
                func.count(SyncRun.id).label("runs"),
                func.sum(case((SyncRun.status.in_(("success", "partial")), 1), else_=0)).label("ok"),
                func.sum(SyncRun.inserted + SyncRun.updated).label("written"),
                func.avg(SyncRun.duration_ms).label("avg_ms"),
            )
            .where(SyncRun.status != "running")
            .group_by(SyncRun.task_code)
            .order_by(func.count(SyncRun.id).desc())
            .limit(limit)
        )
    ).all()

    out = []
    for task_code, runs, ok, written, avg_ms in rows:
        durs = (
            await session.execute(
                select(SyncRun.duration_ms)
                .where(SyncRun.task_code == task_code, SyncRun.duration_ms.is_not(None))
                .order_by(SyncRun.id.desc())
                .limit(500)
            )
        ).scalars().all()
        out.append(
            {
                "task_code": task_code,
                "runs": int(runs or 0),
                "success_rate": round((ok or 0) / runs * 100, 2) if runs else 0,
                "written": int(written or 0),
                "avg_ms": int(avg_ms or 0),
                "p95_ms": int(percentile(durs, 0.95)),
            }
        )
    return out


async def trend(session: AsyncSession, days: int = 7) -> list[dict]:
    since = datetime.now() - timedelta(days=days - 1)
    since = since.replace(hour=0, minute=0, second=0, microsecond=0)
    bucket = func.date(SyncRun.started_at)
    rows = (
        await session.execute(
            select(
                bucket.label("d"),
                func.sum(SyncRun.inserted).label("ins"),
                func.sum(SyncRun.updated).label("upd"),
                func.sum(SyncRun.failed).label("fail"),
                func.count(SyncRun.id).label("runs"),
            )
            .where(SyncRun.started_at >= since)
            .group_by(bucket)
            .order_by(bucket)
        )
    ).all()
    return [
        {
            "date": str(d),
            "inserted": int(ins or 0),
            "updated": int(upd or 0),
            "failed": int(fail or 0),
            "runs": int(runs or 0),
        }
        for d, ins, upd, fail, runs in rows
    ]


async def call_stats(session: AsyncSession, source_code: str | None = None, hours: int = 24) -> dict:
    since = datetime.now() - timedelta(hours=hours)
    where = [ApiCallLog.created_at >= since]
    if source_code:
        where.append(ApiCallLog.source_code == source_code)

    base = select(
        func.count(ApiCallLog.id),
        func.sum(case((ApiCallLog.success == True, 1), else_=0)),  # noqa: E712
        func.sum(case((ApiCallLog.cache_hit == True, 1), else_=0)),  # noqa: E712
        func.avg(ApiCallLog.latency_ms),
    ).where(*where)
    total, ok, cached, avg = (await session.execute(base)).one()

    durs = (
        await session.execute(
            select(ApiCallLog.latency_ms).where(*where).order_by(ApiCallLog.id.desc()).limit(3000)
        )
    ).scalars().all()

    return {
        "calls": int(total or 0),
        "success": int(ok or 0),
        "cache_hit": int(cached or 0),
        "success_rate": round((ok or 0) / total * 100, 2) if total else 100.0,
        "avg_latency_ms": int(avg or 0),
        "p95_latency_ms": int(percentile(durs, 0.95)),
    }
