"""全局配置：全部可通过环境变量 / .env 覆盖。"""
from __future__ import annotations

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # ---- 应用 ----
    app_name: str = "LinkHub"
    app_env: str = "dev"
    api_prefix: str = "/api/v1"
    admin_token: str = "linkhub-admin-token"
    admin_username: str = "admin"
    admin_password: str = "admin123"
    open_api_key: str = "linkhub-open-key"

    # ---- MySQL ----
    mysql_host: str = "127.0.0.1"
    mysql_port: int = 3306
    mysql_user: str = "root"
    mysql_password: str = ""
    mysql_db: str = "linkhub"
    db_echo: bool = False
    db_pool_size: int = 20
    db_max_overflow: int = 10

    # ---- Redis ----
    redis_url: str = "redis://127.0.0.1:6379/0"
    redis_key_prefix: str = "linkhub"

    # ---- 调度器 ----
    scheduler_enabled: bool = True
    scheduler_scan_interval: float = 3.0
    scheduler_lock_ttl: int = 300

    # ---- 同步默认值 ----
    default_timeout_ms: int = 3000
    default_rate_limit_qps: int = 10
    default_batch_size: int = 200
    dedup_ttl_seconds: int = 86400 * 7

    # ---- 可观测性 ----
    log_level: str = "INFO"
    slow_call_threshold_ms: int = 1000

    @property
    def database_url(self) -> str:
        pwd = f":{self.mysql_password}" if self.mysql_password else ""
        return (
            f"mysql+aiomysql://{self.mysql_user}{pwd}@{self.mysql_host}:{self.mysql_port}"
            f"/{self.mysql_db}?charset=utf8mb4"
        )


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
