"""死信处理：单条失败不阻塞整批，落库后支持一键重放。"""
from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.sync import SyncFailRecord

logger = logging.getLogger(__name__)


def classify(exc: Exception) -> str:
    name = type(exc).__name__
    mapping = {
        "MapError": "map_error",
        "FetchError": "fetch_error",
        "ValidationError": "validate_error",
        "IntegrityError": "conflict",
        "TimeoutError": "timeout",
    }
    return mapping.get(name, "unknown")


async def record(
    session: AsyncSession,
    *,
    run_id: int | None,
    task_code: str,
    interface_code: str,
    ext_id: str | None,
    biz_key: str | None,
    stage: str,
    error_type: str,
    error_msg: str,
    raw_payload: dict[str, Any] | None,
) -> SyncFailRecord | None:
    # 同一条数据反复失败时只保留一条 pending：否则每轮同步都新增一行，
    # 死信表会被同一批脏数据淹没，一键重放也会重复处理。
    if ext_id:
        hit = await session.execute(
            update(SyncFailRecord)
            .where(
                SyncFailRecord.interface_code == interface_code,
                SyncFailRecord.ext_id == ext_id,
                SyncFailRecord.stage == stage,
                SyncFailRecord.status == "pending",
            )
            .values(
                run_id=run_id,
                biz_key=biz_key,
                error_type=error_type,
                error_msg=error_msg[:2000],
                raw_payload=raw_payload,
            )
            .execution_options(synchronize_session=False)
        )
        if hit.rowcount:
            return None

    rec = SyncFailRecord(
        run_id=run_id,
        task_code=task_code,
        interface_code=interface_code,
        ext_id=ext_id,
        biz_key=biz_key,
        stage=stage,
        error_type=error_type,
        error_msg=error_msg[:2000],
        raw_payload=raw_payload,
        status="pending",
    )
    session.add(rec)
    logger.debug("deadletter <- %s/%s stage=%s err=%s", interface_code, ext_id, stage, error_msg[:120])
    return rec


async def mark_replayed_by_id(
    session: AsyncSession, rec_id: int, success: bool, msg: str = "", prev_msg: str = ""
) -> None:
    """重放结果回写。

    走 UPDATE 语句而不是改 ORM 对象：重放过程中会用到 savepoint 回滚，
    ORM 对象可能已过期，直接读属性会触发隐式同步 IO 报 MissingGreenlet。
    """
    tail = "[replayed ok]" if success else f"[replay failed] {msg}"
    new_msg = f"{prev_msg}\n{tail}"[:2000] if prev_msg else tail[:2000]
    await session.execute(
        update(SyncFailRecord)
        .where(SyncFailRecord.id == rec_id)
        .values(
            retry_count=SyncFailRecord.retry_count + 1,
            last_replay_at=datetime.now(),
            status="success" if success else "pending",
            error_msg=new_msg,
        )
        .execution_options(synchronize_session=False)
    )
