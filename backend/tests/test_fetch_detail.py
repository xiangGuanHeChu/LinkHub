"""fetch_detail 的单元测试。

fetch_detail 是死信重放「回源重取」的唯一入口：上游把脏数据修好之后，
重放要用详情接口拿最新值，而不是拿落库时的旧 payload 重试。
所以这里要覆盖三件事：

  1. URL 拼装正确（{id} / {pk} 占位符都替换，且套上 source.base_url）
  2. 响应解析正确（detail_data_path 指向 productInfo 这层）
  3. 各种失败形态都要明确失败，不能静默返回脏数据

用 httpx.MockTransport 拦截请求，不发真实网络请求、不依赖 MySQL/Redis。
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import httpx

from app.adapters.config import (
    InterfaceConfig,
    PaginationConfig,
    ResponseConfig,
    RetryConfig,
    SourceConfig,
)
from app.adapters.http_adapter import FetchError, GenericHttpAdapter


# ---------------------------------------------------------------- 夹具
SOURCE = SourceConfig(
    code="crmeb_shop",
    name="CRMEB 商城",
    base_url="https://test-pro30.crmeb.net",
    auth_type="api_key",
    auth_config={"key": "test-token", "in": "header",
                 "name": "authori-zation", "value_prefix": "Bearer "},
    headers={"accept": "application/json"},
    timeout_ms=3000,
    rate_limit_qps=100,
    rate_limit_burst=100,
)


def make_iface(*, detail_path="/adminapi/product/product/{id}",
               detail_data_path="data.productInfo") -> InterfaceConfig:
    return InterfaceConfig(
        code="crmeb_product",
        name="CRMEB 商品列表",
        source_code="crmeb_shop",
        method="GET",
        path="/adminapi/product/product",
        request_params={"type": 1},
        pagination=PaginationConfig(strategy="page", page_param="page",
                                    size_param="limit", start=1, page_size=15),
        response=ResponseConfig(
            data_path="data.list", total_path="data.count",
            code_path="status", success_codes=(200,),
            detail_path=detail_path, detail_data_path=detail_data_path,
        ),
        field_mapping=[
            {"target": "productId", "source": "id", "type": "str", "required": True},
            {"target": "productName", "source": "store_name", "transform": ["trim"]},
            {"target": "price", "source": "price", "type": "decimal"},
            {"target": "categoryName", "source": "cate_name",
             "transform": [{"name": "pluck", "arg": "cate_name"}]},
        ],
        primary_key_field="id",
        retry=RetryConfig(max_retries=0),
    )


PRODUCT_INFO = {
    "id": 180,
    "store_name": "滑轮静音凳子",
    "price": 160,
    "stock": 691,
    # 详情接口的 cate_name 是对象数组，与列表的逗号字符串不同
    "cate_name": [{"id": 1, "cate_name": "热门推荐"},
                  {"id": 4, "cate_name": "新品上线"}],
}


def build_adapter(handler, *, iface=None) -> GenericHttpAdapter:
    """把 adapter 的 httpx client 换成 MockTransport。"""
    adapter = GenericHttpAdapter(SOURCE, iface or make_iface())
    adapter._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return adapter


def run(coro):
    return asyncio.run(coro)


# ---------------------------------------------------------------- 1. 正确路径
def test_fetch_detail_returns_parsed_object():
    """正常返回 data.productInfo 这一层。"""
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = request.url
        captured["auth"] = request.headers.get("authori-zation")
        return httpx.Response(200, json={
            "status": 200, "msg": "ok", "data": {"productInfo": PRODUCT_INFO}
        })

    async def main():
        adapter = build_adapter(handler)
        result = await adapter.fetch_detail("180")
        await adapter._client.aclose()
        return result

    result = run(main())

    assert result == {**PRODUCT_INFO,
                      "cate_name": [{"id": 1, "cate_name": "热门推荐"},
                                    {"id": 4, "cate_name": "新品上线"}]}
    url = captured["url"]
    # 路径：base_url + 接口路径，{id} 已被替换
    assert url.path == "/adminapi/product/product/180"
    # 已知行为：detail 请求会合并接口的 request_params（这里 type=1 来自列表配置）。
    # CRMEB 该详情接口对多余 query 不敏感（实测带 type=999 也正常），
    # 但换上游时若详情接口对参数敏感，需要留意这一点。
    assert url.params.get("type") == "1"
    # 鉴权头：api_key 策略套上 value_prefix
    assert captured["auth"] == "Bearer test-token"


def test_detail_path_supports_pk_placeholder():
    """{pk} 占位符与 {id} 等价。"""
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["path"] = request.url.path
        return httpx.Response(200, json={"status": 200,
                                         "data": {"productInfo": PRODUCT_INFO}})

    async def main():
        adapter = build_adapter(handler, iface=make_iface(detail_path="/adminapi/product/product/{pk}"))
        r = await adapter.fetch_detail("180")
        await adapter._client.aclose()
        return r

    assert run(main())["id"] == 180
    assert seen["path"] == "/adminapi/product/product/180"


def test_detail_result_can_be_mapped_like_list_data():
    """回源拿到的详情能套用同一套映射规则，且类型被归一化。"""
    def handler(request):
        return httpx.Response(200, json={"status": 200,
                                         "data": {"productInfo": PRODUCT_INFO}})

    async def main():
        adapter = build_adapter(handler)
        raw = await adapter.fetch_detail("180")
        mapped = adapter.map_item(raw)
        await adapter._client.aclose()
        return mapped

    mapped = run(main())
    assert mapped["productId"] == "180"
    assert mapped["price"] == "160.00"
    # 对象数组已压成逗号字符串，与列表接口的形态一致
    assert mapped["categoryName"] == "热门推荐,新品上线"
    assert isinstance(mapped["categoryName"], str)


# ---------------------------------------------------------------- 2. 未配置 detail_path
def test_no_detail_path_returns_none():
    """没配 detail_path 时直接返回 None，不该发请求。"""
    called = {"n": 0}

    def handler(request):
        called["n"] += 1
        return httpx.Response(200, json={"status": 200})

    async def main():
        adapter = build_adapter(handler, iface=make_iface(detail_path=None))
        r = await adapter.fetch_detail("180")
        await adapter._client.aclose()
        return r

    assert run(main()) is None
    assert called["n"] == 0, "未配置 detail_path 时不应该发起请求"


# ---------------------------------------------------------------- 3. 解析不到目标节点
def test_missing_detail_data_path_returns_none():
    """detail_data_path 指向不存在的层级 -> None（不是脏 dict）。"""
    def handler(request):
        return httpx.Response(200, json={"status": 200, "data": {"other": 1}})

    async def main():
        adapter = build_adapter(handler)
        r = await adapter.fetch_detail("180")
        await adapter._client.aclose()
        return r

    assert run(main()) is None


def test_detail_data_is_not_dict_returns_none():
    """detail_data_path 指向数组而非对象 -> None（类型不对要拒绝）。"""
    def handler(request):
        return httpx.Response(200, json={"status": 200, "data": {"productInfo": [1, 2, 3]}})

    async def main():
        adapter = build_adapter(handler)
        r = await adapter.fetch_detail("180")
        await adapter._client.aclose()
        return r

    assert run(main()) is None


# ---------------------------------------------------------------- 4. 业务码异常
def test_business_code_error_raises():
    """CRMEB 用 status=400 表示失败（如记录不存在），要抛错而非返回 None。"""
    def handler(request):
        return httpx.Response(200, json={"status": 400, "msg": "商品不存在", "data": None})

    async def main():
        adapter = build_adapter(handler)
        try:
            await adapter.fetch_detail("999999")
            return None
        except FetchError as e:
            return e
        finally:
            await adapter._client.aclose()

    err = run(main())
    assert err is not None, "业务码异常必须抛出 FetchError"
    assert "400" in str(err)


def test_http_404_raises():
    """HTTP 层 404 且不可重试 -> 抛 FetchError。"""
    def handler(request):
        return httpx.Response(404, json={"msg": "not found"})

    async def main():
        adapter = build_adapter(handler)
        try:
            await adapter.fetch_detail("999999")
            return None
        except FetchError as e:
            return e
        finally:
            await adapter._client.aclose()

    err = run(main())
    assert err is not None
    assert err.http_status == 404


# ---------------------------------------------------------------- 5. 重试与降级
def test_retries_then_succeeds():
    """前两次 503，第三次成功 —— 重试要生效。"""
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        if calls["n"] <= 2:
            return httpx.Response(503, json={"msg": "busy"})
        return httpx.Response(200, json={"status": 200,
                                         "data": {"productInfo": PRODUCT_INFO}})

    iface = make_iface()
    iface = InterfaceConfig(**{**iface.__dict__,
                               "retry": RetryConfig(max_retries=2,
                                                    backoff_base_ms=1, backoff_max_ms=2)})

    async def main():
        adapter = build_adapter(handler, iface=iface)
        r = await adapter.fetch_detail("180")
        await adapter._client.aclose()
        return r

    result = run(main())
    assert result["id"] == 180
    assert calls["n"] == 3


# ---------------------------------------------------------------- 6. 不存在的 ID
def test_nonexistent_id_does_not_return_stale_data():
    """上游查不到时不能返回缓存/旧值，必须失败（否则重放会用错数据）。"""
    def handler(request):
        return httpx.Response(200, json={"status": 400, "msg": "Undefined array key 1"})

    async def main():
        adapter = build_adapter(handler)
        try:
            return await adapter.fetch_detail("888888")
        except FetchError:
            return "raised"
        finally:
            await adapter._client.aclose()

    assert run(main()) == "raised"


# ---------------------------------------------------------------- 入口
if __name__ == "__main__":
    import traceback

    tests = [(n, f) for n, f in sorted(globals().items())
             if n.startswith("test_") and callable(f)]
    passed = failed = 0
    for name, fn in tests:
        try:
            fn()
            print(f"  PASS  {name}")
            passed += 1
        except Exception:
            print(f"  FAIL  {name}")
            traceback.print_exc()
            failed += 1
    print(f"\n{passed} passed, {failed} failed, {len(tests)} total")
    sys.exit(1 if failed else 0)
