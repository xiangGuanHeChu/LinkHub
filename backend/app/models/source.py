"""外部系统与接口定义：配置化适配层的载体。

新增一个外部系统 = 落两条记录，不改代码。
"""
from __future__ import annotations

from typing import Any

from sqlalchemy import JSON, Boolean, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin


class IntegrationSource(Base, TimestampMixin):
    """外部系统（ERP / CRM / 第三方）。"""

    __tablename__ = "integration_source"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, comment="系统标识")
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    system_type: Mapped[str] = mapped_column(String(32), default="OTHER", comment="ERP/CRM/OTHER")
    base_url: Mapped[str] = mapped_column(String(512), nullable=False)

    # 鉴权抽象：none / api_key / bearer / basic / oauth2
    auth_type: Mapped[str] = mapped_column(String(32), default="none")
    auth_config: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, comment="密钥、token、header 名等")

    headers: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, comment="公共请求头")
    timeout_ms: Mapped[int] = mapped_column(Integer, default=3000)

    # 限流（Lua 令牌桶）
    rate_limit_qps: Mapped[int] = mapped_column(Integer, default=10)
    rate_limit_burst: Mapped[int] = mapped_column(Integer, default=10)

    status: Mapped[str] = mapped_column(String(16), default="enabled")
    description: Mapped[str | None] = mapped_column(Text)


class InterfaceDef(Base, TimestampMixin):
    """接口定义：鉴权 + 字段映射 + 分页策略 + 重试策略，全配置化。"""

    __tablename__ = "interface_def"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    source_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    code: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, comment="接口标识")

    name: Mapped[str] = mapped_column(String(128), nullable=False)
    method: Mapped[str] = mapped_column(String(8), default="GET")
    path: Mapped[str] = mapped_column(String(512), nullable=False)

    # 固定请求参数（query / body 合并）
    request_params: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)

    # 分页策略：
    #   offset -> {strategy,page_param,size_param,start,page_size,max_pages}
    #   page   -> 同上，页码从 1 开始
    #   cursor -> {strategy,cursor_param,size_param,start_cursor,has_more_path,next_cursor_path}
    pagination: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)

    # 响应解析：data_path / total_path / has_more_path / next_cursor_path
    response_parser: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)

    # 字段映射：[{target, source, type, required, default, const, transform}]
    field_mapping: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)

    # 增量同步依据
    primary_key_field: Mapped[str] = mapped_column(String(64), default="id")
    watermark_field: Mapped[str | None] = mapped_column(String(64), comment="如 update_time")
    watermark_format: Mapped[str] = mapped_column(String(32), default="timestamp_ms")

    # 重试：{max_retries, backoff_base_ms, backoff_max_ms, retry_on_status:[...]}
    retry_policy: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)

    dedup_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    status: Mapped[str] = mapped_column(String(16), default="enabled")
    description: Mapped[str | None] = mapped_column(Text)
