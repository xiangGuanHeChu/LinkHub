"""请求上下文：request_id 贯穿日志、库表与外部调用。"""
from __future__ import annotations

import logging
import sys
import uuid
from contextvars import ContextVar

from app.core.config import settings

request_id_ctx: ContextVar[str] = ContextVar("request_id", default="-")
run_id_ctx: ContextVar[int | None] = ContextVar("run_id", default=None)
task_code_ctx: ContextVar[str] = ContextVar("task_code", default="-")


def new_request_id() -> str:
    return uuid.uuid4().hex[:16]


def get_request_id() -> str:
    return request_id_ctx.get()


def bind_request_id(rid: str | None = None) -> str:
    rid = rid or new_request_id()
    request_id_ctx.set(rid)
    return rid


class RequestIdFilter(logging.Filter):
    """把上下文里的 request_id / run_id 注入每条日志。"""

    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = request_id_ctx.get()
        record.run_id = run_id_ctx.get() or "-"
        record.task_code = task_code_ctx.get()
        return True


def setup_logging() -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(
        logging.Formatter(
            "%(asctime)s | %(levelname)-7s | rid=%(request_id)s run=%(run_id)s "
            "task=%(task_code)s | %(name)s | %(message)s",
            datefmt="%H:%M:%S",
        )
    )
    handler.addFilter(RequestIdFilter())

    root = logging.getLogger()
    root.handlers.clear()
    root.addHandler(handler)
    root.setLevel(settings.log_level.upper())

    for noisy in ("aiomysql", "sqlalchemy.engine.Engine", "httpx"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
