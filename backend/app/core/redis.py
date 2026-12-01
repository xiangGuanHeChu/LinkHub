"""Redis 连接与 key 命名规范。"""
from __future__ import annotations

import redis.asyncio as aioredis

from app.core.config import settings

pool = aioredis.ConnectionPool.from_url(
    settings.redis_url, decode_responses=True, max_connections=64
)
redis_client: aioredis.Redis = aioredis.Redis(connection_pool=pool)


def k(*parts: object) -> str:
    return ":".join([settings.redis_key_prefix, *[str(p) for p in parts]])


async def close_redis() -> None:
    await redis_client.aclose()
    await pool.disconnect()
