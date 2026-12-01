from __future__ import annotations

from typing import Annotated

from fastapi import Depends, Header, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.db import get_session
from app.core.response import AppError

SessionDep = Annotated[AsyncSession, Depends(get_session)]


async def require_admin(authorization: Annotated[str | None, Header()] = None) -> str:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise AppError("未登录或登录已过期", status=401)
    token = authorization[7:].strip()
    if token != settings.admin_token:
        raise AppError("登录已过期，请重新登录", status=401)
    return token


async def require_open_key(
    x_api_key: Annotated[str | None, Header(alias="X-Api-Key")] = None,
    authorization: Annotated[str | None, Header()] = None,
) -> str:
    token = x_api_key
    if not token and authorization and authorization.lower().startswith("bearer "):
        token = authorization[7:].strip()
    if token != settings.open_api_key:
        raise AppError("无效的 X-Api-Key", status=401)
    return token


AdminDep = Annotated[str, Depends(require_admin)]
OpenDep = Annotated[str, Depends(require_open_key)]


class PageParams:
    def __init__(
        self,
        page: int = Query(1, ge=1),
        size: int = Query(20, ge=1, le=500),
    ):
        self.page = page
        self.size = size
        self.offset = (page - 1) * size


PageDep = Annotated[PageParams, Depends()]
