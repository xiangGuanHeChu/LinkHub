from __future__ import annotations

from dataclasses import replace

from fastapi import APIRouter
from sqlalchemy import func, select

from app.adapters.http_adapter import GenericHttpAdapter
from app.adapters.loader import to_interface_config, to_source_config
from app.api.deps import AdminDep, SessionDep
from app.core.response import AppError, Conflict, NotFound, ok, page
from app.models.source import IntegrationSource, InterfaceDef
from app.models.sync import SyncTask
from app.schemas.source import InterfaceIn

router = APIRouter(tags=["interface"])

PAGINATION_STRATEGIES = ["offset", "page", "cursor", "keyset"]
AUTH_TYPES = ["none", "api_key", "bearer", "basic", "oauth2"]
FIELD_TYPES = ["str", "int", "float", "decimal", "bool", "datetime", "json"]


def _serialize(i: InterfaceDef, source_name: str | None = None) -> dict:
    return {
        "id": i.id,
        "sourceId": i.source_id,
        "sourceName": source_name,
        "code": i.code,
        "name": i.name,
        "method": i.method,
        "path": i.path,
        "requestParams": i.request_params,
        "pagination": i.pagination,
        "responseParser": i.response_parser,
        "fieldMapping": i.field_mapping,
        "primaryKeyField": i.primary_key_field,
        "watermarkField": i.watermark_field,
        "watermarkFormat": i.watermark_format,
        "retryPolicy": i.retry_policy,
        "dedupEnabled": i.dedup_enabled,
        "status": i.status,
        "description": i.description,
        "createdAt": i.created_at.strftime("%Y-%m-%d %H:%M:%S") if i.created_at else None,
    }


def _validate(body: InterfaceIn) -> None:
    pag = body.pagination or {}
    strategy = pag.get("strategy", "offset")
    if strategy not in PAGINATION_STRATEGIES:
        raise AppError(f"分页策略 {strategy} 不支持，可选：{PAGINATION_STRATEGIES}")

    for rule in body.field_mapping or []:
        if not rule.get("target"):
            raise AppError("字段映射每条都必须有 target")
        if "source" not in rule and "const" not in rule and "default" not in rule:
            raise AppError(f"字段 {rule.get('target')} 缺少 source / const / default")
        typ = rule.get("type")
        if typ and typ not in FIELD_TYPES:
            raise AppError(f"字段 {rule.get('target')} 的类型 {typ} 不支持，可选：{FIELD_TYPES}")


@router.get("/interfaces")
async def list_interfaces(
    _: AdminDep,
    session: SessionDep,
    keyword: str | None = None,
    source_id: int | None = None,
    page_no: int = 1,
    size: int = 20,
):
    where = []
    if keyword:
        like = f"%{keyword}%"
        where.append((InterfaceDef.code.like(like)) | (InterfaceDef.name.like(like)))
    if source_id:
        where.append(InterfaceDef.source_id == source_id)

    total = await session.scalar(select(func.count()).select_from(InterfaceDef).where(*where)) or 0
    rows = (
        await session.execute(
            select(InterfaceDef)
            .where(*where)
            .order_by(InterfaceDef.id.desc())
            .offset((page_no - 1) * size)
            .limit(size)
        )
    ).scalars().all()

    names = {
        s.id: s.name
        for s in (await session.execute(select(IntegrationSource.id, IntegrationSource.name))).all()
    }
    return ok(page([_serialize(i, names.get(i.source_id)) for i in rows], int(total), page_no, size))


@router.get("/interfaces/options")
async def interface_options(_: AdminDep, session: SessionDep):
    rows = (await session.execute(select(InterfaceDef).order_by(InterfaceDef.id))).scalars().all()
    return ok([{"label": f"{i.name} ({i.code})", "value": i.id, "code": i.code} for i in rows])


