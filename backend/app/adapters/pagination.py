"""分页策略：把「怎么翻页」从代码里抽出来变成配置。

新增接口只需在 pagination 里写 strategy，无需改引擎。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.adapters.config import PaginationConfig


@dataclass
class PageRequest:
    params: dict[str, Any]
    page_index: int
    cursor: str | None = None


class Paginator:
    """分页策略基类。"""

    strategy = "none"

    def __init__(self, cfg: PaginationConfig):
        self.cfg = cfg

    def build(
        self,
        page_index: int,
        page_size: int,
        cursor: str | None,
        watermark_from: str | None,
        watermark_to: str | None,
    ) -> PageRequest:
        raise NotImplementedError

    def next_state(
        self, page_index: int, raw_items: list[dict], body: Any,
        total: int | None, has_more: bool | None, next_cursor: str | None, fetched: int,
    ) -> tuple[bool, str | None]:
        """返回 (是否还有下一页, 新的 cursor)。"""
        raise NotImplementedError


class OffsetPaginator(Paginator):
    """offset/limit 分页：page_param 传 offset 值。"""

    strategy = "offset"

    def build(self, page_index, page_size, cursor, watermark_from, watermark_to) -> PageRequest:
        offset = self.cfg.start + page_index * page_size
        params = {self.cfg.page_param: offset, self.cfg.size_param: page_size}
        if self.cfg.watermark_param and watermark_from:
            params[self.cfg.watermark_param] = watermark_from
        if self.cfg.watermark_end_param and watermark_to:
            params[self.cfg.watermark_end_param] = watermark_to
        return PageRequest(params=params, page_index=page_index)

    def next_state(self, page_index, raw_items, body, total, has_more, next_cursor, fetched):
        if not raw_items:
            return False, None
        if has_more is not None:
            return bool(has_more), None
        if total is not None:
            return fetched + len(raw_items) < total, None
        # 无 total 时：返回不足一页即认为结束
        return len(raw_items) >= self.cfg.page_size, None


class PageNumberPaginator(Paginator):
    """page/page_size 分页，页码从 start 开始。"""

    strategy = "page"

    def build(self, page_index, page_size, cursor, watermark_from, watermark_to) -> PageRequest:
        params = {self.cfg.page_param: self.cfg.start + page_index, self.cfg.size_param: page_size}
        if self.cfg.watermark_param and watermark_from:
            params[self.cfg.watermark_param] = watermark_from
        if self.cfg.watermark_end_param and watermark_to:
            params[self.cfg.watermark_end_param] = watermark_to
        return PageRequest(params=params, page_index=page_index)

    def next_state(self, page_index, raw_items, body, total, has_more, next_cursor, fetched):
        if not raw_items:
            return False, None
        if has_more is not None:
            return bool(has_more), None
        if total is not None:
            return fetched + len(raw_items) < total, None
        return len(raw_items) >= self.cfg.page_size, None


class CursorPaginator(Paginator):
    """游标分页：由响应体返回 next_cursor。"""

    strategy = "cursor"

    def build(self, page_index, page_size, cursor, watermark_from, watermark_to) -> PageRequest:
        params = {self.cfg.size_param: page_size}
        cur = cursor if cursor is not None else self.cfg.start_cursor
        if cur:
            params[self.cfg.cursor_param] = cur
        if self.cfg.watermark_param and watermark_from:
            params[self.cfg.watermark_param] = watermark_from
        if self.cfg.watermark_end_param and watermark_to:
            params[self.cfg.watermark_end_param] = watermark_to
        return PageRequest(params=params, page_index=page_index, cursor=cur)

    def next_state(self, page_index, raw_items, body, total, has_more, next_cursor, fetched):
        if not raw_items:
            return False, None
        if has_more is not None:
            return bool(has_more), next_cursor
        return bool(next_cursor), next_cursor


class KeysetPaginator(Paginator):
    """主键游标分页（keyset）：after_id + 水位 since。

    相比 offset 的优势：深翻页不会越翻越慢，且天然不受上游数据插入导致的偏移漂移影响，
    这正是「不重复不漏单」的基础。
    """

    strategy = "keyset"

    def build(self, page_index, page_size, cursor, watermark_from, watermark_to) -> PageRequest:
        params = {self.cfg.size_param: page_size}
        if self.cfg.watermark_param and watermark_from:
            params[self.cfg.watermark_param] = watermark_from
        if self.cfg.watermark_end_param and watermark_to:
            params[self.cfg.watermark_end_param] = watermark_to
        if cursor:
            params[self.cfg.key_param] = cursor
        return PageRequest(params=params, page_index=page_index, cursor=cursor)

    def next_state(self, page_index, raw_items, body, total, has_more, next_cursor, fetched):
        if not raw_items:
            return False, None
        # keyset 的游标就是本页最后一条的主键，由引擎回填
        return len(raw_items) >= self.cfg.page_size, None


_STRATEGIES: dict[str, type[Paginator]] = {
    "offset": OffsetPaginator,
    "page": PageNumberPaginator,
    "cursor": CursorPaginator,
    "keyset": KeysetPaginator,
    "none": OffsetPaginator,
}


def build_paginator(cfg: PaginationConfig) -> Paginator:
    cls = _STRATEGIES.get(cfg.strategy, OffsetPaginator)
    return cls(cfg)
