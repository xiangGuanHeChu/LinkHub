"""配置快照：把 ORM 记录转成不可变 dataclass，让适配层与数据库解耦。

这样适配器可以用纯配置构造，单元测试无需连库。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class SourceConfig:
    code: str
    name: str
    base_url: str
    auth_type: str = "none"
    auth_config: dict[str, Any] = field(default_factory=dict)
    headers: dict[str, Any] = field(default_factory=dict)
    timeout_ms: int = 3000
    rate_limit_qps: int = 10
    rate_limit_burst: int = 10

    def url(self, path: str) -> str:
        if path.startswith(("http://", "https://")):
            return path
        return f"{self.base_url.rstrip('/')}/{path.lstrip('/')}"


@dataclass(frozen=True)
class PaginationConfig:
    strategy: str = "offset"          # offset | page | cursor | keyset | none
    page_param: str = "page"
    size_param: str = "page_size"
    start: int = 0
    page_size: int = 200
    max_pages: int = 5000
    # cursor 策略
    cursor_param: str = "cursor"
    start_cursor: str | None = None
    # keyset 策略（主键游标 + 水位）
    key_param: str = "after_id"
    watermark_param: str = "since"
    watermark_end_param: str | None = None

    @classmethod
    def from_dict(cls, d: dict[str, Any] | None) -> PaginationConfig:
        d = d or {}
        known = {f for f in cls.__dataclass_fields__}
        return cls(**{k: v for k, v in d.items() if k in known})


@dataclass(frozen=True)
class ResponseConfig:
    data_path: str = "data"           # 列表所在路径
    total_path: str | None = "total"
    has_more_path: str | None = None
    next_cursor_path: str | None = None
    code_path: str | None = None      # 业务状态码路径
    success_codes: tuple[int, ...] = (0, 200)
    # 死信重放用：按主键回源取单条。detail_path 支持 {id} 占位
    detail_path: str | None = None
    detail_data_path: str = "data"

    @classmethod
    def from_dict(cls, d: dict[str, Any] | None) -> ResponseConfig:
        d = dict(d or {})
        if "success_codes" in d:
            d["success_codes"] = tuple(d["success_codes"])
        known = {f for f in cls.__dataclass_fields__}
        return cls(**{k: v for k, v in d.items() if k in known})


@dataclass(frozen=True)
class RetryConfig:
    max_retries: int = 2
    backoff_base_ms: int = 200
    backoff_max_ms: int = 3000
    retry_on_status: tuple[int, ...] = (429, 500, 502, 503, 504)
    retry_on_timeout: bool = True

    @classmethod
    def from_dict(cls, d: dict[str, Any] | None) -> RetryConfig:
        d = dict(d or {})
        if "retry_on_status" in d:
            d["retry_on_status"] = tuple(d["retry_on_status"])
        known = {f for f in cls.__dataclass_fields__}
        return cls(**{k: v for k, v in d.items() if k in known})


@dataclass(frozen=True)
class InterfaceConfig:
    code: str
    name: str
    source_code: str
    method: str = "GET"
    path: str = ""
    request_params: dict[str, Any] = field(default_factory=dict)
    pagination: PaginationConfig = field(default_factory=PaginationConfig)
    response: ResponseConfig = field(default_factory=ResponseConfig)
    field_mapping: list[dict[str, Any]] = field(default_factory=list)
    primary_key_field: str = "id"
    watermark_field: str | None = None
    watermark_format: str = "timestamp_ms"
    retry: RetryConfig = field(default_factory=RetryConfig)
    dedup_enabled: bool = True
