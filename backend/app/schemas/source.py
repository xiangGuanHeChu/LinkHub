from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class SourceIn(BaseModel):
    code: str = Field(..., max_length=64)
    name: str
    system_type: str = "OTHER"
    base_url: str
    auth_type: str = "none"
    auth_config: dict[str, Any] = Field(default_factory=dict)
    headers: dict[str, Any] = Field(default_factory=dict)
    timeout_ms: int = 3000
    rate_limit_qps: int = 10
    rate_limit_burst: int = 10
    status: str = "enabled"
    description: str | None = None


class InterfaceIn(BaseModel):
    source_id: int
    code: str = Field(..., max_length=64)
    name: str
    method: str = "GET"
    path: str
    request_params: dict[str, Any] = Field(default_factory=dict)
    pagination: dict[str, Any] = Field(default_factory=dict)
    response_parser: dict[str, Any] = Field(default_factory=dict)
    field_mapping: list[dict[str, Any]] = Field(default_factory=list)
    primary_key_field: str = "id"
    watermark_field: str | None = None
    watermark_format: str = "timestamp_ms"
    retry_policy: dict[str, Any] = Field(default_factory=dict)
    dedup_enabled: bool = True
    status: str = "enabled"
    description: str | None = None


class TaskIn(BaseModel):
    code: str = Field(..., max_length=64)
    name: str
    interface_id: int
    mode: str = "incremental"
    cron_expr: str = "*/5 * * * *"
    batch_size: int = 200
    overlap_seconds: int = 60
    max_pages: int = 5000
    status: str = "enabled"
    description: str | None = None


class ReplayIn(BaseModel):
    ids: list[int] = Field(default_factory=list)
    task_code: str | None = None
    limit: int = 200


class LoginIn(BaseModel):
    username: str
    password: str
