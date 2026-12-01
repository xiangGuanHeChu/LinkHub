"""定时调度器：扫描到期任务并触发同步。

没有引入 APScheduler / Celery，是因为这里只需要「按 cron 扫描 + 分布式锁防重」，
自研的循环只有几十行，可观测、可调试，也不用为单机场景引入 broker。
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime

from sqlalchemy import or_, select

from app.core.config import settings
from app.core.db import SessionLocal
from app.core.timeutil import next_run_at
from app.models.source import InterfaceDef
from app.models.sync import SyncTask
from app.services import reconcile as reconcile_svc
from app.services import sync_service

logger = logging.getLogger(__name__)


class Scheduler:
    def __init__(self, max_concurrency: int = 3, reconcile_interval: int = 1800):
        self._stop = asyncio.Event()
        self._tasks: set[asyncio.Task] = set()
        self._sem = asyncio.Semaphore(max_concurrency)
        self._loops: list[asyncio.Task] = []
        self.reconcile_interval = reconcile_interval

    async def start(self) -> None:
        self._stop.clear()
        self._loops = [
            asyncio.create_task(self._scan_loop(), name="scheduler-scan"),
            asyncio.create_task(self._reconcile_loop(), name="scheduler-reconcile"),
        ]
        logger.info("scheduler started (scan=%.1fs, reconcile=%ss)", settings.scheduler_scan_interval, self.reconcile_interval)

    async def stop(self) -> None:
        self._stop.set()
        for t in self._loops:
            t.cancel()
        for t in self._tasks:
            t.cancel()
        await asyncio.gather(*self._loops, *self._tasks, return_exceptions=True)
        logger.info("scheduler stopped")

    # ---------------- 扫描 ----------------
    async def _scan_loop(self) -> None:
        while not self._stop.is_set():
            try:
                await self._scan_once()
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001
                logger.exception("scheduler scan failed")
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=settings.scheduler_scan_interval)
            except TimeoutError:
                continue

    async def _scan_once(self) -> None:
        now = datetime.now()
        async with SessionLocal() as session:
            due = (
                await session.execute(
                    select(SyncTask)
                    .where(
                        SyncTask.status == "enabled",
                        or_(SyncTask.next_run_at.is_(None), SyncTask.next_run_at <= now),
                    )
                    .limit(20)
                )
            ).scalars().all()

            for task in due:
                # 先推进 next_run_at 再派发，避免下一轮扫描重复捞到同一个任务
                task.next_run_at = next_run_at(task.cron_expr, now)
                await session.commit()
                self._spawn(task.id, task.code)

    def _spawn(self, task_id: int, task_code: str) -> None:
        async def _runner() -> None:
            async with self._sem:
                try:
                    await sync_service.run_task(task_id, trigger="schedule")
                except Exception as e:  # noqa: BLE001
                    logger.warning("scheduled task %s skipped/failed: %s", task_code, e)

        t = asyncio.create_task(_runner(), name=f"sync-{task_code}")
        self._tasks.add(t)
        t.add_done_callback(self._tasks.discard)

    # ---------------- 对账 ----------------
    async def _reconcile_loop(self) -> None:
        while not self._stop.is_set():
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=self.reconcile_interval)
                break
            except TimeoutError:
                pass
            try:
                async with SessionLocal() as session:
                    rows = (
                        await session.execute(
                            select(SyncTask.id, SyncTask.code).where(SyncTask.status == "enabled").limit(30)
                        )
                    ).all()
                    for task_id, code in rows:
                        try:
                            await reconcile_svc.reconcile_task(session, task_id)
                        except Exception as e:  # noqa: BLE001
                            logger.warning("reconcile %s failed: %s", code, e)
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001
                logger.exception("reconcile loop failed")


scheduler = Scheduler()