@router.get("/interfaces/meta")
async def interface_meta(_: AdminDep):
    """前端表单的枚举来源，避免前后端硬编码不一致。"""
    return ok(
        {
            "paginationStrategies": PAGINATION_STRATEGIES,
            "authTypes": AUTH_TYPES,
            "fieldTypes": FIELD_TYPES,
            "watermarkFormats": ["timestamp_ms", "timestamp_s", "datetime_str"],
            "modes": ["full", "incremental"],
            "template": {
                "pagination": {
                    "strategy": "keyset",
                    "size_param": "limit",
                    "page_size": 200,
                    "key_param": "after_id",
                    "watermark_param": "since",
                },
                "responseParser": {"data_path": "data.list", "total_path": "data.total"},
                "retryPolicy": {
                    "max_retries": 2,
                    "backoff_base_ms": 200,
                    "backoff_max_ms": 3000,
                    "retry_on_status": [429, 500, 502, 503, 504],
                },
                "fieldMapping": [
                    {"target": "code", "source": "code", "type": "str", "required": True},
                    {"target": "name", "source": "name", "transform": ["trim"]},
                    {"target": "amount", "source": "amount", "type": "decimal", "default": "0.00"},
                    {"target": "source_system", "const": "ERP"},
                ],
            },
        }
    )


@router.get("/interfaces/{interface_id}")
async def get_interface(_: AdminDep, session: SessionDep, interface_id: int):
    obj = await session.get(InterfaceDef, interface_id)
    if obj is None:
        raise NotFound("接口定义")
    source = await session.get(IntegrationSource, obj.source_id)
    return ok(_serialize(obj, source.name if source else None))


@router.post("/interfaces")
async def create_interface(_: AdminDep, session: SessionDep, body: InterfaceIn):
    _validate(body)
    if await session.get(IntegrationSource, body.source_id) is None:
        raise AppError("所属数据源不存在")
    if await session.scalar(select(InterfaceDef).where(InterfaceDef.code == body.code)):
        raise Conflict(f"接口标识 {body.code} 已存在")
    obj = InterfaceDef(**body.model_dump())
    session.add(obj)
    await session.commit()
    await session.refresh(obj)
    return ok({"id": obj.id})


@router.put("/interfaces/{interface_id}")
async def update_interface(_: AdminDep, session: SessionDep, interface_id: int, body: InterfaceIn):
    _validate(body)
    obj = await session.get(InterfaceDef, interface_id)
    if obj is None:
        raise NotFound("接口定义")
    dup = await session.scalar(
        select(InterfaceDef).where(InterfaceDef.code == body.code, InterfaceDef.id != interface_id)
    )
    if dup:
        raise Conflict(f"接口标识 {body.code} 已被占用")
    for kk, vv in body.model_dump().items():
        setattr(obj, kk, vv)
    await session.commit()
    return ok({"id": interface_id})


@router.delete("/interfaces/{interface_id}")
async def delete_interface(_: AdminDep, session: SessionDep, interface_id: int):
    obj = await session.get(InterfaceDef, interface_id)
    if obj is None:
        raise NotFound("接口定义")
    used = await session.scalar(
        select(func.count()).select_from(SyncTask).where(SyncTask.interface_id == interface_id)
    )
    if used:
        raise Conflict(f"该接口被 {used} 个同步任务引用，请先删除任务")
    await session.delete(obj)
    await session.commit()
    return ok({"id": interface_id})


