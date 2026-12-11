# -*- coding: utf-8 -*-
"""三种开箱即用的公开数据源适配器：RSS / GitHub Releases / HTML 列表。"""
from __future__ import annotations

import html
import json
import re
import xml.etree.ElementTree as ET
from urllib.parse import urljoin

from .base import BaseWatcher, Fetcher, RawItem, WatcherError
from .html_select import SelectorError, parse_html, select

_TAG_RE = re.compile(r"<[^>]+>")


def _strip_html(text: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(_TAG_RE.sub(" ", str(text or ""))))
    

def _local(tag: str) -> str:
    return str(tag).rsplit("}", 1)[-1].lower()


def _child_text(node: ET.Element, names: tuple[str, ...]) -> str:
    for child in node:
        if _local(child.tag) in names:
            return (child.text or "").strip()
    return ""


def _atom_link(node: ET.Element) -> str:
    fallback = ""
    for child in node:
        if _local(child.tag) != "link":
            continue
        href = (child.get("href") or child.text or "").strip()
        if not href:
            continue
        if (child.get("rel") or "alternate") == "alternate":
            return href
        fallback = fallback or href
    return fallback


class RssWatcher(BaseWatcher):
    """标准 RSS 2.0 / Atom 订阅源。"""

    source_type = "rss"

    def fetch_items(self, fetcher: Fetcher) -> list[RawItem]:
        if not self.url:
            raise WatcherError(f"RSS 目标 {self.name} 缺少 url。")
        payload = fetcher(self.url, timeout=self.timeout(), headers={
            "Accept": "application/rss+xml, application/atom+xml, "
                      "application/xml, text/xml;q=0.9, */*;q=0.5"})
        text = payload.decode("utf-8", "replace") if isinstance(payload, bytes) \
            else str(payload)
        try:
            root = ET.fromstring(text.lstrip("\ufeff"))
        except ET.ParseError as exc:
            raise WatcherError(f"RSS 解析失败：{exc}") from exc
        root_name = _local(root.tag)
        items: list[RawItem] = []
        if root_name == "feed":
            for entry in (node for node in root.iter()
                          if _local(node.tag) == "entry"):
                title = _child_text(entry, ("title",))
                link = _atom_link(entry)
                summary = _child_text(entry, ("summary", "content"))
                published = _child_text(entry, ("published", "updated"))
                uid = _child_text(entry, ("id",)) or link
                items.append(RawItem(
                    uid=uid, title=_strip_html(title), url=link,
                    summary=_strip_html(summary)[:500],
                    published_at=published))
            return items
        for entry in (node for node in root.iter() if _local(node.tag) == "item"):
            title = _child_text(entry, ("title",))
            link = _child_text(entry, ("link",))
            summary = _child_text(entry, ("description", "summary"))
            published = _child_text(entry, ("pubdate", "published", "date"))
            uid = _child_text(entry, ("guid",)) or link
            items.append(RawItem(
                uid=uid, title=_strip_html(title), url=link,
                summary=_strip_html(summary)[:500],
                published_at=published))
        return items


class GithubReleaseWatcher(BaseWatcher):
    """公开仓库 Releases / Tags 更新。"""

    source_type = "github_release"

    def _api_url(self) -> str:
        if self.url:
            return self.url
        repo = str(self.target.get("repo") or "").strip()
        if not repo:
            raise WatcherError(
                f"GitHub 目标 {self.name} 需要 repo=owner/name 或 url。")
        kind = str(self.setting("kind", "releases") or "releases").lower()
        suffix = "tags" if kind == "tags" else "releases"
        return f"https://api.github.com/repos/{repo}/{suffix}"

    def fetch_items(self, fetcher: Fetcher) -> list[RawItem]:
        payload = fetcher(self._api_url(), timeout=self.timeout(), headers={
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28"})
        text = payload.decode("utf-8", "replace") if isinstance(payload, bytes) \
            else str(payload)
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise WatcherError(f"GitHub 响应不是合法 JSON：{exc}") from exc
        if not isinstance(data, list):
            message = data.get("message") if isinstance(data, dict) else ""
            raise WatcherError(f"GitHub 响应异常：{message or '预期数组'}")
        repo = str(self.target.get("repo") or "").strip()
        kind = str(self.setting("kind", "releases") or "releases").lower()
        items: list[RawItem] = []
        for entry in data:
            if not isinstance(entry, dict):
                continue
            if kind == "tags":
                tag = str(entry.get("name") or "").strip()
                if not tag:
                    continue
                url = f"https://github.com/{repo}/releases/tag/{tag}" if repo else ""
                items.append(RawItem(
                    uid=tag, title=f"Tag {tag}", url=url,
                    summary=str((entry.get("commit") or {}).get("sha") or ""),
                    published_at=""))
                continue
            tag = str(entry.get("tag_name") or entry.get("name") or "").strip()
            title = str(entry.get("name") or tag).strip()
            if not title:
                continue
            items.append(RawItem(
                uid=str(entry.get("id") or tag),
                title=title,
                url=str(entry.get("html_url") or ""),
                summary=str(entry.get("body") or "")[:500],
                published_at=str(entry.get("published_at")
                                 or entry.get("created_at") or "")))
        return items


class HtmlSelectorWatcher(BaseWatcher):
    """公开网页通知列表：通用 CSS 选择器 + 链接提取。"""

    source_type = "html_selector"

    def _first(self, node, selector: str):
        if not selector:
            return None
        nodes = select(node, selector)
        return nodes[0] if nodes else None

    def fetch_items(self, fetcher: Fetcher) -> list[RawItem]:
        if not self.url:
            raise WatcherError(f"HTML 目标 {self.name} 缺少 url。")
        selector = str(self.target.get("selector") or "").strip()
        if not selector:
            raise WatcherError(
                f"HTML 目标 {self.name} 需要 selector（如 li.notice）。")
        payload = fetcher(self.url, timeout=self.timeout(), headers={
            "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.5"})
        text = payload.decode("utf-8", "replace") if isinstance(payload, bytes) \
            else str(payload)
        root = parse_html(text)
        try:
            nodes = select(root, selector)
        except SelectorError as exc:
            raise WatcherError(f"选择器无效：{exc}") from exc
        link_selector = str(self.target.get("link_selector") or "a").strip()
        title_selector = str(self.target.get("title_selector") or "").strip()
        date_selector = str(self.target.get("date_selector") or "").strip()
        published_selector = str(self.target.get("published_selector")
                                 or "").strip()
        base = str(self.target.get("base_url") or self.url)
        items: list[RawItem] = []
        seen_urls: set[str] = set()
        for node in nodes:
            link_node = node if node.tag == "a" else self._first(node,
                                                                link_selector)
            href = (link_node.attrs.get("href") if link_node else "") or ""
            href = href.strip()
            if not href:
                continue
            absolute = urljoin(base, href)
            if absolute in seen_urls:
                continue
            seen_urls.add(absolute)
            title_node = self._first(node, title_selector) if title_selector \
                else link_node
            title = (title_node.text() if title_node else "") or \
                (link_node.text() if link_node else "") or node.text()
            date_node = self._first(node, date_selector) if date_selector else None
            published_node = self._first(node, published_selector) \
                if published_selector else None
            items.append(RawItem(
                uid=absolute,
                title=title.strip(),
                url=absolute,
                summary=node.text()[:500],
                published_at=published_node.text() if published_node else "",
                date_text=date_node.text() if date_node else ""))
        return items
