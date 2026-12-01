"""Redis 分布式锁：保证同一任务不会被调度器和手动触发同时跑起来。"""
from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from app.core.redis import k, redis_client

logger = logging.getLogger(__name__)

# 只允许持有者释放（比对 value），避免 A 的锁被 B 误删
_RELEASE_LUA = """
if redis.call('get', KEYS[1]) == ARGV[1] then
  return redis.call('del', KEYS[1])
end
return 0
"""

# 续期：任务可能跑得比 TTL 久
_RENEW_LUA = """
if redis.call('get', KEYS[1]) == ARGV[1] then
  return redis.call('pexpire', KEYS[1], ARGV[2])
end
return 0
"""


@asynccontextmanager
async def task_lock(task_code: str, owner: str, ttl: int = 300) -> AsyncIterator[bool]:
    key = k("lock", "task", task_code)
    acquired = await redis_client.set(key, owner, nx=True, ex=ttl)
    if not acquired:
        logger.warning("task %s is already running (lock=%s)", task_code, key)
        yield False
        return
    try:
        yield True
    finally:
        try:
            await redis_client.eval(_RELEASE_LUA, 1, key, owner)
        except Exception:  # noqa: BLE001
            logger.debug("lock release failed", exc_info=True)


async def renew(task_code: str, owner: str, ttl: int = 300) -> bool:
    return bool(await redis_client.eval(_RENEW_LUA, 1, k("lock", "task", task_code), owner, ttl * 1000))
