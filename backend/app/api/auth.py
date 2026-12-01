from __future__ import annotations

from pydantic import BaseModel

from fastapi import APIRouter

from app.core.config import settings
from app.core.response import AppError, ok

router = APIRouter(tags=["auth"])


class LoginIn(BaseModel):
    userName: str
    password: str


@router.post("/auth/login")
async def login(body: LoginIn):
    if body.userName != settings.admin_username or body.password != settings.admin_password:
        raise AppError("用户名或密码错误", status=400)
    return ok({"token": settings.admin_token, "refreshToken": settings.admin_token})


@router.get("/auth/getUserInfo")
async def user_info():
    return ok(
        {
            "userId": "1",
            "userName": settings.admin_username,
            "roles": ["R_SUPER"],
            "buttons": [],
        }
    )


@router.post("/auth/refreshToken")
async def refresh_token():
    return ok({"token": settings.admin_token, "refreshToken": settings.admin_token})