@router.post("/interfaces/{interface_id}/preview")
async def preview_interface(_: AdminDep, session: SessionDep, interface_id: int, limit: int = 3):
    """配置调试器：用当前配置真实拉一页，展示原始数据 + 映射结果。

    这是「配置化」体验的关键——填完配置立刻能看到对不对，不用等整条链路跑完。
    """
    obj = await session.get(InterfaceDef, interface_id)
    if obj is None:
        raise NotFound("接口定义")
    source = await session.get(IntegrationSource, obj.source_id)
    if source is None:
        raise NotFound("数据源")

    cfg = replace(to_interface_config(obj), source_code=source.code)
    cfg = replace(cfg, retry=replace(cfg.retry, max_retries=0))

    async with GenericHttpAdapter(to_source_config(source), cfg) as adapter:
        try:
            result = await adapter.fetch_page(0, max(1, min(limit, 20)))
        except Exception as e:  # noqa: BLE001
            return ok({"ok": False, "message": f"{type(e).__name__}: {e}", "raw": [], "mapped": []})

        mapped = []
        errors = []
        for raw in result.items:
            try:
                mapped.append(
                    {"extId": adapter.extract_pk(raw), "data": adapter.map_item(raw)}
                )
            except Exception as e:  # noqa: BLE001
                errors.append({"raw": raw, "error": str(e)})

        return ok(
            {
                "ok": True,
                "message": f"拉取成功，共 {len(result.items)} 条",
                "total": result.total,
                "hasMore": result.has_more,
                "raw": result.items,
                "mapped": mapped,
                "errors": errors,
            }
        )


@router.post("/interfaces/{interface_id}/preview-detail")
async def preview_detail(
    _: AdminDep, session: SessionDep, interface_id: int, ext_id: str
):
    """详情调试器：按主键回源拉一条，展示原始数据 + 映射结果。

    这是 preview 的「详情版」。preview 只能验证列表侧（fetch_page），
    detail_path 配得对不对它完全看不出来——只有走死信重放才能间接发现配错。
    有了这个端点就能直接调试详情配置：

      1. detail_path 里的 {id}/{pk} 占位符是否拼对
      2. detail_data_path 指向的层级是否取到对象
      3. 详情结构套用同一套 field_mapping 是否能映射成功
      4. 详情与列表的字段类型差异（如 cate_name 字符串 vs 对象数组）是否已被归一化
    """
    obj = await session.get(InterfaceDef, interface_id)
    if obj is None:
        raise NotFound("接口定义")
    source = await session.get(IntegrationSource, obj.source_id)
    if source is None:
        raise NotFound("数据源")

    if not obj.response_parser or not obj.response_parser.get("detail_path"):
        raise AppError(
            "该接口没有配置 response_parser.detail_path，无法回源取详情。"
            "请在接口定义里补上 detail_path（如 /api/product/{id}）与 detail_data_path",
            status=400,
        )

    cfg = replace(to_interface_config(obj), source_code=source.code)
    cfg = replace(cfg, retry=replace(cfg.retry, max_retries=0))

    detail_path = cfg.response.detail_path or ""
    resolved_path = detail_path.replace("{id}", str(ext_id)).replace("{pk}", str(ext_id))

    async with GenericHttpAdapter(to_source_config(source), cfg) as adapter:
        try:
            raw = await adapter.fetch_detail(str(ext_id))
        except Exception as e:  # noqa: BLE001
            return ok(
                {
                    "ok": False,
                    "extId": ext_id,
                    "detailPath": resolved_path,
                    "detailDataPath": cfg.response.detail_data_path,
                    "message": f"{type(e).__name__}: {e}",
                    "raw": None,
                    "mapped": None,
                }
            )

        if raw is None:
            return ok(
                {
                    "ok": False,
                    "extId": ext_id,
                    "detailPath": resolved_path,
                    "detailDataPath": cfg.response.detail_data_path,
                    "message": (
                        f"请求成功但 detail_data_path="
                        f"{cfg.response.detail_data_path} 没取到对象，请检查层级是否正确"
                    ),
                    "raw": None,
                    "mapped": None,
                }
            )

        try:
            mapped = adapter.map_item(raw)
            map_error = None
        except Exception as e:  # noqa: BLE001
            mapped = None
            map_error = f"{type(e).__name__}: {e}"

        return ok(
            {
                "ok": map_error is None,
                "extId": ext_id,
                "detailPath": resolved_path,
                "detailDataPath": cfg.response.detail_data_path,
                "message": (
                    f"回源成功，拿到 {len(raw)} 个字段"
                    if map_error is None
                    else f"回源成功但映射失败: {map_error}"
                ),
                "raw": raw,
                "mapped": mapped,
                "mapError": map_error,
            }
        )
