"""通用 HTTP 适配器：一个类吃掉所有「HTTP + JSON」型外部接口。

它不认识 ERP、不认识 CRM，只认识配置：
  鉴权方式  -> auth.AuthStrategy
  分页策略  -> pagination.Paginator
  字段映射  -> mapping.map_record
  重试策略  -> RetryConfig
  限流降级  -> ratelimit.TokenBucket + Redis 页缓存

所以接入一个新系统 = 写两份配置，适配器代码 0 行改动。
"""
from __future__ import annotations

import asyncio
import json
import logging
import random
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

import httpx
import orjson

from app.adapters.auth import build_headers
from app.adapters.config import InterfaceConfig, SourceConfig
from app.adapters.mapping import get_path, map_record
from app.adapters.pagination import build_paginator
from app.core.redis import k, redis_client
from app.services.ratelimit import get_bucket

logger = logging.getLogger(__name__)

CallLogger = Callable[[dict[str, Any]], Awaitable[None]]


class FetchError(Exception):
    def __init__(self, msg: str, *, stage: str = "fetch", retryable: bool = False,
                 http_status: int | None = None):
        self.stage = stage
        self.retryable = retryable
        self.http_status = http_status
        super().__init__(msg)


@dataclass
class PageResult:
    items: list[dict[str, Any]]
    page_index: int
    has_more: bool
    next_cursor: str | None = None
    total: int | None = None
    cache_hit: bool = False
    raw_body: Any = field(default=None, repr=False)


