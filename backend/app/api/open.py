"""标准内部开放 API：把各外部系统收敛成一致的查询契约。

业务方不需要知道数据来自 ERP 还是 CRM，也不用关心字段差异——
统一入口、统一分页、统一字段命名。
"""
from __future__ import annotations

from fastapi import APIRouter, Query
from sqlalchemy import func, or_, select

from app.api.deps import OpenDep, SessionDep
from app.core.response import NotFound, ok, page
from app.models.source import InterfaceDef
from app.models.sync import SyncRecord

router = APIRouter(tags=["open"], prefix="/open/v1")


@router.get("/datasets")
async def datasets(_: OpenDep, session: SessionDep):
    """可用的标准数据集清单，供接入方自助发现。"""
    rows = (
        await session.execute(
            select(InterfaceDef.code, InterfaceDef.name, InterfaceDef.description).where(
                InterfaceDef.status == "enabled"
            )
        )
    ).all()
    counts = dict(
        (await session.execute(select(SyncRecord.interface_code, func.count(SyncRecord.id)).group_by(SyncRecord.interface_code))).all()
    )
    return ok(
        [
            {
                "dataset": code,
                "name": name,
                "description": desc,
                "records": int(counts.get(code, 0)),
            }
            for code, name, desc in rows
        ]
    )


@router.get("/{interface_code}/records")
async def list_dataset_records(
    _: OpenDep,
    session: SessionDep,
    interface_code: str,
    keyword: str | None = Query(None, description="按业务键模糊搜索"),
    updated_since: str | None = Query(None, description="按水位过滤，ISO 或时间戳"),
    page_no: int = Query(1, ge=1, alias="page"),
    size: int = Query(20, ge=1, le=200),
):
    iface = await session.scalar(select(InterfaceDef).where(InterfaceDef.code == interface_code))
    if iface is None:
        raise NotFound(f"数据集 {interface_code}")

    where = [SyncRecord.interface_code == interface_code]
    if keyword:
        like = f"%{keyword}%"
        where.append(
            or_(
                SyncRecord.ext_id.like(like),
                SyncRecord.biz_key.like(like),
                func.json_unquote(func.json_extract(SyncRecord.payload, "$.name")).like(like),
            )
        )
    if updated_since:
        where.append(SyncRecord.watermark_value >= updated_since)

    total = await session.scalar(select(func.count()).select_from(SyncRecord).where(*where)) or 0
    rows = (
        await session.execute(
            select(SyncRecord)
            .where(*where)
            .order_by(SyncRecord.id.desc())
            .offset((page_no - 1) * size)
            .limit(size)
        )
    ).scalars().all()

    items = [{**r.payload, "_ext_id": r.ext_id, "_synced_at": r.synced_at.strftime("%Y-%m-%d %H:%M:%S")} for r in rows]
    return ok(page(items, int(total), page_no, size))


@router.get("/{interface_code}/records/{ext_id}")
async def get_dataset_record(_: OpenDep, session: SessionDep, interface_code: str, ext_id: str):
    r = await session.scalar(
        select(SyncRecord).where(
            SyncRecord.interface_code == interface_code, SyncRecord.ext_id == ext_id
        )
    )
    if r is None:
        raise NotFound("记录")
    return ok({**r.payload, "_ext_id": r.ext_id, "_synced_at": r.synced_at.strftime("%Y-%m-%d %H:%M:%S")})
