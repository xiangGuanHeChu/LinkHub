"""字段映射：把异构源的字段名/结构，映射成内部统一模型。

支持：
  - 点路径与数组下标       contact.mobile / items.0.sku
  - 类型转换               str/int/float/bool/datetime/decimal/json
  - 常量与默认值           const / default
  - 变换链                 trim/upper/lower/date_format/prefix_strip/mask
  - 必填校验               required -> MapError，进死信表
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any

_MISSING = object()


class MapError(Exception):
    def __init__(self, msg: str, field: str = "-"):
        self.field = field
        super().__init__(f"[{field}] {msg}")


def get_path(data: Any, path: str | None, default: Any = _MISSING) -> Any:
    """按 a.b.0.c 取值。"""
    if not path:
        return None if default is _MISSING else default
    cur = data
    for seg in path.split("."):
        if cur is None:
            return None if default is _MISSING else default
        if isinstance(cur, (list, tuple)):
            if not seg.lstrip("-").isdigit():
                return None if default is _MISSING else default
            idx = int(seg)
            if idx >= len(cur) or idx < -len(cur):
                return None if default is _MISSING else default
            cur = cur[idx]
        elif isinstance(cur, dict):
            if seg not in cur:
                return None if default is _MISSING else default
            cur = cur[seg]
        else:
            return None if default is _MISSING else default
    return cur


def _to_bool(v: Any) -> bool:
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return v != 0
    return str(v).strip().lower() in {"1", "true", "yes", "y", "on", "是"}


def _to_datetime(v: Any, fmt: str | None = None) -> str:
    """统一收敛成 ISO8601 字符串，避免下游各语言时区解析歧义。"""
    if isinstance(v, datetime):
        return v.isoformat(sep=" ")
    if isinstance(v, (int, float)):
        ts = float(v)
        if ts > 1e11:      # 毫秒
            ts /= 1000
        return datetime.fromtimestamp(ts, tz=timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M:%S")
    s = str(v).strip()
    if not s:
        raise ValueError("空时间")
    for f in ([fmt] if fmt else []) + [
        "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d",
        "%Y/%m/%d %H:%M:%S", "%Y/%m/%d", "%Y%m%d",
    ]:
        try:
            return datetime.strptime(s, f).strftime("%Y-%m-%d %H:%M:%S")
        except (ValueError, TypeError):
            continue
    # ISO 带时区
    try:
        return datetime.fromisoformat(s).strftime("%Y-%m-%d %H:%M:%S")
    except ValueError as e:
        raise ValueError(f"无法解析时间: {s}") from e


def _cast(value: Any, typ: str, fmt: str | None = None) -> Any:
    if value is None:
        return None
    if typ in ("str", "string"):
        return str(value)
    if typ == "int":
        return int(float(value)) if not isinstance(value, int) else value
    if typ in ("float", "number"):
        return float(value)
    if typ == "decimal":
        try:
            return str(Decimal(str(value)).quantize(Decimal("0.01")))
        except (InvalidOperation, ValueError) as e:
            raise ValueError(f"非法金额: {value}") from e
    if typ in ("bool", "boolean"):
        return _to_bool(value)
    if typ in ("datetime", "date"):
        return _to_datetime(value, fmt)
    if typ in ("json", "object", "array"):
        return value if isinstance(value, (dict, list)) else json.loads(value)
    return value


def _apply_transform(value: Any, name: str, arg: Any = None, fmt: str | None = None) -> Any:
    if value is None:
        return None
    if name == "trim":
        return str(value).strip()
    if name == "upper":
        return str(value).upper()
    if name == "lower":
        return str(value).lower()
    if name == "prefix_strip" and arg:
        s = str(value)
        return s[len(arg):] if s.startswith(arg) else s
    if name == "date_format":
        return _to_datetime(value, arg or fmt)
    if name == "mask" and arg:
        s = str(value)
        keep = int(arg)
        return s[:keep] + "*" * max(len(s) - keep, 0)
    if name == "default_if_empty" and arg is not None:
        return value if str(value).strip() else arg
    return value


def map_record(raw: dict[str, Any], mapping: list[dict[str, Any]]) -> dict[str, Any]:
    """按配置把一条源记录映射成内部结构。"""
    if not mapping:
        return dict(raw)

    out: dict[str, Any] = {}
    for rule in mapping:
        target = rule.get("target")
        if not target:
            continue

        if "const" in rule:
            out[target] = rule["const"]
            continue

        raw_value = get_path(raw, rule.get("source"))
        if raw_value is None:
            if "default" in rule:
                out[target] = rule["default"]
                continue
            if rule.get("required"):
                raise MapError("源字段缺失", target)
            out[target] = None
            continue

        try:
            value = raw_value
            for t in rule.get("transform") or []:
                if isinstance(t, str):
                    value = _apply_transform(value, t)
                else:
                    value = _apply_transform(value, t.get("name", ""), t.get("arg"))
            if rule.get("type"):
                value = _cast(value, rule["type"], rule.get("format"))
            if rule.get("required") and (value is None or str(value).strip() == ""):
                raise MapError("必填字段为空", target)
            out[target] = value
        except MapError:
            raise
        except Exception as e:  # noqa: BLE001
            raise MapError(str(e), target) from e

    return out


def content_hash(payload: dict[str, Any]) -> str:
    """内容指纹：无变化的记录直接跳过写库，减少无谓 UPDATE。"""
    blob = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha1(blob.encode()).hexdigest()


def extract_biz_key(mapped: dict[str, Any]) -> str | None:
    """供人工检索的业务键：优先常见字段。"""
    for key in ("name", "customer_name", "product_name", "order_no", "title", "code"):
        v = mapped.get(key)
        if v:
            return str(v)[:255]
    return None


_SNAKE = re.compile(r"(?<!^)(?=[A-Z])")


def to_snake(name: str) -> str:
    return _SNAKE.sub("_", name).lower()
