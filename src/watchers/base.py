# -*- coding: utf-8 -*-
"""BaseWatcher 抽象基类与规则引擎（关键词 / 截止提取 / 过期跳过 / 去重 ID）。"""
from __future__ import annotations

import hashlib
from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Callable

from .dates import due_is_past, extract_due, normalize_published

Fetcher = Callable[..., bytes]


class WatcherError(RuntimeError):
    pass


@dataclass
class RawItem:
    uid: str = ""
    title: str = ""
    url: str = ""
    summary: str = ""
    published_at: str = ""
    date_text: str = ""


class BaseWatcher(ABC):
    """所有公开数据源适配器的共同基类。

    子类只需实现 ``fetch_items``；过滤、截止提取、事件 ID 与过期保护
    统一由本基类提供，保证三种适配器行为一致。
    """

    source_type = ""

    def __init__(self, target: dict[str, Any],
                 rules: dict[str, Any]) -> None:
        self.target = dict(target or {})
        self.rules = dict(rules or {})
        self.name = str(self.target.get("name") or self.target.get("url")
                        or self.source_type or "watcher").strip()
        self.course = str(self.target.get("course") or "").strip()
        self.url = str(self.target.get("url") or "").strip()

    def setting(self, key: str, default: Any = None) -> Any:
        if key in self.target and self.target[key] not in (None, ""):
            return self.target[key]
        if key in self.rules and self.rules[key] not in (None, ""):
            return self.rules[key]
        return default

    def keywords(self) -> list[str]:
        values: list[str] = []
        for source in (self.rules.get("keywords"), self.target.get("keywords")):
            for item in source or []:
                keyword = str(item).strip()
                if keyword and keyword not in values:
                    values.append(keyword)
        return values

    def allow_past(self) -> bool:
        raw = self.setting("allow_past", False)
        if isinstance(raw, bool):
            return raw
        return str(raw).strip().lower() in ("1", "true", "yes", "on", "是")

    def timeout(self) -> int:
        try:
            return max(1, int(self.setting("timeout_sec", 10)))
        except (TypeError, ValueError):
            return 10

    def min_interval_sec(self) -> int:
        try:
            return max(0, int(self.setting("min_interval_sec", 900)))
        except (TypeError, ValueError):
            return 900

    def matched_keywords(self, item: RawItem) -> list[str]:
        haystack = f"{item.title} {item.summary}".casefold()
        return [keyword for keyword in self.keywords()
                if keyword.casefold() in haystack]

    def event_id(self, item: RawItem) -> str:
        seed = "|".join((self.source_type, self.name,
                         item.uid or item.url or item.title))
        return "evt-" + hashlib.sha1(seed.encode("utf-8")).hexdigest()[:12]

    @abstractmethod
    def fetch_items(self, fetcher: Fetcher) -> list[RawItem]:
        """拉取并解析数据源，返回原始条目列表（不得写入任何文件）。"""

    def process_items(self, items: list[RawItem], now: datetime) -> dict[str, Any]:
        events: list[dict[str, Any]] = []
        stats = {"skipped_past": 0, "skipped_keywords": 0, "skipped_empty": 0}
        detected = now.strftime("%Y-%m-%d %H:%M:%S")
        for item in items:
            title = str(item.title or "").strip()
            if not title:
                stats["skipped_empty"] += 1
                continue
            matched = self.matched_keywords(item)
            if self.keywords() and not matched:
                stats["skipped_keywords"] += 1
                continue
            due = extract_due(
                " ".join(part for part in (title, item.summary, item.date_text)
                         if part), now)
            if due and due_is_past(due, now) and not self.allow_past():
                stats["skipped_past"] += 1
                continue
            events.append({
                "event_id": self.event_id(item),
                "target": self.name,
                "course": self.course,
                "title": title,
                "url": str(item.url or "").strip(),
                "summary": str(item.summary or "").strip()[:300],
                "published_at": normalize_published(item.published_at),
                "detected_at": detected,
                "status": "new",
                "matched_keywords": matched,
                "ddl_id": None,
                "due": due,
                "source_type": self.source_type,
            })
        return {"events": events, **stats}
