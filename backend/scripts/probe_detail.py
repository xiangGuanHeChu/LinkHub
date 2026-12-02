#!/usr/bin/env python
"""fetch_detail 真实连通性验证脚本（会打真实上游，慎用于生产）。

单元测试用 httpx.MockTransport 把网络隔离掉了，覆盖的是「逻辑正确」；
这个脚本覆盖的是「配置真的能打中上游」——换 token、换域名、上游改结构时用它。

用法：
    cd backend
    .venv/bin/python scripts/probe_detail.py 180
    .venv/bin/python scripts/probe_detail.py 180 181 182    # 多个 ID

也可以在管理台上直接点「配置预览」验证列表侧，但预览不覆盖 detail_path，
所以回源这条路必须靠这个脚本或死信重放来验。
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select

from app.adapters.config import InterfaceConfig
from app.adapters.http_adapter import FetchError, GenericHttpAdapter
from app.adapters.loader import to_interface_config, to_source_config
from app.core.db import SessionLocal, engine
from app.models.source import IntegrationSource, InterfaceDef


async def probe(iface_code: str, ext_ids: list[str]) -> int:
    """返回失败数量。"""
    failures = 0
    async with SessionLocal() as session:
        iface_orm = await session.scalar(
            select(InterfaceDef).where(InterfaceDef.code == iface_code)
        )
        if iface_orm is None:
            print(f"✗ 接口定义 {iface_code} 不存在")
            return 1
        source_orm = await session.get(IntegrationSource, iface_orm.source_id)
        if source_orm is None:
            print("✗ 数据源不存在")
            return 1

        iface: InterfaceConfig = to_interface_config(iface_orm)

        print(f"接口: {iface.code}  path={iface.path}")
        print(f"数据源: {source_orm.code}  base_url={source_orm.base_url}")
        print(f"detail_path: {iface.response.detail_path or '(未配置)'}")
        print(f"detail_data_path: {iface.response.detail_data_path}")
        print("-" * 78)

        if not iface.response.detail_path:
            print("✗ 该接口没有配置 detail_path，fetch_detail 会直接返回 None")
            return 1

        async with GenericHttpAdapter(
            to_source_config(source_orm), iface, request_id="probe-detail"
        ) as adapter:
            for ext_id in ext_ids:
                try:
                    detail = await adapter.fetch_detail(ext_id)
                except FetchError as e:
                    print(f"✗ {ext_id}: FetchError -> {e}")
                    failures += 1
                    continue
                except Exception as e:  # noqa: BLE001
                    print(f"✗ {ext_id}: {type(e).__name__} -> {e}")
                    failures += 1
                    continue

                if detail is None:
                    print(f"✗ {ext_id}: 返回 None（detail_data_path 没命中，或数据不是对象）")
                    failures += 1
                    continue

                print(f"✓ {ext_id}: 拿到 {len(detail)} 个字段")
                mapped = None
                try:
                    mapped = adapter.map_item(detail)
                    keys = ("productId", "productName", "price", "categoryName")
                    shown = {k: mapped.get(k) for k in keys if k in mapped}
                    print(f"    映射后: {shown}")
                except Exception as e:  # noqa: BLE001
                    print(f"    ✗ 映射失败: {type(e).__name__} -> {e}")
                    failures += 1

                # 与列表侧形态对比：categoryName 类型必须一致（列表侧是字符串）
                if mapped is not None and isinstance(mapped.get("categoryName"), list):
                    print("    ✗ categoryName 仍是数组，pluck 归一化没生效")
                    failures += 1
    return failures


async def main(iface_code: str, ext_ids: list[str]) -> int:
    try:
        return await probe(iface_code, ext_ids)
    finally:
        await engine.dispose()


if __name__ == "__main__":
    args = sys.argv[1:]
    if not args:
        print(__doc__)
        sys.exit(2)
    iface = args[0]
    ids = args[1:] or ["180"]
    count = asyncio.run(main(iface, ids))
    print("-" * 78)
    print(f"{'全部通过' if count == 0 else f'{count} 个失败'}")
    sys.exit(1 if count else 0)
