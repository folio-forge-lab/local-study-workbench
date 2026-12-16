# -*- coding: utf-8 -*-
"""Quick Inbox 数据层：灵感剪藏的本地存储与轻量标题抓取。

数据文件：``<工作区>/clips/clips.json``（原子写 + FileLock）。
链接标题在后台线程中抓取，超时 / 离线 / 解析失败时静默降级，
始终保留原链接，不阻塞保存与页面请求。
"""
from __future__ import annotations

import copy
import html as html_lib
import json
import re
import threading
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable
from urllib.parse import quote, urlsplit

from src.common.atomic import atomic_write_json, atomic_write_text
from src.common.locking import FileLock

SCHEMA_VERSION = "1.0"
MAX_CONTENT_CHARS = 20000
MAX_TITLE_CHARS = 200
MAX_TAG_CHARS = 24
MAX_TAGS = 12
MAX_SAVED_TO = 20
TITLE_TIMEOUT_SEC = 4.0
TITLE_MAX_BYTES = 256 * 1024
SPACE_CATEGORIES = {"life", "project"}
SPACE_FOLDER = "剪藏"
CLIP_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
URL_RE = re.compile(r"https?://[^\s<>\"']+", re.IGNORECASE)
TRAILING_PUNCT = ".,;:!?)]}，。；：！？）】》"
SAFE_NAME_RE = re.compile(r'[\\/:*?"<>|\x00-\x1f]')


class ClipError(ValueError):
    """可安全展示给用户的剪藏操作错误。"""


def store_path(workspace) -> Path:
    return Path(workspace.root) / "clips" / "clips.json"


def _stamp(now: datetime | None = None) -> str:
    return (now or datetime.now()).astimezone().isoformat(timespec="seconds")


def _empty() -> dict[str, Any]:
    return {"schema_version": SCHEMA_VERSION, "updated_at": "",
            "clips": []}


def _clean_text(value: Any, limit: int = 0) -> str:
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    return text[:limit] if limit > 0 else text


def _normalize_tags(value: Any) -> list[str]:
    if isinstance(value, str):
        parts = re.split(r"[,，\s]+", value)
    elif isinstance(value, (list, tuple)):
        parts = [str(item) for item in value]
    else:
        parts = []
    tags: list[str] = []
    seen: set[str] = set()
    for part in parts:
        tag = _clean_text(part, MAX_TAG_CHARS).lstrip("#").strip()
        if not tag or tag.casefold() in seen:
            continue
        seen.add(tag.casefold())
        tags.append(tag)
        if len(tags) >= MAX_TAGS:
            break
    return tags


def extract_url(content: str) -> str:
    match = URL_RE.search(str(content or ""))
    if not match:
        return ""
    url = match.group(0).rstrip(TRAILING_PUNCT)
    try:
        parsed = urlsplit(url)
    except ValueError:
        return ""
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return ""
    return url


def _url_only(content: str, url: str) -> bool:
    if not url:
        return False
    rest = str(content or "").replace(url, "", 1).strip()
    return not rest.strip(TRAILING_PUNCT + " \t\r\n")


def _default_title(content: str, url: str, url_only: bool) -> str:
    if url and url_only:
        return url[:MAX_TITLE_CHARS]
    for line in str(content or "").splitlines():
        line = _clean_text(line)
        if line:
            return line[:MAX_TITLE_CHARS]
    return url[:MAX_TITLE_CHARS] or "未命名剪藏"


