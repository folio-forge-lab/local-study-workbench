# -*- coding: utf-8 -*-
"""极简 HTML DOM + CSS 选择器子集（纯标准库）。

支持：标签、``#id``、``.class``、``[attr]``、``[attr=value]`` 以及
以空格分隔的后代组合器。足够覆盖常见公开通知列表的抓取需求，
不引入第三方解析库。
"""
from __future__ import annotations

import re
from html.parser import HTMLParser

VOID_TAGS = {
    "area", "base", "br", "col", "embed", "hr", "img", "input", "link",
    "meta", "param", "source", "track", "wbr",
}
COMPOUND_RE = re.compile(
    r"(?P<tag>[A-Za-z][A-Za-z0-9_-]*|\*)"
    r"|#(?P<id>[A-Za-z0-9_-]+)"
    r"|\.(?P<cls>[A-Za-z0-9_-]+)"
    r"|\[(?P<attr>[A-Za-z0-9_:-]+)(?:=(?P<val>\"[^\"]*\"|'[^']*'|[^\]\s]+))?\]")


class SelectorError(ValueError):
    pass


class Node:
    __slots__ = ("tag", "attrs", "children", "parent", "texts")

    def __init__(self, tag: str, attrs: dict[str, str] | None = None,
                 parent: "Node | None" = None) -> None:
        self.tag = tag.lower()
        self.attrs = dict(attrs or {})
        self.children: list[Node] = []
        self.parent = parent
        self.texts: list[str] = []

    def text(self) -> str:
        parts = list(self.texts)
        for child in self.children:
            parts.append(child.text())
        return re.sub(r"\s+", " ", "".join(parts)).strip()

    def iter_descendants(self):
        for child in self.children:
            yield child
            yield from child.iter_descendants()


class _MiniParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = Node("__root__")
        self.current = self.root

    def handle_starttag(self, tag, attrs):
        node = Node(tag, {key.lower(): (value or "") for key, value in attrs},
                    self.current)
        self.current.children.append(node)
        if tag.lower() not in VOID_TAGS:
            self.current = node

    def handle_startendtag(self, tag, attrs):
        node = Node(tag, {key.lower(): (value or "") for key, value in attrs},
                    self.current)
        self.current.children.append(node)

    def handle_endtag(self, tag):
        tag = tag.lower()
        node = self.current
        while node is not self.root and node.tag != tag:
            node = node.parent or self.root
        if node is not self.root:
            self.current = node.parent or self.root

    def handle_data(self, data):
        if data and data.strip():
            self.current.texts.append(data)


def parse_html(text: str) -> Node:
    parser = _MiniParser()
    parser.feed(str(text or ""))
    parser.close()
    return parser.root


def _parse_compounds(selector: str) -> list[dict]:
    selector = re.sub(r"\s+", " ", str(selector or "").strip())
    if not selector:
        raise SelectorError("CSS 选择器不能为空。")
    compounds: list[dict] = []
    for chunk in selector.split(" "):
        if not chunk:
            continue
        compound = {"tag": "", "id": "", "classes": [], "attrs": []}
        position = 0
        matched_any = False
        while position < len(chunk):
            match = COMPOUND_RE.match(chunk, position)
            if not match:
                raise SelectorError(f"不支持的 CSS 选择器片段：{chunk[position:]!r}")
            matched_any = True
            if match.group("tag"):
                compound["tag"] = match.group("tag").lower()
            elif match.group("id"):
                compound["id"] = match.group("id")
            elif match.group("cls"):
                compound["classes"].append(match.group("cls"))
            elif match.group("attr"):
                value = match.group("val") or ""
                if value[:1] in ("'", '"') and value[-1:] == value[:1]:
                    value = value[1:-1]
                compound["attrs"].append((match.group("attr").lower(), value))
            position = match.end()
        if not matched_any:
            raise SelectorError(f"无法解析选择器片段：{chunk!r}")
        compounds.append(compound)
    if not compounds:
        raise SelectorError("CSS 选择器不能为空。")
    return compounds


def _matches(node: Node, compound: dict) -> bool:
    if compound["tag"] and compound["tag"] != "*" and node.tag != compound["tag"]:
        return False
    if compound["id"] and node.attrs.get("id") != compound["id"]:
        return False
    if compound["classes"]:
        classes = set(node.attrs.get("class", "").split())
        if any(name not in classes for name in compound["classes"]):
            return False
    for name, value in compound["attrs"]:
        if name not in node.attrs:
            return False
        if value and node.attrs.get(name) != value:
            return False
    return True


def select(root: Node, selector: str) -> list[Node]:
    """返回文档顺序的全部匹配节点。"""
    compounds = _parse_compounds(selector)
    results: list[Node] = []
    for node in root.iter_descendants():
        if not _matches(node, compounds[-1]):
            continue
        ancestor = node.parent
        remaining = len(compounds) - 2
        while remaining >= 0 and ancestor is not None and ancestor is not root:
            if _matches(ancestor, compounds[remaining]):
                remaining -= 1
            ancestor = ancestor.parent
        if remaining < 0:
            results.append(node)
    return results
