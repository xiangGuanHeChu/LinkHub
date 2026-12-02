"""同步引擎：增量水位 + 主键游标 + 断点续跑。

一次 run 的完整生命周期：
  加载配置 -> 抢锁 -> 复用/新建 run -> 计算水位区间 -> 翻页拉取
  -> 去重 -> 映射 -> 批量写入 -> 每页落断点 -> 汇总

「不重复」靠三层：Redis 内容指纹 SETNX、唯一索引、内容哈希比对。
「不漏单」靠两层：水位区间固定快照（续跑不改上界）+ 回退窗口 overlap_seconds。
「可续跑」靠一层：cursor_value 与水位在每页提交时持久化到 sync_run。
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.http_adapter import FetchError, GenericHttpAdapter
from app.adapters.loader import TaskBundle, load_bundle
from app.adapters.mapping import MapError, content_hash, extract_biz_key
from app.core.db import SessionLocal
from app.core.logging import bind_request_id
from app.core.response import AppError, NotFound
from app.core.timeutil import next_run_at, now_watermark, shift_watermark
from app.models.log import ApiCallLog
from app.models.sync import SyncFailRecord, SyncRun, SyncTask
from app.services import deadletter
from app.services.lock import task_lock
from app.services.writer import bulk_upsert, filter_seen, mark_synced

logger = logging.getLogger(__name__)

TERMINAL_OK = ("success", "partial")


@dataclass
class RunSummary:
    run_id: int
    task_code: str
    status: str
    mode: str
    fetched: int
    inserted: int
    updated: int
    skipped: int
    failed: int
    pages: int
    duration_ms: int
    watermark_from: str | None
    watermark_to: str | None
    resumed: bool

    def as_dict(self) -> dict[str, Any]:
        return self.__dict__.copy()


# ---------------------------------------------------------------- 入口
async def run_task(
    task_id: int,
    *,
    trigger: str = "manual",
    request_id: str | None = None,
    force_full: bool = False,
) -> RunSummary:
    rid = bind_request_id(request_id)

    async with SessionLocal() as session:
        bundle = await load_bundle(session, task_id)
        task = bundle.task

        async with task_lock(task.code, rid, ttl=1800) as acquired:
            if not acquired:
                raise AppError(f"任务 {task.code} 正在执行中，请稍后再试", status=409)

            run = await _acquire_run(session, task, trigger, rid)
            resumed = run.resume_count > 0 and run.fetched > 0
            if resumed:
                logger.info("resume run #%s cursor=%s fetched=%s", run.id, run.cursor_value, run.fetched)

            started = time.perf_counter()
            status = "success"
            error_msg = None
            progress: dict[str, Any] = {}      # _execute 每页回填，异常时也能拿到已完成的量
            try:
                await _execute(session, bundle, run, force_full=force_full, progress=progress)
                status = "success" if (progress.get("failed") or 0) == 0 else "partial"
            except Exception as e:  # noqa: BLE001 任何异常都要落成 failed，不能让 run 卡在 running
                status = "failed"
                error_msg = f"{type(e).__name__}: {e}"
                logger.exception("sync task %s failed", task.code)
                await session.rollback()
                await session.refresh(run)     # rollback 会过期全部属性，读之前先刷回来

            duration_ms = int((time.perf_counter() - started) * 1000)
            await session.execute(
                update(SyncRun)
                .where(SyncRun.id == run.id)
                .values(
                    status=status,
                    finished_at=datetime.now(),
                    duration_ms=duration_ms,
                    error_msg=error_msg,
                )
                .execution_options(synchronize_session=False)
            )
            await session.execute(
                update(SyncTask)
                .where(SyncTask.id == task.id)
                .values(
                    last_run_at=datetime.now(),
                    next_run_at=next_run_at(task.cron_expr) if task.status == "enabled" else None,
                )
                .execution_options(synchronize_session=False)
            )
            await session.commit()

            stat = {**run_snapshot(run), **progress}
            logger.info(
                "run #%s %s ok status=%s fetched=%s inserted=%s updated=%s dup=%s failed=%s in %sms",
                run.id, task.code, status, stat["fetched"], stat["inserted"], stat["updated"],
                stat["skipped_dup"], stat["failed"], duration_ms,
            )
            return RunSummary(
                run_id=run.id,
                task_code=task.code,
                status=status,
                mode=stat["mode"],
                fetched=stat["fetched"],
                inserted=stat["inserted"],
                updated=stat["updated"],
                skipped=stat["skipped_dup"],
                failed=stat["failed"],
                pages=stat["pages"],
                duration_ms=duration_ms,
                watermark_from=stat["watermark_from"],
                watermark_to=stat["watermark_to"],
                resumed=resumed,
            )


def run_snapshot(run: SyncRun) -> dict[str, Any]:
    return {
        "mode": run.mode,
        "fetched": run.fetched or 0,
        "inserted": run.inserted or 0,
        "updated": run.updated or 0,
        "skipped_dup": run.skipped_dup or 0,
        "failed": run.failed or 0,
        "pages": run.pages or 0,
        "watermark_from": run.watermark_from,
        "watermark_to": run.watermark_to,
    }


# ---------------------------------------------------------------- run 的创建 / 复用
async def _acquire_run(session: AsyncSession, task: SyncTask, trigger: str, rid: str) -> SyncRun:
    """有未完成的 run 就接着跑（断点续跑），否则新建。"""
    stale = await session.scalar(
        select(SyncRun)
        .where(SyncRun.task_id == task.id, SyncRun.status == "running")
        .order_by(SyncRun.id.desc())
        .limit(1)
    )
    if stale is not None:
        if stale.fetched > 0 or stale.pages > 0:
            stale.resume_count += 1
            stale.trigger_type = "resume"
        stale.request_id = rid
        session.add(stale)
        await session.commit()
        return stale

    last_no = await session.scalar(
        select(SyncRun.run_no).where(SyncRun.task_id == task.id).order_by(SyncRun.run_no.desc()).limit(1)
    )
    run = SyncRun(
        task_id=task.id,
        task_code=task.code,
        run_no=(last_no or 0) + 1,
        trigger_type=trigger,
        request_id=rid,
        status="running",
        mode=task.mode,
        started_at=datetime.now(),
    )
    session.add(run)
    await session.commit()
    await session.refresh(run)
    return run


# ---------------------------------------------------------------- 主循环
async def _execute(
    session: AsyncSession, bundle: TaskBundle, run: SyncRun, *, force_full: bool = False,
    progress: dict[str, Any] | None = None,
) -> None:
    task, iface, source = bundle.task, bundle.iface, bundle.source
    mode = "full" if force_full else task.mode
    progress = progress if progress is not None else {}

    wm_from, wm_to = await _resolve_watermark(session, bundle, run, mode)
    if run.watermark_from != wm_from or run.watermark_to != wm_to:
        run.watermark_from, run.watermark_to, run.mode = wm_from, wm_to, mode
        await session.commit()

    page_size = task.batch_size or 200
    cursor = run.cursor_value
    page_index = 0
    if cursor and run.pages:
        # 续跑时页码仅用于日志，真正定位靠游标
        page_index = run.pages

    # 计数一律走本地变量再落库：写库路径里任何一次 rollback 都会让 ORM 对象过期，
    # 之后在非 await 上下文读 run.fetched 就会炸 MissingGreenlet。
    counters = {
        "fetched": run.fetched or 0,
        "inserted": run.inserted or 0,
        "updated": run.updated or 0,
        "skipped_dup": run.skipped_dup or 0,
        "failed": run.failed or 0,
        "pages": run.pages or 0,
    }
    total_expected = run.total_expected
    progress.update(counters)

    async def _persist_progress() -> None:
        await session.execute(
            update(SyncRun)
            .where(SyncRun.id == run.id)
            .values(**counters, cursor_value=cursor, total_expected=total_expected)
            .execution_options(synchronize_session=False)
        )
        await session.commit()
        progress.update(counters)

    async def on_call(info: dict[str, Any]) -> None:
        async with SessionLocal() as log_session:
            log_session.add(ApiCallLog(**info))
            await log_session.commit()

    async with GenericHttpAdapter(
        source, iface, run_id=run.id, request_id=run.request_id, on_call=on_call
    ) as adapter:
        while True:
            page = await adapter.fetch_page(
                page_index=page_index,
                page_size=page_size,
                cursor=cursor,
                watermark_from=wm_from,
                watermark_to=wm_to,
            )

            if page.total is not None and total_expected is None:
                total_expected = page.total

            stats, written = await _consume_page(session, adapter, bundle, run, page.items)
            counters["fetched"] += len(page.items)
            counters["inserted"] += stats["inserted"]
            counters["updated"] += stats["updated"]
            counters["skipped_dup"] += stats["skipped"]
            counters["failed"] += stats["failed"]
            counters["pages"] += 1

            cursor = _next_cursor(adapter, page, cursor)
            await _persist_progress()
            # 提交成功之后才打去重标记：写失败 / 事务回滚不会留下「已同步」的假象
            await mark_synced(iface.code, written)

            logger.debug(
                "task=%s page=%s items=%s ins=%s upd=%s skip=%s fail=%s cursor=%s",
                task.code, page_index, len(page.items), stats["inserted"], stats["updated"],
                stats["skipped"], stats["failed"], cursor,
            )

            if not page.has_more:
                break
            if total_expected is not None and counters["fetched"] >= total_expected:
                break
            page_index += 1
            if page_index >= (task.max_pages or 5000):
                logger.warning("task %s hit max_pages=%s, stop", task.code, task.max_pages)
                break
            if not page.items:
                break

    # 回填到 ORM 对象，供上层日志与 RunSummary 使用
    for key, value in counters.items():
        setattr(run, key, value)
    run.cursor_value = cursor
    run.total_expected = total_expected


def _next_cursor(adapter: GenericHttpAdapter, page, current: str | None) -> str | None:
    """keyset 用「本页最后一条的源主键」前进；cursor 策略用响应返回的 next_cursor。"""
    strategy = adapter.iface.pagination.strategy
    if strategy == "keyset":
        if not page.items:
            return current
        try:
            return adapter.extract_pk(page.items[-1])
        except FetchError:
            return current
    if strategy == "cursor":
        return page.next_cursor
    return None


# ---------------------------------------------------------------- 单页处理
async def _consume_page(
    session: AsyncSession, adapter: GenericHttpAdapter, bundle: TaskBundle, run: SyncRun,
    raw_items: list[dict[str, Any]],
) -> tuple[dict[str, int], list[tuple[str, str]]]:
    """处理一页数据。

    返回 (统计, 待打去重标记的 [(ext_id, content_hash)])。
    标记由调用方在事务提交之后统一打上，保证「只有真正落库的才算已同步」。
    """
    iface, task = bundle.iface, bundle.task
    result = {"inserted": 0, "updated": 0, "skipped": 0, "failed": 0}
    written: list[tuple[str, str]] = []

    candidates: list[dict[str, Any]] = []
    seen_in_page: set[str] = set()

    for raw in raw_items:
        ext_id: str | None = None
        try:
            ext_id = adapter.extract_pk(raw)
            if ext_id in seen_in_page:      # 上游同页内重复，直接丢
                result["skipped"] += 1
                continue
            seen_in_page.add(ext_id)

            mapped = adapter.map_item(raw)
            candidates.append(
                {
                    "ext_id": ext_id,
                    "payload": mapped,
                    "content_hash": content_hash(mapped),
                    "biz_key": extract_biz_key(mapped),
                    "watermark_value": adapter.extract_watermark(raw),
                }
            )
        except MapError as e:
            result["failed"] += 1
            await deadletter.record(
                session, run_id=run.id, task_code=task.code, interface_code=iface.code,
                ext_id=ext_id, biz_key=None, stage="map", error_type="map_error",
                error_msg=str(e), raw_payload=raw,
            )
        except Exception as e:  # noqa: BLE001
            result["failed"] += 1
            await deadletter.record(
                session, run_id=run.id, task_code=task.code, interface_code=iface.code,
                ext_id=ext_id, biz_key=None, stage="validate", error_type=deadletter.classify(e),
                error_msg=f"{type(e).__name__}: {e}", raw_payload=raw,
            )

    if not candidates:
        return result, written

    # 第一道：Redis 内容指纹前置去重（只读判断，命中即跳过，省掉一次 DB 往返）
    seen = await filter_seen(iface.code, [(c["ext_id"], c["content_hash"]) for c in candidates])
    to_write = [c for c in candidates if c["ext_id"] not in seen]
    result["skipped"] += len(candidates) - len(to_write)

    if not to_write:
        return result, written

    # 第二道 + 第三道：唯一索引兜底 + 内容哈希比对
    try:
        # savepoint 而不是整会话 rollback：整页已写入的数据不能因为一批失败就被抹掉
        async with session.begin_nested():
            stats = await bulk_upsert(
                session,
                interface_code=iface.code,
                source_code=bundle.source.code,
                rows=to_write,
            )
        result["inserted"] += stats.inserted
        result["updated"] += stats.updated
        result["skipped"] += stats.skipped + stats.duplicate
        written = [(c["ext_id"], c["content_hash"]) for c in to_write]
    except Exception as e:  # noqa: BLE001 整批失败 -> 逐条降级，坏数据进死信
        logger.warning("bulk upsert failed (%s), degrade to per-row", e)
        from app.services.idempotent import upsert_record

        for row in to_write:
            try:
                async with session.begin_nested():
                    outcome = await upsert_record(
                        session,
                        interface_code=iface.code,
                        source_code=bundle.source.code,
                        ext_id=row["ext_id"],
                        payload=row["payload"],
                        content_hash=row["content_hash"],
                        biz_key=row["biz_key"],
                        watermark_value=row["watermark_value"],
                    )
                if outcome == "inserted":
                    result["inserted"] += 1
                elif outcome == "updated":
                    result["updated"] += 1
                else:
                    result["skipped"] += 1
                written.append((row["ext_id"], row["content_hash"]))
            except Exception as row_err:  # noqa: BLE001
                # 写失败就不打标记：下一轮同步会重新拉到它，坏数据交给死信重放
                result["failed"] += 1
                await deadletter.record(
                    session, run_id=run.id, task_code=task.code, interface_code=iface.code,
                    ext_id=row["ext_id"], biz_key=row.get("biz_key"), stage="write",
                    error_type=deadletter.classify(row_err),
                    error_msg=f"{type(row_err).__name__}: {row_err}", raw_payload=row["payload"],
                )
    return result, written


# ---------------------------------------------------------------- 水位
async def _resolve_watermark(
    session: AsyncSession, bundle: TaskBundle, run: SyncRun, mode: str
) -> tuple[str | None, str | None]:
    iface, task = bundle.iface, bundle.task

    if run.resume_count > 0 and run.watermark_to:
        # 续跑必须沿用同一上界快照，否则会跳过一个时间窗口
        return run.watermark_from, run.watermark_to

    if mode == "full" or not iface.watermark_field:
        # 全量也记下运行起点时间：下一次增量可以直接从这里续，不必再全量一遍
        if iface.watermark_field:
            return None, now_watermark(iface.watermark_format)
        return None, None

    last_done = await session.scalar(
        select(SyncRun)
        .where(
            SyncRun.task_id == task.id, SyncRun.status.in_(TERMINAL_OK),
            SyncRun.watermark_to.is_not(None),
        )
        .order_by(SyncRun.id.desc())
        .limit(1)
    )
    fmt = iface.watermark_format
    wm_to = now_watermark(fmt)
    if last_done and last_done.watermark_to:
        # 回退一个窗口，覆盖上游事务延迟提交 / 时钟漂移造成的漏单
        wm_from = shift_watermark(last_done.watermark_to, fmt, -abs(task.overlap_seconds))
    else:
        wm_from = None
    return wm_from, wm_to


# ---------------------------------------------------------------- 死信重放
async def replay_failures(ids: list[int], *, request_id: str | None = None) -> dict[str, Any]:
    rid = bind_request_id(request_id)
    success, failed = 0, 0

    from contextlib import AsyncExitStack
    from dataclasses import replace

    from app.adapters.loader import to_interface_config, to_source_config
    from app.models.source import IntegrationSource, InterfaceDef
    from app.services.idempotent import upsert_record

    async def _on_call(info: dict[str, Any]) -> None:
        async with SessionLocal() as log_session:
            log_session.add(ApiCallLog(request_id=rid, **{k: v for k, v in info.items() if k != "request_id"}))
            await log_session.commit()

    async with SessionLocal() as session, AsyncExitStack() as stack:
        # 只取需要的列，避免重放过程中对象过期带来的隐式 IO
        rows = (
            await session.execute(
                select(
                    SyncFailRecord.id,
                    SyncFailRecord.interface_code,
                    SyncFailRecord.ext_id,
                    SyncFailRecord.stage,
                    SyncFailRecord.raw_payload,
                    SyncFailRecord.error_msg,
                ).where(SyncFailRecord.id.in_(ids), SyncFailRecord.status == "pending")
            )
        ).all()

        if not rows:
            raise NotFound("待重放的失败记录")

        adapters: dict[str, tuple[GenericHttpAdapter, str]] = {}

        for rec_id, iface_code, rec_ext_id, stage, raw_payload, prev_msg in rows:
            try:
                if iface_code not in adapters:
                    iface = await session.scalar(
                        select(InterfaceDef).where(InterfaceDef.code == iface_code)
                    )
                    if iface is None:
                        raise LookupError("接口定义已删除")
                    source = await session.get(IntegrationSource, iface.source_id)
                    if source is None:
                        raise LookupError("数据源已删除")
                    cfg = replace(to_interface_config(iface), source_code=source.code)
                    adapters[iface_code] = (
                        await stack.enter_async_context(
                            # 重放同样要落调用日志：否则「回源重取」这个动作在
                            # api_call_log 里查不到，排查死信时看不见上游调用链路
                            GenericHttpAdapter(
                                to_source_config(source), cfg, request_id=rid, on_call=_on_call
                            )
                        ),
                        source.code,
                    )

                adapter, source_code = adapters[iface_code]
                raw = raw_payload or {}

                # 映射/校验阶段失败的，多半是上游脏数据：回源重取最新版本再试一次
                if stage in ("map", "validate", "fetch") and rec_ext_id:
                    fresh = await adapter.fetch_detail(rec_ext_id)
                    if fresh:
                        raw = fresh

                ext_id = adapter.extract_pk(raw)
                mapped = adapter.map_item(raw)

                async with session.begin_nested():      # 单条失败只回滚这一条
                    await upsert_record(
                        session,
                        interface_code=iface_code,
                        source_code=source_code,
                        ext_id=ext_id,
                        payload=mapped,
                        content_hash=content_hash(mapped),
                        biz_key=extract_biz_key(mapped),
                        watermark_value=adapter.extract_watermark(raw),
                    )
                await deadletter.mark_replayed_by_id(session, rec_id, True, prev_msg=prev_msg or "")
                success += 1
            except Exception as e:  # noqa: BLE001
                await deadletter.mark_replayed_by_id(
                    session, rec_id, False, f"{type(e).__name__}: {e}", prev_msg or ""
                )
                failed += 1

        await session.commit()

    return {"replayed": success, "failed": failed, "total": len(ids)}
