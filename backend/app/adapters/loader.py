"""把 ORM 记录加载成适配层配置快照。"""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.config import (
    InterfaceConfig,
    PaginationConfig,
    ResponseConfig,
    RetryConfig,
    SourceConfig,
)
from app.core.response import NotFound
from app.models.source import IntegrationSource, InterfaceDef
from app.models.sync import SyncTask


def to_source_config(o: IntegrationSource) -> SourceConfig:
    return SourceConfig(
        code=o.code,
        name=o.name,
        base_url=o.base_url,
        auth_type=o.auth_type or "none",
        auth_config=o.auth_config or {},
        headers=o.headers or {},
        timeout_ms=o.timeout_ms or 3000,
        rate_limit_qps=o.rate_limit_qps or 10,
        rate_limit_burst=o.rate_limit_burst or 10,
    )


def to_interface_config(o: InterfaceDef) -> InterfaceConfig:
    # ORM 里响应解析字段叫 response_parser
    return InterfaceConfig(
        code=o.code,
        name=o.name,
        source_code="",
        method=o.method or "GET",
        path=o.path,
        request_params=o.request_params or {},
        pagination=PaginationConfig.from_dict(o.pagination),
        response=ResponseConfig.from_dict(o.response_parser),
        field_mapping=o.field_mapping or [],
        primary_key_field=o.primary_key_field or "id",
        watermark_field=o.watermark_field,
        watermark_format=o.watermark_format or "timestamp_ms",
        retry=RetryConfig.from_dict(o.retry_policy),
        dedup_enabled=bool(o.dedup_enabled),
    )


class TaskBundle:
    """任务运行所需的三件套，一次性从库里读出来。"""

    def __init__(self, task: SyncTask, iface: InterfaceDef, source: IntegrationSource):
        self.task = task
        self.iface_orm = iface
        self.source_orm = source
        self.source = to_source_config(source)
        isc = to_interface_config(iface)
        # 补上 source_code（接口配置里需要）
        from dataclasses import replace

        self.iface = replace(isc, source_code=source.code)


async def load_bundle(session: AsyncSession, task_id: int) -> TaskBundle:
    task = await session.get(SyncTask, task_id)
    if task is None:
        raise NotFound("同步任务")
    iface = await session.get(InterfaceDef, task.interface_id)
    if iface is None:
        raise NotFound("接口定义")
    source = await session.get(IntegrationSource, iface.source_id)
    if source is None:
        raise NotFound("数据源")
    return TaskBundle(task, iface, source)


async def load_bundle_by_code(session: AsyncSession, task_code: str) -> TaskBundle:
    task = await session.scalar(select(SyncTask).where(SyncTask.code == task_code))
    if task is None:
        raise NotFound("同步任务")
    return await load_bundle(session, task.id)