class GenericHttpAdapter:
    def __init__(
        self,
        source: SourceConfig,
        interface: InterfaceConfig,
        *,
        run_id: int | None = None,
        request_id: str = "-",
        on_call: CallLogger | None = None,
        cache_ttl: int = 900,
    ):
        self.source = source
        self.iface = interface
        self.run_id = run_id
        self.request_id = request_id
        self.on_call = on_call
        self.cache_ttl = cache_ttl
        self.paginator = build_paginator(interface.pagination)
        self.bucket = get_bucket(source.code, source.rate_limit_qps, source.rate_limit_burst)
        self._client: httpx.AsyncClient | None = None

    # ---------------- 生命周期 ----------------
    async def __aenter__(self) -> GenericHttpAdapter:
        self._client = httpx.AsyncClient(
            timeout=httpx.Timeout(self.source.timeout_ms / 1000.0),
            limits=httpx.Limits(max_connections=8, max_keepalive_connections=8),
        )
        return self

    async def __aexit__(self, *exc) -> None:
        if self._client:
            await self._client.aclose()
            self._client = None

    # ---------------- 对外入口 ----------------
    async def fetch_page(
        self,
        page_index: int,
        page_size: int,
        cursor: str | None = None,
        watermark_from: str | None = None,
        watermark_to: str | None = None,
    ) -> PageResult:
        req = self.paginator.build(page_index, page_size, cursor, watermark_from, watermark_to)
        params = {**(self.iface.request_params or {}), **req.params}
        headers, auth_params = await build_headers(self.source)
        params.update(auth_params)

        url = self.source.url(self.iface.path)
        cache_key = k("cache", self.iface.code, _sig(params))

        body, cache_hit = await self._call_with_retry(url, params, headers, cache_key)

        items, total, has_more, next_cursor = self._parse(body)
        more, new_cursor = self.paginator.next_state(
            page_index, items, body, total, has_more, next_cursor, 0
        )
        return PageResult(
            items=items,
            page_index=page_index,
            has_more=more,
            next_cursor=new_cursor,
            total=total,
            cache_hit=cache_hit,
            raw_body=body,
        )

    # ---------------- 单条回源（死信重放用） ----------------
    async def fetch_detail(self, pk: str) -> dict[str, Any] | None:
        """按主键回源拉一条最新数据。

        死信重放如果直接用落库时的旧 payload，上游就算把数据修好了也仍然会失败；
        所以重放优先「回源重取」，拿不到才退回旧 payload。
        """
        detail_path = self.iface.response.detail_path
        if not detail_path:
            return None
        path = detail_path.replace("{id}", str(pk)).replace("{pk}", str(pk))
        url = self.source.url(path)
        headers, auth_params = await build_headers(self.source)
        params = {**(self.iface.request_params or {}), **auth_params}
        cache_key = k("cache", f"{self.iface.code}:detail:{pk}", _sig(params))
        body, _ = await self._call_with_retry(url, params, headers, cache_key)
        obj = get_path(body, self.iface.response.detail_data_path)
        return obj if isinstance(obj, dict) else None

    # ---------------- 请求 + 重试 + 限流 + 降级 ----------------
    async def _call_with_retry(
        self, url: str, params: dict[str, Any], headers: dict[str, str], cache_key: str
    ) -> tuple[Any, bool]:
        retry = self.iface.retry
        last_err: Exception | None = None

        for attempt in range(1, retry.max_retries + 2):
            # 1) 限流：拿不到令牌说明上游已接近容量上限，等一小会儿再试
            got = await self.bucket.acquire(cost=1, max_wait_ms=15000)
            if not got:
                last_err = FetchError("本地限流器等待超时", retryable=True)
                await self._log(url, params, None, 0, attempt, False, cache_hit=False,
                                error="rate limited locally")
                if attempt <= retry.max_retries:
                    await self._backoff(attempt)
                    continue
                break

            started = time.perf_counter()
            try:
                resp = await self._request_once(url, params, headers)
                latency = int((time.perf_counter() - started) * 1000)
                payload = self._decode(resp)

                if resp.status_code in retry.retry_on_status and attempt <= retry.max_retries:
                    last_err = FetchError(f"HTTP {resp.status_code}", retryable=True,
                                          http_status=resp.status_code)
                    await self._log(url, params, resp.status_code, latency, attempt, False,
                                    cache_hit=False, error=f"http {resp.status_code} will retry")
                    await self._backoff(attempt)
                    continue

                if resp.status_code >= 400:
                    await self._log(url, params, resp.status_code, latency, attempt, False,
                                    cache_hit=False, error=f"http {resp.status_code}")
                    raise FetchError(f"HTTP {resp.status_code}: {resp.text[:300]}",
                                     retryable=resp.status_code in retry.retry_on_status or resp.status_code >= 500,
                                     http_status=resp.status_code)

                # 业务状态码
                code_path = self.iface.response.code_path
                if code_path:
                    biz_code = get_path(payload, code_path)
                    if biz_code is not None and int(biz_code) not in self.iface.response.success_codes:
                        await self._log(url, params, resp.status_code, latency, attempt, False,
                                        cache_hit=False, error=f"biz code {biz_code}")
                        raise FetchError(f"业务码异常: {biz_code}", retryable=False,
                                         http_status=resp.status_code)

                await self._log(url, params, resp.status_code, latency, attempt, True,
                                cache_hit=False, items=0, size=len(resp.content))
                await self._cache_put(cache_key, payload)
                return payload, False

            except httpx.TimeoutException:
                latency = int((time.perf_counter() - started) * 1000)
                last_err = FetchError(f"超时 >{self.source.timeout_ms}ms", retryable=True)
                await self._log(url, params, None, latency, attempt, False, cache_hit=False,
                                error="timeout")
            except httpx.HTTPError as e:
                latency = int((time.perf_counter() - started) * 1000)
                last_err = FetchError(f"网络错误: {e}", retryable=True)
                await self._log(url, params, None, latency, attempt, False, cache_hit=False,
                                error=str(e)[:200])
            except FetchError as e:
                if not e.retryable:
                    raise
                last_err = e

            if attempt <= retry.max_retries:
                await self._backoff(attempt)
            else:
                break

        # 2) 降级：重试打光仍失败 -> 读 Redis 页缓存，保证整条同步链路不被打断
        cached = await self._cache_get(cache_key)
        if cached is not None:
            logger.warning("degraded to cache for %s after failure: %s", self.iface.code, last_err)
            await self._log(url, params, None, 0, 0, True, cache_hit=True,
                            error=f"degraded: {last_err}")
            return cached, True

        raise last_err or FetchError("未知请求错误")

    async def _request_once(self, url: str, params: dict[str, Any], headers: dict[str, str]) -> httpx.Response:
        assert self._client is not None, "adapter 必须在 async with 中使用"
        method = self.iface.method.upper()
        if method == "GET":
            resp = await self._client.get(url, params=params, headers=headers)
        else:
            resp = await self._client.request(method, url, params=params, headers=headers,
                                              json=params if method != "GET" else None)
        return resp

    @staticmethod
    def _decode(resp: httpx.Response) -> Any:
        try:
            return orjson.loads(resp.content)
        except orjson.JSONDecodeError as e:
            raise FetchError(f"响应不是合法 JSON: {resp.text[:200]}") from e

    async def _backoff(self, attempt: int) -> None:
        r = self.iface.retry
        delay = min(r.backoff_base_ms * (2 ** (attempt - 1)), r.backoff_max_ms)
        delay *= 0.7 + random.random() * 0.6        # 抖动，避免多任务同步重试形成尖峰
        await asyncio.sleep(delay / 1000)

    # ---------------- 解析 ----------------
    def _parse(self, body: Any) -> tuple[list[dict[str, Any]], int | None, bool | None, str | None]:
        cfg = self.iface.response
        data = body if cfg.data_path in ("", "@", "$") else get_path(body, cfg.data_path)
        if data is None:
            raise FetchError(f"响应缺少数据节点: {cfg.data_path}")
        if isinstance(data, dict):          # 兼容 {list:[], total:0} 结构
            for key in ("list", "items", "records", "rows", "data"):
                if isinstance(data.get(key), list):
                    data = data[key]
                    break
        if not isinstance(data, list):
            raise FetchError(f"数据节点不是数组: type={type(data).__name__}")

        total = get_path(body, cfg.total_path) if cfg.total_path else None
        has_more = get_path(body, cfg.has_more_path) if cfg.has_more_path else None
        next_cursor = get_path(body, cfg.next_cursor_path) if cfg.next_cursor_path else None
        return (
            [x for x in data if isinstance(x, dict)],
            int(total) if total is not None else None,
            bool(has_more) if has_more is not None else None,
            str(next_cursor) if next_cursor not in (None, "", "0") else None,
        )

    def map_item(self, raw: dict[str, Any]) -> dict[str, Any]:
        return map_record(raw, self.iface.field_mapping)

    def extract_pk(self, raw: dict[str, Any]) -> str:
        v = get_path(raw, self.iface.primary_key_field)
        if v is None:
            raise FetchError(f"源记录缺少主键 {self.iface.primary_key_field}", stage="validate")
        return str(v)

    def extract_watermark(self, raw: dict[str, Any]) -> str | None:
        if not self.iface.watermark_field:
            return None
        v = get_path(raw, self.iface.watermark_field)
        return None if v is None else str(v)

    # ---------------- 缓存（降级用） ----------------
    async def _cache_put(self, key: str, payload: Any) -> None:
        try:
            await redis_client.set(key, json.dumps(payload, ensure_ascii=False, default=str),
                                   ex=self.cache_ttl)
        except Exception:  # noqa: BLE001
            logger.debug("cache put failed", exc_info=True)

    async def _cache_get(self, key: str) -> Any | None:
        try:
            raw = await redis_client.get(key)
            return json.loads(raw) if raw else None
        except Exception:  # noqa: BLE001
            return None

    # ---------------- 调用日志 ----------------
    async def _log(self, url, params, status, latency, attempt, success, *,
                   cache_hit=False, items=0, size=0, error=None) -> None:
        if self.on_call is None:
            return
        await self.on_call({
            "request_id": self.request_id,
            "run_id": self.run_id,
            "source_code": self.source.code,
            "interface_code": self.iface.code,
            "method": self.iface.method,
            "url": url[:1000],
            "http_status": status,
            "latency_ms": latency,
            "attempt": attempt,
            "items": items,
            "response_bytes": size,
            "success": success and not cache_hit,
            "cache_hit": cache_hit,
            "error_msg": error,
            "params": {kk: str(vv)[:200] for kk, vv in (params or {}).items()},
        })


def _sig(params: dict[str, Any]) -> str:
    import hashlib

    blob = json.dumps(params, sort_keys=True, default=str, ensure_ascii=False)
    return hashlib.sha1(blob.encode()).hexdigest()[:16]