def _load(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return _empty()
    if not isinstance(data, dict):
        return _empty()
    clips: list[dict[str, Any]] = []
    for item in data.get("clips") or []:
        if not isinstance(item, dict):
            continue
        clip_id = str(item.get("id") or "").strip()
        content = str(item.get("content") or "")
        if not clip_id or not content.strip() or not CLIP_ID_RE.match(clip_id):
            continue
        url = extract_url(str(item.get("url") or ""))
        kind = "link" if url else "text"
        if str(item.get("kind") or "").strip() == "text" and not url:
            kind = "text"
        payload = {
            "id": clip_id,
            "kind": kind,
            "content": content[:MAX_CONTENT_CHARS],
            "url": url,
            "title": _clean_text(item.get("title"), MAX_TITLE_CHARS) or
                     _default_title(content, url, bool(url)),
            "tags": _normalize_tags(item.get("tags")),
            "archived": bool(item.get("archived")),
            "semester": str(item.get("semester") or ""),
            "created_at": str(item.get("created_at") or ""),
            "updated_at": str(item.get("updated_at") or ""),
            "saved_to": [],
        }
        for saved in item.get("saved_to") or []:
            if not isinstance(saved, dict):
                continue
            saved_kind = str(saved.get("kind") or "").strip().lower()
            if saved_kind == "ddl":
                try:
                    ddl_id = int(saved.get("ddl_id") or 0)
                except (TypeError, ValueError):
                    ddl_id = 0
                if ddl_id <= 0:
                    continue
                payload["saved_to"].append({
                    "kind": "ddl",
                    "ddl_id": ddl_id,
                    "title": str(saved.get("title") or "").strip(),
                    "start_at": str(saved.get("start_at") or "").strip(),
                    "due": str(saved.get("due") or "").strip(),
                    "at": str(saved.get("at") or ""),
                })
                continue
            space = str(saved.get("space") or "").strip()
            rel = str(saved.get("path") or "").replace("\\", "/").strip()
            if not space or not rel or rel.startswith("/") or \
                    ".." in rel.split("/"):
                continue
            payload["saved_to"].append({
                "kind": saved_kind or "space",
                "space": space,
                "space_name": str(saved.get("space_name") or "").strip(),
                "semester": str(saved.get("semester") or ""),
                "path": rel,
                "url": str(saved.get("url") or ""),
                "at": str(saved.get("at") or ""),
            })
        payload["saved_to"] = payload["saved_to"][-MAX_SAVED_TO:]
        clips.append(payload)
    return {"schema_version": SCHEMA_VERSION,
            "updated_at": str(data.get("updated_at") or ""),
            "clips": clips}


def _lock(path: Path) -> FileLock:
    return FileLock(str(path) + ".lock", tag="clips", timeout=10.0)


def _save(path: Path, data: dict[str, Any], now: datetime | None = None) -> None:
    data["schema_version"] = SCHEMA_VERSION
    data["updated_at"] = _stamp(now)
    atomic_write_json(path, data)


def _next_id(data: dict[str, Any]) -> str:
    best = 0
    for clip in data["clips"]:
        suffix = str(clip.get("id") or "").rsplit("-", 1)[-1]
        if suffix.isdigit():
            best = max(best, int(suffix))
    return f"c-{best + 1:04d}"


def _find(data: dict[str, Any], clip_id: Any) -> dict[str, Any]:
    wanted = str(clip_id or "").strip()
    if not wanted:
        raise ClipError("请提供剪藏 ID。")
    for clip in data["clips"]:
        if clip["id"] == wanted:
            return clip
    raise ClipError(f"未找到剪藏：{wanted}")


def _copy_clip(clip: dict[str, Any]) -> dict[str, Any]:
    return copy.deepcopy(clip)


def _sorted_clips(data: dict[str, Any]) -> list[dict[str, Any]]:
    return sorted(data["clips"],
                  key=lambda item: (item.get("created_at") or "",
                                    item.get("id") or ""), reverse=True)


def create(workspace, content: Any, tags: Any = None, title: Any = "",
           *, semester: Any = "", now: datetime | None = None,
           fetch_title: bool = True) -> dict[str, Any]:
    text = str(content or "").strip()
    if not text:
        raise ClipError("剪藏内容不能为空。")
    if len(text) > MAX_CONTENT_CHARS:
        raise ClipError(f"剪藏内容最多 {MAX_CONTENT_CHARS} 个字符。")
    url = extract_url(text)
    url_only = _url_only(text, url)
    provided_title = _clean_text(title, MAX_TITLE_CHARS)
    final_title = provided_title or _default_title(text, url, url_only)
    path = store_path(workspace)
    with _lock(path):
        data = _load(path)
        clip = {
            "id": _next_id(data),
            "kind": "link" if url else "text",
            "content": text,
            "url": url,
            "title": final_title,
            "tags": _normalize_tags(tags),
            "archived": False,
            "semester": str(semester
                            or getattr(workspace, "semester_id", "") or ""),
            "created_at": _stamp(now),
            "updated_at": _stamp(now),
            "saved_to": [],
        }
        data["clips"].append(clip)
        _save(path, data, now)
        result = _copy_clip(clip)
    if url and url_only and not provided_title and fetch_title:
        _schedule_enrichment(workspace.root, clip["id"], url)
    return result


def list_clips(workspace, query: Any = "", include_archived: bool = False,
               limit: int | None = None) -> list[dict[str, Any]]:
    data = _load(store_path(workspace))
    needle = str(query or "").strip().casefold().lstrip("#")
    clips = []
    for clip in _sorted_clips(data):
        if clip.get("archived") and not include_archived:
            continue
        if needle:
            haystack = " ".join([
                clip.get("title") or "", clip.get("content") or "",
                clip.get("url") or "", " ".join(clip.get("tags") or []),
            ]).casefold()
            if needle not in haystack:
                continue
        clips.append(_copy_clip(clip))
    if isinstance(limit, int) and limit > 0:
        clips = clips[:limit]
    return clips


def archive(workspace, clip_id: Any, archived: Any = True, *,
            now: datetime | None = None) -> dict[str, Any]:
    value = _as_bool(archived, True)
    path = store_path(workspace)
    with _lock(path):
        data = _load(path)
        clip = _find(data, clip_id)
        clip["archived"] = value
        clip["updated_at"] = _stamp(now)
        _save(path, data, now)
        return _copy_clip(clip)


def _as_bool(value: Any, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ("1", "true", "yes", "on", "是")


def _safe_filename(title: str, clip_id: str) -> str:
    name = SAFE_NAME_RE.sub("-", _clean_text(title, 60)).strip(" .-")
    name = re.sub(r"\s+", " ", name)
    return f"{clip_id}-{name or 'clip'}.md"


def _markdown(clip: dict[str, Any], space_name: str,
              stamp: str) -> str:
    tags = " ".join("#" + tag for tag in clip.get("tags") or []) or "（无）"
    source = clip.get("url") or "手动记录"
    return (
        f"# {clip.get('title') or clip['id']}\n\n"
        f"- 剪藏编号：{clip['id']}\n"
        f"- 记录时间：{clip.get('created_at') or ''}\n"
        f"- 来源：{source}\n"
        f"- 标签：{tags}\n"
        f"- 转存空间：{space_name}\n"
        f"- 转存时间：{stamp}\n\n"
        f"{clip.get('content') or ''}\n\n"
        "---\n\n"
        "> 由 FolioForge「灵感剪藏」转存。\n"
    )


def to_space(workspace, clip_id: Any, space_slug: Any, *,
             semester: Any = "", now: datetime | None = None
             ) -> dict[str, Any]:
    """把一条剪藏写成指定生活 / 项目空间里的 Markdown 资料。"""
    slug = str(space_slug or "").strip()
    if not slug:
        raise ClipError("请选择目标空间。")
    path = store_path(workspace)
    with _lock(path):
        data = _load(path)
        clip = _copy_clip(_find(data, clip_id))
    wanted_semester = str(semester or clip.get("semester") or "").strip()
    binding = workspace._find_binding(slug, wanted_semester or None)
    if binding is None:
        binding = workspace.binding(slug)
    category = str(binding.category or "").strip().lower()
    if category not in SPACE_CATEGORIES:
        raise ClipError("只能转存到生活（life）或项目（project）空间。")
    stamp = _stamp(now)
    space_name = binding.display_name or binding.course_slug
    semester_id = workspace.semester_of(binding)
    year = str((now or datetime.now()).year)
    filename = _safe_filename(clip.get("title") or "", clip["id"])
    base = (workspace.course_dir(binding.course_slug, semester_id) /
            "materials").resolve()
    target = (base / SPACE_FOLDER / year / filename).resolve()
    try:
        target.relative_to(base)
    except ValueError:
        raise ClipError("资料路径越界。") from None
    relative = target.relative_to(base).as_posix()
    atomic_write_text(target, _markdown(clip, space_name, stamp))
    file_url = "/api/file?course=%s&root=materials&path=%s" % (
        quote(binding.course_slug, safe=""), quote(relative, safe="/"))
    entry = {
        "space": binding.course_slug,
        "space_name": space_name,
        "semester": semester_id,
        "path": relative,
        "url": file_url,
        "at": stamp,
    }
    with _lock(path):
        data = _load(path)
        clip = _find(data, clip_id)
        saved = [item for item in clip.get("saved_to") or []
                 if not (item.get("space") == entry["space"] and
                         item.get("path") == entry["path"])]
        saved.append(entry)
        clip["saved_to"] = saved[-MAX_SAVED_TO:]
        clip["updated_at"] = stamp
        _save(path, data, now)
        clip = _copy_clip(clip)
    return {
        "ok": True,
        "space": {"slug": binding.course_slug, "name": space_name,
                  "category": category},
        "path": relative,
        "url": file_url,
        "clip": clip,
        "message": f"已转存到「{space_name}」资料库。",
    }


def to_ddl(workspace, clip_id: Any, payload: dict[str, Any] | None = None, *,
           now: datetime | None = None) -> dict[str, Any]:
    """把一条剪藏一键转为待办 DDL。"""
    payload = payload if isinstance(payload, dict) else {}
    path = store_path(workspace)
    with _lock(path):
        data = _load(path)
        clip = _copy_clip(_find(data, clip_id))
    due = str(payload.get("due") or "").strip()
    if not due:
        due_dt = (now or datetime.now()) + timedelta(days=1)
        due = due_dt.strftime("%Y-%m-%d") + " 23:59"
    start_at = str(payload.get("start_at") or "").strip()
    course = str(payload.get("course") or "").strip()
    from src.planner.ddl import add_ddl
    item = add_ddl(
        Path(workspace.root) / "ddls.json",
        course=course,
        title=str(clip.get("title") or clip.get("content") or clip["id"])[:200],
        due=due,
        start_at=start_at,
        note=str(clip.get("content") or "")[:2000],
        link=str(clip.get("url") or ""),
        source_label="quick_inbox",
        semester=str(clip.get("semester") or ""),
        now=now)
    stamp = _stamp(now)
    entry = {
        "kind": "ddl",
        "ddl_id": int(item.get("id") or 0),
        "title": item.get("title") or "",
        "start_at": start_at,
        "due": due,
        "at": stamp,
    }
    with _lock(path):
        data = _load(path)
        clip = _find(data, clip_id)
        saved = [row for row in clip.get("saved_to") or []
                 if not (row.get("kind") == "ddl"
                         and row.get("ddl_id") == entry["ddl_id"])]
        saved.append(entry)
        clip["saved_to"] = saved[-MAX_SAVED_TO:]
        clip["updated_at"] = stamp
        _save(path, data, now)
        clip = _copy_clip(clip)
    return {
        "ok": True,
        "ddl": item,
        "ddl_id": item.get("id"),
        "clip": clip,
        "message": f"已转为待办：{item.get('title') or ''}",
    }


def to_note(workspace, clip_id: Any, space_slug: Any, *,
            semester: Any = "", now: datetime | None = None
            ) -> dict[str, Any]:
    """把一条剪藏转为任意空间（含课程空间）的资料笔记条目。"""
    slug = str(space_slug or "").strip()
    if not slug:
        raise ClipError("请选择目标空间。")
    path = store_path(workspace)
    with _lock(path):
        data = _load(path)
        clip = _copy_clip(_find(data, clip_id))
    wanted_semester = str(semester or clip.get("semester") or "").strip()
    binding = workspace._find_binding(slug, wanted_semester or None)
    if binding is None:
        binding = workspace.binding(slug)
    category = str(binding.category or "").strip().lower()
    stamp = _stamp(now)
    space_name = binding.display_name or binding.course_slug
    semester_id = workspace.semester_of(binding)
    year = str((now or datetime.now()).year)
    filename = _safe_filename(clip.get("title") or "", clip["id"])
    base = (workspace.course_dir(binding.course_slug, semester_id)
            / "materials").resolve()
    target = (base / "导入笔记" / year / filename).resolve()
    try:
        target.relative_to(base)
    except ValueError:
        raise ClipError("资料路径越界。") from None
    target.parent.mkdir(parents=True, exist_ok=True)
    relative = target.relative_to(base).as_posix()
    atomic_write_text(target, _markdown(clip, space_name, stamp))
    file_url = "/api/file?course=%s&root=materials&path=%s" % (
        quote(binding.course_slug, safe=""), quote(relative, safe="/"))
    entry = {
        "kind": "note",
        "space": binding.course_slug,
        "space_name": space_name,
        "semester": semester_id,
        "path": relative,
        "url": file_url,
        "at": stamp,
    }
    with _lock(path):
        data = _load(path)
        clip = _find(data, clip_id)
        saved = [row for row in clip.get("saved_to") or []
                 if not (row.get("space") == entry["space"]
                         and row.get("path") == entry["path"])]
        saved.append(entry)
        clip["saved_to"] = saved[-MAX_SAVED_TO:]
        clip["updated_at"] = stamp
        _save(path, data, now)
        clip = _copy_clip(clip)
    return {
        "ok": True,
        "space": {"slug": binding.course_slug, "name": space_name,
                  "category": category},
        "path": relative,
        "url": file_url,
        "clip": clip,
        "message": f"已转为「{space_name}」课程笔记条目。",
    }


def extract_title(markup: str) -> str:
    match = re.search(r"<title[^>]*>(.*?)</title>", str(markup or ""),
                      re.IGNORECASE | re.DOTALL)
    if not match:
        return ""
    text = html_lib.unescape(match.group(1))
    return _clean_text(text, MAX_TITLE_CHARS)


def fetch_url_title(url: str, timeout: float = TITLE_TIMEOUT_SEC) -> str:
    """轻量抓取网页 <title>；任何异常都降级为空字符串。"""
    try:
        parsed = urlsplit(url)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            return ""
        request = urllib.request.Request(
            url, headers={"User-Agent": "FolioForge-QuickInbox/1.0"})
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read(TITLE_MAX_BYTES)
            charset = response.headers.get_content_charset() or "utf-8"
            markup = raw.decode(charset, errors="replace")
        return extract_title(markup)
    except Exception:  # noqa: BLE001 - 标题抓取不得影响保存
        return ""


def enrich_title(workspace, clip_id: str, *,
                 fetcher: Callable[[str], str] | None = None,
                 url: str = "") -> bool:
    """在后台补全链接标题；仅当标题仍为原链接时更新。"""
    path = store_path(workspace)
    with _lock(path):
        data = _load(path)
        try:
            clip = _find(data, clip_id)
        except ClipError:
            return False
        target_url = clip.get("url") or url
        if not target_url or (clip.get("title") not in ("", target_url)):
            return False
    try:
        title = (fetcher or fetch_url_title)(target_url)
    except Exception:  # noqa: BLE001 - 抓取器异常同样忽略
        return False
    title = _clean_text(title, MAX_TITLE_CHARS)
    if not title:
        return False
    with _lock(path):
        data = _load(path)
        try:
            clip = _find(data, clip_id)
        except ClipError:
            return False
        if clip.get("title") not in ("", target_url):
            return False
        clip["title"] = title
        clip["updated_at"] = _stamp()
        _save(path, data)
    return True


def _schedule_enrichment(root: Path, clip_id: str, url: str) -> None:
    worker = threading.Thread(
        target=_enrich_worker, args=(str(root), clip_id, url),
        name=f"clip-title-{clip_id}", daemon=True)
    worker.start()


def _enrich_worker(root: str, clip_id: str, url: str) -> None:
    try:
        from src.common.workspace import Workspace
        enrich_title(Workspace.open(root), clip_id, url=url)
    except Exception:  # noqa: BLE001 - 后台线程不得影响主流程
        return


def summary(workspace, *, now: datetime | None = None,
            limit: int = 3) -> dict[str, Any]:
    data = _load(store_path(workspace))
    clips = _sorted_clips(data)
    active = [clip for clip in clips if not clip.get("archived")]
    today = (now or datetime.now()).date().isoformat()
    return {
        "ok": True,
        "clips": [_copy_clip(clip) for clip in active[:max(0, limit)]],
        "stats": {
            "total": len(active),
            "today": sum(1 for clip in active
                         if str(clip.get("created_at") or "")[:10] == today),
            "archived": len(clips) - len(active),
        },
        "updated_at": data.get("updated_at") or "",
    }
