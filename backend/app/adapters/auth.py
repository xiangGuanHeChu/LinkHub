"""鉴权策略：同样是配置驱动，新增鉴权方式只需在 registry 里注册。"""
from __future__ import annotations

import base64
import logging
from typing import Any

import httpx

from app.adapters.config import SourceConfig
from app.core.redis import k, redis_client

logger = logging.getLogger(__name__)


class AuthStrategy:
    name = "none"

    async def apply(
        self, source: SourceConfig, headers: dict[str, str], params: dict[str, Any]
    ) -> None:
        return None


class NoAuth(AuthStrategy):
    name = "none"


class ApiKeyAuth(AuthStrategy):
    """api_key: {key, header|param, value_prefix}"""

    name = "api_key"

    async def apply(self, source, headers, params):
        cfg = source.auth_config or {}
        key = cfg.get("key", "")
        where = cfg.get("in", "header")
        name = cfg.get("name") or ("X-API-Key" if where == "header" else "api_key")
        value = f"{cfg.get('value_prefix', '')}{key}"
        if where == "query":
            params[name] = value
        else:
            headers[name] = value


class BearerAuth(AuthStrategy):
    name = "bearer"

    async def apply(self, source, headers, params):
        token = (source.auth_config or {}).get("token", "")
        if token:
            headers["Authorization"] = f"Bearer {token}"


class BasicAuth(AuthStrategy):
    name = "basic"

    async def apply(self, source, headers, params):
        cfg = source.auth_config or {}
        raw = f"{cfg.get('username', '')}:{cfg.get('password', '')}".encode()
        headers["Authorization"] = "Basic " + base64.b64encode(raw).decode()


class OAuth2ClientCredentials(AuthStrategy):
    """client_credentials 取 token，按 expires_in 缓存到 Redis，避免每次同步都换 token。"""

    name = "oauth2"

    async def apply(self, source, headers, params):
        cfg = source.auth_config or {}
        cache_key = k("oauth2", source.code)
        token = await redis_client.get(cache_key)
        if not token:
            token = await self._fetch_token(source, cfg)
            ttl = int(cfg.get("token_ttl", 3600))
            await redis_client.set(cache_key, token, ex=max(ttl - 60, 60))
            logger.info("oauth2 token refreshed for %s", source.code)
        headers["Authorization"] = f"Bearer {token}"

    @staticmethod
    async def _fetch_token(source: SourceConfig, cfg: dict[str, Any]) -> str:
        data = {
            "grant_type": "client_credentials",
            "client_id": cfg.get("client_id", ""),
            "client_secret": cfg.get("client_secret", ""),
        }
        if cfg.get("scope"):
            data["scope"] = cfg["scope"]
        url = source.url(cfg.get("token_path", "/oauth/token"))
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.post(url, data=data)
            resp.raise_for_status()
            body = resp.json()
        return body.get("access_token") or body.get("data", {}).get("access_token", "")


_REGISTRY: dict[str, AuthStrategy] = {
    s.name: s for s in (NoAuth(), ApiKeyAuth(), BearerAuth(), BasicAuth(), OAuth2ClientCredentials())
}


def build_auth(source: SourceConfig) -> AuthStrategy:
    return _REGISTRY.get(source.auth_type, _REGISTRY["none"])


async def build_headers(source: SourceConfig, extra: dict[str, Any] | None = None) -> tuple[dict[str, str], dict[str, Any]]:
    headers: dict[str, str] = {"Accept": "application/json", "User-Agent": "LinkHub/1.0"}
    for kk, vv in (source.headers or {}).items():
        headers[str(kk)] = str(vv)
    params: dict[str, Any] = {}
    await build_auth(source).apply(source, headers, params)
    if extra:
        headers.update({str(k): str(v) for k, v in extra.items()})
    return headers, params
