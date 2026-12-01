"""批量写入层：同步吞吐的关键路径。

逐条 INSERT 在 10 万条量级下会被网络往返拖垮，这里做三件事：
  1. Redis pipeline 批量 SETNX 去重（一次网络往返判完一整页）
  2. 一次 IN 查询捞出已存在的主键，内存里分流 insert / update / skip
  3. executemany 批量写入
"""
from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

from sqlalchemy import bindparam, insert, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.redis import k, redis_client
from app.models.sync import SyncRecord
from app.services.idempotent import Outcome

logger = logging.getLogger(__name__)


def _dedup_key(interface_code: str, ext_id: str, chash: str) -> str:
    # key 里带内容指纹：内容变了就是一个新 key，不会把正常更新误判成重复
    return k("dedup", interface_code, ext_id, chash[:16])


async def filter_seen(interface_code: str, items: list[tuple[str, str]]) -> set[str]:
    """一次 pipeline 查出「内容指纹已落过库」的 ext_id，挡掉绝大多数重复推送。

    这里只读不写：标记是「写库成功之后」才打的（mark_synced）。
    若改成先占位、失败再归还，进程被杀或事务回滚时标记会残留，
    下一轮同步就会把这些记录当成「已处理」跳过 —— 那是真丢数据。
    """
    if not items:
        return set()
    pipe = redis_client.pipeline(transaction=False)
    for ext_id, chash in items:
        pipe.exists(_dedup_key(interface_code, ext_id, chash))
    results = await pipe.execute()
    return {ext_id for (ext_id, _), hit in zip(items, results, strict=False) if hit}


async def mark_synced(
    interface_code: str, items: list[tuple[str, str]], ttl: int | None = None
) -> None:
    """写库提交成功后再打去重标记。"""
    if not items:
        return
    ttl = ttl or settings.dedup_ttl_seconds
    pipe = redis_client.pipeline(transaction=False)
    for ext_id, chash in items:
        pipe.set(_dedup_key(interface_code, ext_id, chash), "1", ex=ttl)
    try:
        await pipe.execute()
    except Exception:  # noqa: BLE001 标记失败只影响性能（退化为查库比对），不影响正确性
        logger.warning("mark dedup keys failed for %s", interface_code, exc_info=True)


class BulkStats:
    def __init__(self) -> None:
        self.inserted = 0
        self.updated = 0
        self.skipped = 0
        self.duplicate = 0
        self.failed = 0

    def as_dict(self) -> dict[str, int]:
        return {
            "inserted": self.inserted,
            "updated": self.updated,
            "skipped": self.skipped,
            "duplicate": self.duplicate,
            "failed": self.failed,
        }


async def bulk_upsert(
    session: AsyncSession,
    *,
    interface_code: str,
    source_code: str,
    rows: list[dict[str, Any]],
) -> BulkStats:
    """rows: [{ext_id, payload, content_hash, biz_key, watermark_value}]"""
    stats = BulkStats()
    if not rows:
        return stats

    ext_ids = [r["ext_id"] for r in rows]
    existing = {
        r.ext_id: r
        for r in (
            await session.execute(
                select(SyncRecord.ext_id, SyncRecord.id, SyncRecord.content_hash).where(
                    SyncRecord.interface_code == interface_code, SyncRecord.ext_id.in_(ext_ids)
                )
            )
        ).all()
    }

    to_insert: list[dict[str, Any]] = []
    to_update: list[dict[str, Any]] = []
    now = datetime.now()

    for r in rows:
        old = existing.get(r["ext_id"])
        if old is None:
            to_insert.append(
                {
                    "interface_code": interface_code,
                    "source_code": source_code,
                    "ext_id": r["ext_id"],
                    "payload": r["payload"],
                    "content_hash": r["content_hash"],
                    "biz_key": r.get("biz_key"),
                    "watermark_value": r.get("watermark_value"),
                    "synced_at": now,
                    "created_at": now,
                    "updated_at": now,
                }
            )
        elif old.content_hash == r["content_hash"]:
            stats.skipped += 1
        else:
            to_update.append(
                {
                    "b_id": old.id,
                    "payload": r["payload"],
                    "content_hash": r["content_hash"],
                    "biz_key": r.get("biz_key"),
                    "watermark_value": r.get("watermark_value"),
                    "synced_at": now,
                }
            )

    if to_insert:
        try:
            # savepoint 包住整批：失败只回滚这一批，不影响本页已写入的数据与 run 计数
            async with session.begin_nested():
                await session.execute(insert(SyncRecord), to_insert)
            stats.inserted += len(to_insert)
        except IntegrityError:
            logger.warning("bulk insert conflict on %s, falling back to row-by-row", interface_code)
            for item in to_insert:
                try:
                    async with session.begin_nested():
                        await session.execute(insert(SyncRecord).values(**item))
                    stats.inserted += 1
                except IntegrityError:
                    # 唯一索引兜住了：这条是并发重复推送
                    stats.duplicate += 1

    if to_update:
        stmt = (
            update(SyncRecord)
            .where(SyncRecord.id == bindparam("b_id"))
            .execution_options(synchronize_session=False)   # executemany 批量更新无法同步 ORM 状态
        )
        await session.execute(stmt, to_update)
        stats.updated += len(to_update)

    return stats
