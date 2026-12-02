from __future__ import annotations

from datetime import datetime, timedelta

from fastapi import APIRouter
from sqlalchemy import case, func, or_, select

from app.api.deps import AdminDep, SessionDep
from app.core.response import ok, page
from app.models.log import ApiCallLog
from app.services.metrics import call_stats, percentile

router = APIRouter(tags=["call"])


@router.get("/calls")
async def list_calls(
    _: AdminDep,
    session: SessionDep,
    source_code: str | None = None,
    interface_code: str | None = None,
    run_id: int | None = None,
    request_id: str | None = None,
    success: bool | None = None,
    keyword: str | None = None,
    page_no: int = 1,
    size: int = 20,
):
    where = []
    if source_code:
        where.append(ApiCallLog.source_code == source_code)
    if interface_code:
        where.append(ApiCallLog.interface_code == interface_code)
    if run_id:
        where.append(ApiCallLog.run_id == run_id)
    if request_id:
        where.append(ApiCallLog.request_id == request_id)
    if success is not None:
        where.append(ApiCallLog.success == success)
    if keyword:
        # 前端「URL / request_id」搜索框：同时匹配 URL、request_id 与错误信息
        like = f"%{keyword}%"
        where.append(
            or_(
                ApiCallLog.url.like(like),
                ApiCallLog.request_id.like(like),
                ApiCallLog.error_msg.like(like),
            )
        )

    total = await session.scalar(select(func.count()).select_from(ApiCallLog).where(*where)) or 0
    rows = (
        await session.execute(
            select(ApiCallLog)
            .where(*where)
            .order_by(ApiCallLog.id.desc())
            .offset((page_no - 1) * size)
            .limit(size)
        )
    ).scalars().all()

    return ok(
        page(
            [
                {
                    "id": c.id,
                    "requestId": c.request_id,
                    "runId": c.run_id,
                    "sourceCode": c.source_code,
                    "interfaceCode": c.interface_code,
                    "method": c.method,
                    "url": c.url,
                    "httpStatus": c.http_status,
                    "latencyMs": c.latency_ms,
                    "attempt": c.attempt,
                    "success": c.success,
                    "cacheHit": c.cache_hit,
                    "errorMsg": c.error_msg,
                    "params": c.params,
                    "createdAt": c.created_at.strftime("%Y-%m-%d %H:%M:%S") if c.created_at else None,
                }
                for c in rows
            ],
            int(total),
            page_no,
            size,
        )
    )


@router.get("/calls/stats")
async def stats(_: AdminDep, session: SessionDep, source_code: str | None = None, hours: int = 24):
    return ok(await call_stats(session, source_code, hours))


@router.get("/calls/latency")
async def latency_distribution(_: AdminDep, session: SessionDep, hours: int = 24):
    """耗时分布：给前端画直方图，同时暴露 P95 / P99。"""
    since = datetime.now() - timedelta(hours=hours)
    durs = (
        await session.execute(
            select(ApiCallLog.latency_ms).where(ApiCallLog.created_at >= since).limit(20000)
        )
    ).scalars().all()

    buckets = [(0, 50), (50, 100), (100, 200), (200, 500), (500, 1000), (1000, 3000), (3000, 999999)]
    hist = []
    for lo, hi in buckets:
        cnt = sum(1 for d in durs if lo <= d < hi)
        label = f"{lo}-{hi}ms" if hi < 999999 else f"{lo}ms+"
        hist.append({"label": label, "count": cnt})

    return ok(
        {
            "histogram": hist,
            "p50": int(percentile(durs, 0.5)),
            "p95": int(percentile(durs, 0.95)),
            "p99": int(percentile(durs, 0.99)),
            "max": int(max(durs)) if durs else 0,
            "samples": len(durs),
        }
    )


@router.get("/calls/sources")
async def per_source(_: AdminDep, session: SessionDep, hours: int = 24):
    since = datetime.now() - timedelta(hours=hours)
    rows = (
        await session.execute(
            select(
                ApiCallLog.source_code,
                func.count(ApiCallLog.id),
                func.sum(case((ApiCallLog.success.is_(True), 1), else_=0)),
                func.avg(ApiCallLog.latency_ms),
                func.sum(case((ApiCallLog.cache_hit.is_(True), 1), else_=0)),
            )
            .where(ApiCallLog.created_at >= since)
            .group_by(ApiCallLog.source_code)
        )
    ).all()
    return ok(
        [
            {
                "sourceCode": code,
                "calls": int(total or 0),
                "success": int(ok_cnt or 0),
                "successRate": round((ok_cnt or 0) / total * 100, 2) if total else 0,
                "avgLatencyMs": int(avg or 0),
                "cacheHit": int(cached or 0),
            }
            for code, total, ok_cnt, avg, cached in rows
        ]
    )
