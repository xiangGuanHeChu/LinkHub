"""对账：比对源系统与本地落地的条数，差异即告警。

为什么需要：同步链路的失败可能静默发生——比如上游把数据删了、或者某段时间窗口
因为时钟漂移被跳过。条数对账是最便宜、最有效的一致性兜底。
"""
from __future__ import annotations

import json
import logging
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.http_adapter import GenericHttpAdapter
from app.adapters.loader import load_bundle, to_source_config
from app.core.redis import k, redis_client
from app.models.sync import SyncRecord

logger = logging.getLogger(__name__)

HISTORY_KEY = k("reconcile", "history")
ALERT_KEY = k("reconcile", "alert")


async def reconcile_task(session: AsyncSession, task_id: int) -> dict:
    bundle = await load_bundle(session, task_id)
    iface = bundle.iface

    local_count = await session.scalar(
        select(func.count()).select_from(SyncRecord).where(SyncRecord.interface_code == iface.code)
    ) or 0

    source_total: int | None = None
    error: str | None = None

    async with GenericHttpAdapter(bundle.source, iface) as adapter:
        try:
            page = await adapter.fetch_page(0, 1)
            source_total = page.total
            if source_total is None:
                error = "源接口未返回 total，无法做全量比对"
        except Exception as e:  # noqa: BLE001
            error = f"{type(e).__name__}: {e}"

    diff = (source_total - int(local_count)) if source_total is not None else None
    consistent = diff == 0 if diff is not None else None

    result = {
        "taskId": task_id,
        "taskCode": bundle.task.code,
        "interfaceCode": iface.code,
        "sourceTotal": source_total,
        "localTotal": int(local_count),
        "diff": diff,
        "consistent": consistent,
        "status": "ok" if consistent else ("unknown" if consistent is None else "mismatch"),
        "error": error,
        "checkedAt": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }

    payload = json.dumps(result, ensure_ascii=False)
    await redis_client.lpush(HISTORY_KEY, payload)
    await redis_client.ltrim(HISTORY_KEY, 0, 99)

    if consistent is False:
        logger.warning(
            "对账不一致 task=%s source=%s local=%s diff=%s", bundle.task.code, source_total, local_count, diff
        )
        await redis_client.set(
            ALERT_KEY, json.dumps({"taskCode": bundle.task.code, "diff": diff, "at": result["checkedAt"]}, ensure_ascii=False), ex=86400
        )

    return result


async def history(limit: int = 20) -> list[dict]:
    raws = await redis_client.lrange(HISTORY_KEY, 0, limit - 1)
    return [json.loads(r) for r in raws]


async def latest_alert() -> dict | None:
    raw = await redis_client.get(ALERT_KEY)
    return json.loads(raw) if raw else None
