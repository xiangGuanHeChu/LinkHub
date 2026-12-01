"""基于 Redis + Lua 的令牌桶限流。

为什么用 Lua：令牌计算 + 扣减必须是一个原子操作，否则多实例并发下会出现
「各自读到足够令牌 → 一起放行」的超发问题。Lua 在 Redis 内单线程执行，
天然保证 read-modify-write 的原子性，同时省掉一次网络往返。
"""
from __future__ import annotations

import asyncio
import logging
import time

from app.core.redis import k, redis_client

logger = logging.getLogger(__name__)

# KEYS[1]=bucket  ARGV[1]=rate(个/秒) ARGV[2]=burst ARGV[3]=now_ms ARGV[4]=cost
# 返回 {allowed, remaining, wait_ms}
_TOKEN_BUCKET_LUA = """
local key   = KEYS[1]
local rate  = tonumber(ARGV[1])
local burst = tonumber(ARGV[2])
local now   = tonumber(ARGV[3])
local cost  = tonumber(ARGV[4])

local data   = redis.call('HMGET', key, 'tokens', 'ts')
local tokens = tonumber(data[1])
local ts     = tonumber(data[2])

if tokens == nil or ts == nil then
  tokens = burst
  ts = now
end

local elapsed = math.max(0, now - ts) / 1000.0
tokens = math.min(burst, tokens + elapsed * rate)

local allowed = 0
local wait_ms = 0
if tokens >= cost then
  tokens = tokens - cost
  allowed = 1
else
  wait_ms = math.ceil((cost - tokens) / rate * 1000)
end

redis.call('HMSET', key, 'tokens', tokens, 'ts', now)
redis.call('PEXPIRE', key, math.ceil(burst / rate * 1000) + 5000)
return {allowed, math.floor(tokens), wait_ms}
"""

_script_sha: str | None = None


async def _load_script() -> str:
    global _script_sha
    if _script_sha is None:
        _script_sha = await redis_client.script_load(_TOKEN_BUCKET_LUA)
    return _script_sha


class TokenBucket:
    def __init__(self, bucket_key: str, rate: int, burst: int | None = None):
        self.key = k("rl", bucket_key)
        self.rate = max(1, rate)
        self.burst = max(1, burst or rate)

    async def try_acquire(self, cost: int = 1) -> tuple[bool, int]:
        """返回 (是否放行, 需等待毫秒)。"""
        sha = await _load_script()
        now_ms = int(time.time() * 1000)
        try:
            allowed, _remaining, wait_ms = await redis_client.evalsha(
                sha, 1, self.key, self.rate, self.burst, now_ms, cost
            )
        except Exception:  # noqa: BLE001  NOSCRIPT 等
            _script_sha = None
            allowed, _remaining, wait_ms = await redis_client.eval(
                _TOKEN_BUCKET_LUA, 1, self.key, self.rate, self.burst, now_ms, cost
            )
        return bool(int(allowed)), int(wait_ms)

    async def acquire(self, cost: int = 1, max_wait_ms: int = 15000, wait: bool = True) -> bool:
        """阻塞式取令牌，直到拿到或整体超时。

        限流等待本身是无害的（只是慢），不该被当成请求失败去降级，
        所以这里用「等」而不是「快速失败」。
        """
        deadline = time.monotonic() + max_wait_ms / 1000
        while True:
            allowed, wait_ms = await self.try_acquire(cost)
            if allowed:
                return True
            if not wait:
                return False
            remain = deadline - time.monotonic()
            if remain <= 0:
                return False
            await asyncio.sleep(min(wait_ms / 1000.0, remain))


_buckets: dict[str, TokenBucket] = {}


def get_bucket(source_code: str, rate: int, burst: int | None = None) -> TokenBucket:
    key = f"{source_code}:{rate}:{burst}"
    bucket = _buckets.get(key)
    if bucket is None:
        bucket = TokenBucket(source_code, rate, burst)
        _buckets[key] = bucket
    return bucket
