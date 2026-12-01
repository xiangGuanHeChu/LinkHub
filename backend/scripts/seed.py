"""初始化演示配置：两个外部系统 + 两个接口 + 两个同步任务。

演示重点：ERP 用 keyset 分页 + API Key，CRM 用 page 分页 + Bearer，
两者响应结构完全不同，但落到同一张 sync_record 表、同一套开放 API。
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select

from app.core.db import SessionLocal, engine
from app.models import Base
from app.models.source import IntegrationSource, InterfaceDef
from app.models.sync import SyncTask
from app.core.timeutil import next_run_at

ERP_BASE = "http://127.0.0.1:8100"
MOCK_STATS_URL = f"{ERP_BASE}/admin/stats"


ERP_SOURCE = {
    "code": "mock_erp",
    "name": "模拟 ERP 系统",
    "system_type": "ERP",
    "base_url": ERP_BASE,
    "auth_type": "api_key",
    "auth_config": {"key": "erp-secret-key", "in": "header", "name": "X-API-Key"},
    "headers": {"X-Tenant": "linkhub-demo"},
    "timeout_ms": 3000,
    "rate_limit_qps": 10,
    "rate_limit_burst": 10,
    "description": "keyset 分页 + API Key 鉴权，10 万客户主数据",
}

CRM_SOURCE = {
    "code": "mock_crm",
    "name": "模拟 CRM 系统",
    "system_type": "CRM",
    "base_url": ERP_BASE,
    "auth_type": "bearer",
    "auth_config": {"token": "crm-token-abc"},
    "headers": {},
    "timeout_ms": 3000,
    "rate_limit_qps": 10,
    "rate_limit_burst": 10,
    "description": "page 分页 + Bearer 鉴权，销售线索数据",
}


ERP_INTERFACE = {
    "code": "erp_customer",
    "name": "ERP 客户主数据",
    "method": "GET",
    "path": "/api/erp/customers",
    "request_params": {},
    "pagination": {
        "strategy": "keyset",
        "size_param": "limit",
        "page_size": 200,
        "key_param": "after_id",
        "watermark_param": "since",
        "max_pages": 5000,
    },
    "response_parser": {
        "data_path": "data.list",
        "total_path": "data.total",
        "code_path": "code",
        "success_codes": [0],
        # 死信重放时按主键回源取最新数据
        "detail_path": "/api/erp/customers/{id}",
        "detail_data_path": "data",
    },
    "field_mapping": [
        {"target": "customerCode", "source": "customer_code", "type": "str", "required": True},
        {"target": "customerName", "source": "customer_name", "transform": ["trim"], "required": True},
        {"target": "phone", "source": "contact.phone", "type": "str"},
        {"target": "email", "source": "contact.email", "type": "str"},
        {"target": "region", "source": "region", "default": "未知"},
        {"target": "creditLimit", "source": "credit_limit", "type": "decimal"},
        {"target": "enabled", "source": "status", "type": "bool"},
        {"target": "sourceSystem", "const": "ERP"},
        {"target": "updateTime", "source": "update_time", "type": "datetime"},
    ],
    "primary_key_field": "id",
    "watermark_field": "update_time",
    "watermark_format": "timestamp_ms",
    "retry_policy": {
        "max_retries": 2,
        "backoff_base_ms": 200,
        "backoff_max_ms": 3000,
        "retry_on_status": [429, 500, 502, 503, 504],
    },
    "dedup_enabled": True,
    "description": "以 update_time 水位 + 主键游标增量拉取",
}

CRM_INTERFACE = {
    "code": "crm_lead",
    "name": "CRM 销售线索",
    "method": "GET",
    "path": "/api/crm/leads",
    "request_params": {},
    "pagination": {
        "strategy": "page",
        "page_param": "page",
        "size_param": "page_size",
        "start": 0,
        "page_size": 200,
        "max_pages": 5000,
    },
    "response_parser": {"data_path": "result.records", "total_path": "result.total"},
    "field_mapping": [
        {"target": "leadId", "source": "leadId", "type": "str", "required": True},
        {"target": "leadName", "source": "leadName", "transform": ["trim"]},
        {"target": "mobile", "source": "mobile", "type": "str"},
        {"target": "stage", "source": "stage", "transform": ["upper"]},
        {"target": "ownerName", "source": "owner.name"},
        {"target": "amount", "source": "amount", "type": "decimal"},
        {"target": "sourceSystem", "const": "CRM"},
        {"target": "modifiedAt", "source": "modifiedAt", "type": "datetime"},
    ],
    "primary_key_field": "leadId",
    "watermark_field": None,
    "watermark_format": "datetime_str",
    "retry_policy": {
        "max_retries": 2,
        "backoff_base_ms": 200,
        "backoff_max_ms": 3000,
        "retry_on_status": [429, 500, 502, 503, 504],
    },
    "dedup_enabled": True,
    "description": "偏移分页全量拉取，字段结构与 ERP 完全不同",
}


async def upsert(session, model, key_field: str, data: dict):
    obj = await session.scalar(select(model).where(getattr(model, key_field) == data[key_field]))
    if obj is None:
        obj = model(**data)
        session.add(obj)
        await session.flush()
        return obj, True
    for k, v in data.items():
        setattr(obj, k, v)
    await session.flush()
    return obj, False


async def main() -> None:
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    async with SessionLocal() as session:
        erp, _ = await upsert(session, IntegrationSource, "code", ERP_SOURCE)
        crm, _ = await upsert(session, IntegrationSource, "code", CRM_SOURCE)

        erp_iface, _ = await upsert(
            session, InterfaceDef, "code", {**ERP_INTERFACE, "source_id": erp.id, "status": "enabled"}
        )
        crm_iface, _ = await upsert(
            session, InterfaceDef, "code", {**CRM_INTERFACE, "source_id": crm.id, "status": "enabled"}
        )

        await upsert(
            session,
            SyncTask,
            "code",
            {
                "code": "erp_customer_sync",
                "name": "ERP 客户增量同步",
                "interface_id": erp_iface.id,
                "mode": "incremental",
                "target_table": "sync_record",
                "cron_expr": "*/5 * * * *",
                "batch_size": 500,
                "overlap_seconds": 120,
                "max_pages": 5000,
                "status": "enabled",
                "next_run_at": next_run_at("*/5 * * * *"),
                "description": "5 分钟一次，按 update_time 水位增量",
            },
        )
        await upsert(
            session,
            SyncTask,
            "code",
            {
                "code": "crm_lead_sync",
                "name": "CRM 线索全量同步",
                "interface_id": crm_iface.id,
                "mode": "full",
                "target_table": "sync_record",
                "cron_expr": "0 */2 * * *",
                "batch_size": 500,
                "overlap_seconds": 0,
                "max_pages": 5000,
                "status": "enabled",
                "next_run_at": next_run_at("0 */2 * * *"),
                "description": "2 小时一次全量对齐",
            },
        )
        await session.commit()
        print("seed ok: 2 sources, 2 interfaces, 2 tasks")

    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
