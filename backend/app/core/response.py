"""统一响应结构与业务异常。"""
from __future__ import annotations

from typing import Any

from fastapi.responses import ORJSONResponse


def ok(data: Any = None, msg: str = "success") -> dict[str, Any]:
    return {"status": 200, "msg": msg, "data": data}


def page(items: list[Any], total: int, page_no: int, page_size: int) -> dict[str, Any]:
    return {
        "list": items,
        "total": total,
        "page": page_no,
        "page_size": page_size,
        "pages": (total + page_size - 1) // page_size if page_size else 0,
    }


class AppError(Exception):
    def __init__(self, msg: str, status: int = 400, detail: Any = None):
        self.msg = msg
        self.status = status
        self.detail = detail
        super().__init__(msg)


class NotFound(AppError):
    def __init__(self, what: str = "资源"):
        super().__init__(f"{what}不存在", status=404)


class Conflict(AppError):
    def __init__(self, msg: str = "资源冲突"):
        super().__init__(msg, status=409)


class OrjsonResponse(ORJSONResponse):
    media_type = "application/json"
