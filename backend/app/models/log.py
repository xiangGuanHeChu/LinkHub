"""外部调用日志：可观测性的数据源。"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import JSON, Boolean, DateTime, Index, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class ApiCallLog(Base):
    __tablename__ = "api_call_log"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    request_id: Mapped[str] = mapped_column(String(32), default="-", index=True)
    run_id: Mapped[int | None] = mapped_column(Integer, index=True)
    source_code: Mapped[str] = mapped_column(String(64), default="-", index=True)
    interface_code: Mapped[str] = mapped_column(String(64), default="-", index=True)

    method: Mapped[str] = mapped_column(String(8), default="GET")
    url: Mapped[str] = mapped_column(String(1024))
    http_status: Mapped[int | None] = mapped_column(Integer)
    latency_ms: Mapped[int] = mapped_column(Integer, default=0)
    attempt: Mapped[int] = mapped_column(Integer, default=1)

    items: Mapped[int] = mapped_column(Integer, default=0, comment="本页返回条数")
    response_bytes: Mapped[int] = mapped_column(Integer, default=0)
    success: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    cache_hit: Mapped[bool] = mapped_column(Boolean, default=False, comment="是否走了降级缓存")
    error_msg: Mapped[str | None] = mapped_column(Text)
    params: Mapped[dict | None] = mapped_column(JSON)

    created_at: Mapped[datetime] = mapped_column(DateTime, default=func.now(), index=True)

    __table_args__ = (
        Index("idx_call_source_created", "source_code", "created_at"),
        Index("idx_call_ok_latency", "success", "latency_ms"),
    )
