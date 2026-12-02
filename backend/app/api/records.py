from __future__ import annotations

from fastapi import APIRouter, Query
from sqlalchemy import func, or_, select

from app.api.deps import AdminDep, SessionDep
from app.core.response import NotFound, ok, page
from app.models.source import InterfaceDef
from app.models.sync import SyncRecord

router = APIRouter(tags=["record"])


@router.get("/records")
async def list_records(
    _: AdminDep,
    session: SessionDep,
    interface_code: str | None = None,
    keyword: str | None = None,
    page_no: int = 1,
    size: int = 20,
):
    where = []
    if interface_code:
        where.append(SyncRecord.interface_code == interface_code)
    if keyword:
        like = f"%{keyword}%"
        where.append(
            or_(
                SyncRecord.ext_id.like(like),
                SyncRecord.biz_key.like(like),
                func.json_unquote(func.json_extract(SyncRecord.payload, "$.name")).like(like),
                func.json_unquote(func.json_extract(SyncRecord.payload, "$.code")).like(like),
            )
        )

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

    return ok(
        page(
            [
                {
                    "id": r.id,
                    "interfaceCode": r.interface_code,
                    "sourceCode": r.source_code,
                    "extId": r.ext_id,
                    "bizKey": r.biz_key,
                    "payload": r.payload,
                    "contentHash": r.content_hash,
                    "watermarkValue": r.watermark_value,
                    "syncedAt": r.synced_at.strftime("%Y-%m-%d %H:%M:%S") if r.synced_at else None,
                    "createdAt": r.created_at.strftime("%Y-%m-%d %H:%M:%S") if r.created_at else None,
                }
                for r in rows
            ],
            int(total),
            page_no,
            size,
        )
    )


@router.get("/records/counts")
async def record_counts(_: AdminDep, session: SessionDep):
    rows = (
        await session.execute(
            select(SyncRecord.interface_code, func.count(SyncRecord.id)).group_by(SyncRecord.interface_code)
        )
    ).all()
    return ok([{"interfaceCode": c, "count": int(n)} for c, n in rows])


@router.get("/records/{record_id}")
async def get_record(_: AdminDep, session: SessionDep, record_id: int):
    r = await session.get(SyncRecord, record_id)
    if r is None:
        raise NotFound("数据记录")
    return ok(
        {
            "id": r.id,
            "interfaceCode": r.interface_code,
            "sourceCode": r.source_code,
            "extId": r.ext_id,
            "bizKey": r.biz_key,
            "payload": r.payload,
            "contentHash": r.content_hash,
            "watermarkValue": r.watermark_value,
            "syncedAt": r.synced_at.strftime("%Y-%m-%d %H:%M:%S") if r.synced_at else None,
        }
    )
