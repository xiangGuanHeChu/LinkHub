"""cron 表达式工具。"""
from __future__ import annotations

from datetime import datetime, timedelta

from croniter import croniter


def next_run_at(expr: str, base: datetime | None = None) -> datetime | None:
    try:
        return croniter(expr, base or datetime.now()).get_next(datetime)
    except (ValueError, KeyError):
        return None


def prev_run_at(expr: str, base: datetime | None = None) -> datetime | None:
    try:
        return croniter(expr, base or datetime.now()).get_prev(datetime)
    except (ValueError, KeyError):
        return None


def _to_dt(value: str, fmt: str) -> datetime:
    if fmt == "timestamp_ms":
        return datetime.fromtimestamp(float(value) / 1000)
    if fmt == "timestamp_s":
        return datetime.fromtimestamp(float(value))
    return datetime.strptime(value, "%Y-%m-%d %H:%M:%S")


def _from_dt(dt: datetime, fmt: str) -> str:
    if fmt == "timestamp_ms":
        return str(int(dt.timestamp() * 1000))
    if fmt == "timestamp_s":
        return str(int(dt.timestamp()))
    return dt.strftime("%Y-%m-%d %H:%M:%S")


def now_watermark(fmt: str) -> str:
    return _from_dt(datetime.now(), fmt)


def shift_watermark(value: str | None, fmt: str, delta_seconds: int) -> str | None:
    """把水位往前/往后挪，用于回退窗口。"""
    if not value:
        return None
    try:
        return _from_dt(_to_dt(value, fmt) + timedelta(seconds=delta_seconds), fmt)
    except (ValueError, TypeError):
        return value
