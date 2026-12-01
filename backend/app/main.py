from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import ORJSONResponse

from app.api.open import router as open_router
from app.api.router import api_router
from app.core.config import settings
from app.core.db import engine
from app.core.logging import bind_request_id, new_request_id, setup_logging
from app.core.redis import close_redis
from app.core.response import AppError, ok
from app.models import Base
from app.workers.scheduler import scheduler

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    setup_logging()
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    logger.info("database schema ensured")

    if settings.scheduler_enabled:
        await scheduler.start()
    yield

    await scheduler.stop()
    await engine.dispose()
    await close_redis()
    logger.info("shutdown complete")


app = FastAPI(
    title="LinkHub 多系统接口集成与数据同步平台",
    description="配置化适配层 + 增量同步 + 幂等去重 + 死信重放 + 限流降级 + 全链路可观测",
    version="1.0.0",
    default_response_class=ORJSONResponse,
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["X-Request-Id"],
)


@app.middleware("http")
async def request_id_middleware(request: Request, call_next):
    rid = request.headers.get("X-Request-Id") or new_request_id()
    bind_request_id(rid)
    response = await call_next(request)
    response.headers["X-Request-Id"] = rid
    return response


@app.exception_handler(AppError)
async def app_error_handler(request: Request, exc: AppError):
    return ORJSONResponse({"status": exc.status, "msg": exc.msg, "data": exc.detail}, status_code=200)


@app.exception_handler(RequestValidationError)
async def validation_handler(request: Request, exc: RequestValidationError):
    first = exc.errors()[0] if exc.errors() else {}
    loc = ".".join(str(x) for x in first.get("loc", [])[1:]) or "参数"
    return ORJSONResponse(
        {"status": 422, "msg": f"{loc}: {first.get('msg', '参数校验失败')}", "data": None}, status_code=200
    )


@app.exception_handler(Exception)
async def unhandled_handler(request: Request, exc: Exception):
    logger.exception("unhandled error on %s %s", request.method, request.url.path)
    return ORJSONResponse({"status": 500, "msg": "服务内部错误", "data": None}, status_code=200)


app.include_router(api_router, prefix=settings.api_prefix)
app.include_router(open_router)


@app.get("/health")
async def health():
    return ok({"status": "up", "service": settings.app_name})
