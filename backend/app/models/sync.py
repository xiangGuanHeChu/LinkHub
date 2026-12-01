"""同步任务 / 运行记录 / 死信 / 落地数据。"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (
    JSON,
    BigInteger,
    DateTime,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin


class SyncTask(Base, TimestampMixin):
    """同步任务：一条接口 -> 一张落地表，按 cron 调度。"""

    __tablename__ = "sync_task"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    interface_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)

    mode: Mapped[str] = mapped_column(String(16), default="incremental", comment="full/incremental")
    target_table: Mapped[str] = mapped_column(String(64), default="sync_record")

    cron_expr: Mapped[str] = mapped_column(String(64), default="*/5 * * * *")
    batch_size: Mapped[int] = mapped_column(Integer, default=200)
    # 水位回退窗口：以 (watermark - overlap) 作为下界，抵御外部系统事务提交延迟导致的漏单
    overlap_seconds: Mapped[int] = mapped_column(Integer, default=60)
    max_pages: Mapped[int] = mapped_column(Integer, default=5000)

    status: Mapped[str] = mapped_column(String(16), default="enabled", comment="enabled/paused/disabled")
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime)
    next_run_at: Mapped[datetime | None] = mapped_column(DateTime, index=True)
    description: Mapped[str | None] = mapped_column(Text)


class SyncRun(Base, TimestampMixin):
    """一次运行：断点续跑的全部状态都在这里。"""

    __tablename__ = "sync_run"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    task_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    task_code: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    run_no: Mapped[int] = mapped_column(Integer, default=1)

    trigger_type: Mapped[str] = mapped_column(String(16), default="manual", comment="schedule/manual/resume")
    request_id: Mapped[str] = mapped_column(String(32), default="-", index=True)
    status: Mapped[str] = mapped_column(String(16), default="running", index=True)
    mode: Mapped[str] = mapped_column(String(16), default="incremental")

    # 水位区间 [watermark_from, watermark_to)
    watermark_from: Mapped[str | None] = mapped_column(String(64))
    watermark_to: Mapped[str | None] = mapped_column(String(64))
    # 断点：已处理到的源主键游标（keyset 分页用）
    cursor_value: Mapped[str | None] = mapped_column(String(128))
    resume_count: Mapped[int] = mapped_column(Integer, default=0)

    pages: Mapped[int] = mapped_column(Integer, default=0)
    fetched: Mapped[int] = mapped_column(Integer, default=0)
    inserted: Mapped[int] = mapped_column(Integer, default=0)
    updated: Mapped[int] = mapped_column(Integer, default=0)
    skipped_dup: Mapped[int] = mapped_column(Integer, default=0)
    failed: Mapped[int] = mapped_column(Integer, default=0)
    total_expected: Mapped[int | None] = mapped_column(Integer)

    started_at: Mapped[datetime] = mapped_column(DateTime, default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime)
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    error_msg: Mapped[str | None] = mapped_column(Text)

    __table_args__ = (Index("idx_run_task_started", "task_id", "started_at"),)


class SyncFailRecord(Base, TimestampMixin):
    """死信表：单条失败不阻塞整批，落库后可一键重放。"""

    __tablename__ = "sync_fail_record"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    run_id: Mapped[int | None] = mapped_column(Integer, index=True)
    task_code: Mapped[str] = mapped_column(String(64), index=True)
    interface_code: Mapped[str] = mapped_column(String(64))
    ext_id: Mapped[str | None] = mapped_column(String(128), index=True)
    biz_key: Mapped[str | None] = mapped_column(String(255))

    stage: Mapped[str] = mapped_column(String(16), default="write", comment="fetch/map/validate/write")
    error_type: Mapped[str] = mapped_column(String(64), default="unknown")
    error_msg: Mapped[str] = mapped_column(Text)
    raw_payload: Mapped[dict[str, Any] | None] = mapped_column(JSON)

    retry_count: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(16), default="pending", index=True,
                                        comment="pending/success/ignored")
    last_replay_at: Mapped[datetime | None] = mapped_column(DateTime)

    __table_args__ = (Index("idx_fail_task_status", "task_code", "status"),)


class SyncRecord(Base, TimestampMixin):
    """统一落地表：把异构源数据收敛成一致结构，对外以标准 API 暴露。"""

    __tablename__ = "sync_record"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    interface_code: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    source_code: Mapped[str] = mapped_column(String(64), nullable=False)
    ext_id: Mapped[str] = mapped_column(String(128), nullable=False, comment="源系统主键")

    biz_key: Mapped[str | None] = mapped_column(String(255), index=True)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    content_hash: Mapped[str] = mapped_column(String(40), default="", comment="内容指纹，用于跳过无变化数据")
    watermark_value: Mapped[str | None] = mapped_column(String(64), index=True)
    synced_at: Mapped[datetime] = mapped_column(DateTime, default=func.now())

    # 幂等兜底：即便 Redis 去重失效，唯一索引也保证不产生重复行
    __table_args__ = (
        UniqueConstraint("interface_code", "ext_id", name="uk_iface_ext_id"),
        Index("idx_record_iface_watermark", "interface_code", "watermark_value"),
    )
