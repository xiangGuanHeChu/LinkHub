"""幂等去重：Redis SETNX 前置拦 + MySQL 唯一索引兜底。

两级设计的原因：
  - Redis 挡住绝大多数重复推送，避免无谓的 DB 往返；
  - 但 Redis 是缓存，key 会过期、实例会挂，唯一索引才是最终保障。
    两者叠加后即使 Redis 全挂，重复数据也进不了库。
"""
from __future__ import annotations

import logging

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.redis import k, redis_client
from app.models.sync import SyncRecord

logger = logging.getLogger(__name__)


def _dedup_key(interface_code: str, ext_id: str) -> str:
    return k("dedup", interface_code, ext_id)


async def claim(interface_code: str, ext_id: str, ttl: int | None = None) -> bool:
    """抢占去重标记。True = 首次出现可继续写；False = 重复。"""
    key = _dedup_key(interface_code, ext_id)
    got = await redis_client.set(key, "1", nx=True, ex=ttl or settings.dedup_ttl_seconds)
    return bool(got)


async def release(interface_code: str, ext_id: str) -> None:
    """写库失败时释放标记，否则该条永远被误判为重复。"""
    try:
        await redis_client.delete(_dedup_key(interface_code, ext_id))
    except Exception:  # noqa: BLE001
        logger.debug("dedup release failed", exc_info=True)


class Outcome:
    INSERTED = "inserted"
    UPDATED = "updated"
    SKIPPED = "skipped"        # 内容哈希一致，无变化
    DUPLICATE = "duplicate"    # 唯一索引拦下
    FAILED = "failed"


async def upsert_record(
    session: AsyncSession,
    *,
    interface_code: str,
    source_code: str,
    ext_id: str,
    payload: dict,
    content_hash: str,
    biz_key: str | None,
    watermark_value: str | None,
) -> str:
    found = (
        await session.execute(
            select(SyncRecord.id, SyncRecord.content_hash).where(
                SyncRecord.interface_code == interface_code, SyncRecord.ext_id == ext_id
            )
        )
    ).first()

    if found is None:
        try:
            # 用 savepoint 而不是整会话 rollback：整会话回滚会让 run 的计数对象过期
            async with session.begin_nested():
                session.add(
                    SyncRecord(
                        interface_code=interface_code,
                        source_code=source_code,
                        ext_id=ext_id,
                        payload=payload,
                        content_hash=content_hash,
                        biz_key=biz_key,
                        watermark_value=watermark_value,
                    )
                )
                await session.flush()
            return Outcome.INSERTED
        except IntegrityError:
            # 并发下别的 worker 抢先插入，唯一索引兜住了
            return Outcome.DUPLICATE

    if found.content_hash == content_hash:
        return Outcome.SKIPPED

    await session.execute(
        update(SyncRecord)
        .where(SyncRecord.id == found.id)
        .values(
            payload=payload,
            content_hash=content_hash,
            biz_key=biz_key,
            watermark_value=watermark_value,
            synced_at=func.now(),
        )
    )
    return Outcome.UPDATED
