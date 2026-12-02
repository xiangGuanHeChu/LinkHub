from __future__ import annotations

import logging
import time

from fastapi import APIRouter

from app.adapters.http_adapter import GenericHttpAdapter
from app.adapters.loader import to_interface_config, to_source_config
from app.api.deps import AdminDep, SessionDep
from app.core.redis import k, redis_client
from app.core.response import Conflict, NotFound, ok, page
from app.models.source import IntegrationSource, InterfaceDef
from app.models.sync import SyncTask
from app.schemas.source import SourceIn
from sqlalchemy import func, select

logger = logging.getLogger(__name__)
router = APIRouter(tags=["source"], dependencies=[])


@router.get("/sources")
async def list_sources(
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
        where.append((IntegrationSource.code.like(like)) | (IntegrationSource.name.like(like)))
    if status:
        where.append(IntegrationSource.status == status)

    total = await session.scalar(select(func.count()).select_from(IntegrationSource).where(*where)) or 0

    rows = (
        await session.execute(
            select(IntegrationSource)
            .where(*where)
            .order_by(IntegrationSource.id.desc())
            .offset((page_no - 1) * size)
            .limit(size)
        )
    ).scalars().all()

    iface_counts = dict(
        (
            await session.execute(
                select(InterfaceDef.source_id, func.count(InterfaceDef.id)).group_by(InterfaceDef.source_id)
            )
        ).all()
    )

    items = [
        {
            "id": s.id,
            "code": s.code,
            "name": s.name,
            "systemType": s.system_type,
            "baseUrl": s.base_url,
            "authType": s.auth_type,
            "authConfig": s.auth_config,
            "headers": s.headers,
            "timeoutMs": s.timeout_ms,
            "rateLimitQps": s.rate_limit_qps,
            "rateLimitBurst": s.rate_limit_burst,
            "status": s.status,
            "description": s.description,
            "interfaceCount": iface_counts.get(s.id, 0),
            "createdAt": s.created_at.strftime("%Y-%m-%d %H:%M:%S") if s.created_at else None,
        }
        for s in rows
    ]
    return ok(page(items, int(total), page_no, size))


@router.get("/sources/options")
async def source_options(_: AdminDep, session: SessionDep):
    rows = (await session.execute(select(IntegrationSource).order_by(IntegrationSource.id))).scalars().all()
    return ok([{"label": s.name, "value": s.id, "code": s.code} for s in rows])


@router.post("/sources")
async def create_source(_: AdminDep, session: SessionDep, body: SourceIn):
    exists = await session.scalar(select(IntegrationSource).where(IntegrationSource.code == body.code))
    if exists:
        raise Conflict(f"数据源标识 {body.code} 已存在")
    obj = IntegrationSource(**body.model_dump())
    session.add(obj)
    await session.commit()
    await session.refresh(obj)
    return ok({"id": obj.id})


@router.put("/sources/{source_id}")
async def update_source(_: AdminDep, session: SessionDep, source_id: int, body: SourceIn):
    obj = await session.get(IntegrationSource, source_id)
    if obj is None:
        raise NotFound("数据源")
    dup = await session.scalar(
        select(IntegrationSource).where(
            IntegrationSource.code == body.code, IntegrationSource.id != source_id
        )
    )
    if dup:
        raise Conflict(f"数据源标识 {body.code} 已被占用")
    for kk, vv in body.model_dump().items():
        setattr(obj, kk, vv)
    await session.commit()
    return ok({"id": source_id})


@router.delete("/sources/{source_id}")
async def delete_source(_: AdminDep, session: SessionDep, source_id: int):
    obj = await session.get(IntegrationSource, source_id)
    if obj is None:
        raise NotFound("数据源")
    used = await session.scalar(
        select(func.count()).select_from(InterfaceDef).where(InterfaceDef.source_id == source_id)
    )
    if used:
        raise Conflict(f"该数据源下还有 {used} 个接口定义，请先删除接口")
    await session.delete(obj)
    await session.commit()
    return ok({"id": source_id})


@router.post("/sources/{source_id}/test")
async def test_source(_: AdminDep, session: SessionDep, source_id: int):
    """连通性探测：挑该源下第一个接口拉一页，验证鉴权与地址。"""
    source = await session.get(IntegrationSource, source_id)
    if source is None:
        raise NotFound("数据源")

    iface = await session.scalar(
        select(InterfaceDef).where(InterfaceDef.source_id == source_id).limit(1)
    )
    if iface is None:
        return ok(
            {"reachable": False, "latencyMs": 0, "httpStatus": None,
             "message": "该数据源下还没有接口定义，无法探测"}
        )

    cfg = to_interface_config(iface)
    from dataclasses import replace

    cfg = replace(cfg, source_code=source.code, retry=type(cfg.retry)(max_retries=0))

    started = time.perf_counter()
    async with GenericHttpAdapter(to_source_config(source), cfg) as adapter:
        try:
            result = await adapter.fetch_page(0, 1)
            latency_ms = int((time.perf_counter() - started) * 1000)
            return ok(
                {
                    "reachable": True,
                    "latencyMs": latency_ms,
                    "httpStatus": 200,
                    "message": "连通正常",
                    "sample": result.items[0] if result.items else None,
                    "total": result.total,
                }
            )
        except Exception as e:  # noqa: BLE001
            latency_ms = int((time.perf_counter() - started) * 1000)
            return ok(
                {
                    "reachable": False,
                    "latencyMs": latency_ms,
                    "httpStatus": getattr(e, "http_status", None),
                    "message": f"{type(e).__name__}: {e}",
                }
            )


@router.get("/sources/{source_id}/interfaces")
async def source_interfaces(_: AdminDep, session: SessionDep, source_id: int):
    rows = (
        await session.execute(select(InterfaceDef).where(InterfaceDef.source_id == source_id))
    ).scalars().all()
    return ok([{"label": i.name, "value": i.id, "code": i.code} for i in rows])


@router.get("/sources/rate-limit")
async def rate_limit_status(_: AdminDep, session: SessionDep):
    """当前各数据源令牌桶余量，用于前端展示实时限流状态。"""
    sources = (await session.execute(select(IntegrationSource))).scalars().all()
    out = []
    for s in sources:
        tokens = await redis_client.hget(k("rl", s.code), "tokens")
        out.append(
            {
                "code": s.code,
                "name": s.name,
                "qps": s.rate_limit_qps,
                "burst": s.rate_limit_burst,
                "tokens": float(tokens) if tokens else float(s.rate_limit_burst),
            }
        )
    return ok(out)
