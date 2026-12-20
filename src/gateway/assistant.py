# -*- coding: utf-8 -*-
"""网页 AI 助手附件与邮件草稿桥接（公共内核侧，不依赖任何私有仓库）。

职责：

* 附件上传（multipart/form-data）落盘到 ``<工作区>/state/assistant_attachments/``，
  返回 ``attachment_ids`` 与缩略图预览 URL；
* 通过环境变量 ``STUDY_WORKBENCH_MAIL_HOOK`` 或显式注入加载私有邮件钩子
  （外部桥接提供的 ``MailDraftManager`` + 发信器），复用与微信端
  相同的草稿预览、修改、确认发送与空附件硬拦截逻辑；
* 未加载私有钩子时接口返回明确的 ``mail_unavailable`` 错误，不静默降级。
"""
from __future__ import annotations

import importlib
import importlib.util
import json
import os
import re
import secrets
import shutil
from collections import OrderedDict
from datetime import datetime
from email.parser import BytesParser
from email.policy import default as email_policy
from pathlib import Path
from typing import Any, Iterable, Mapping
from urllib.parse import quote

from ..common.atomic import atomic_write_json
from ..common.locking import FileLock

ASSISTANT_ATTACHMENTS_PATH = "/api/assistant/attachments"
ASSISTANT_ATTACHMENT_PREFIX = "/api/assistant/attachments/"
ASSISTANT_MAIL_DRAFT_PREFIX = "/api/assistant/mail_draft/"
MAIL_HOOK_ENV = "STUDY_WORKBENCH_MAIL_HOOK"

ATTACHMENT_DIR = Path("state") / "assistant_attachments"
ATTACHMENT_INDEX = Path("state") / "assistant_attachments.json"
MAX_ATTACHMENT_BYTES = 15 * 1024 * 1024
MAX_UPLOAD_TOTAL_BYTES = 30 * 1024 * 1024
MAX_UPLOAD_FILES = 9
ATTACHMENT_ID_RE = re.compile(r"^att-[0-9a-f]{16}$")
SESSION_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,64}$")
ATTACHMENT_MENTION_RE = re.compile(r"附件|attach", re.I)
WEB_EMPTY_ATTACHMENT_HINT = (
    "正文提到「附件」但附件列表为空，请先添加附件后再确认发送，或取消草稿。")
SAFE_NAME_RE = re.compile(r'[\\/:*?"<>|\x00-\x1f]')


class AssistantError(ValueError):
    """可直接展示给用户的附件 / 草稿错误。"""


# ------------------------------------------------------------ 附件存储 ----
def attachments_dir(root: str | Path) -> Path:
    return Path(root) / ATTACHMENT_DIR


def _index_path(root: str | Path) -> Path:
    return Path(root) / ATTACHMENT_INDEX


def _lock(root: str | Path, name: str = "assistant_attachments"):
    return FileLock(str(_index_path(root)) + ".lock",
                    tag=name, timeout=10.0)


def _safe_name(value: Any, *, limit: int = 120) -> str:
    raw = os.path.basename(str(value or "").replace("\\", "/").strip())
    cleaned = SAFE_NAME_RE.sub("-", raw).strip(" .-")
    return (cleaned or "attachment")[:limit]


def _clean_mime(value: Any, filename: str = "") -> str:
    text = str(value or "").split(";", 1)[0].strip().lower()
    if "/" in text and len(text) <= 100:
        return text
    import mimetypes
    guessed = mimetypes.guess_type(filename or "")[0]
    return guessed or "application/octet-stream"


def preview_url(attachment_id: str) -> str:
    return (ASSISTANT_ATTACHMENT_PREFIX
            + quote(str(attachment_id), safe="") + "/preview")


def _public_attachment(meta: Mapping[str, Any]) -> dict[str, Any]:
    ident = str(meta.get("id") or "")
    return {
        "id": ident,
        "name": str(meta.get("name") or "attachment"),
        "path": str(meta.get("path") or ""),
        "size": int(meta.get("size") or 0),
        "mime": str(meta.get("mime") or "application/octet-stream"),
        "created_at": str(meta.get("created_at") or ""),
        "preview_url": str(meta.get("preview_url") or preview_url(ident)),
    }


def _load_index(root: str | Path) -> dict[str, dict[str, Any]]:
    try:
        raw = json.loads(_index_path(root).read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return {}
    items = raw.get("items") if isinstance(raw, dict) else raw
    if not isinstance(items, dict):
        return {}
    out: dict[str, dict[str, Any]] = {}
    for key, value in items.items():
        if not isinstance(value, Mapping):
            continue
        ident = str(key)
        if ATTACHMENT_ID_RE.match(ident):
            out[ident] = dict(value)
    return out


def _save_index(root: str | Path, items: dict[str, dict[str, Any]]) -> None:
    _index_path(root).parent.mkdir(parents=True, exist_ok=True)
    atomic_write_json(_index_path(root), {
        "schema_version": "1.0",
        "items": items,
    })


def save_attachment(root: str | Path, filename: Any, data: bytes, *,
                    content_type: str = "") -> dict[str, Any]:
    raw = bytes(data or b"")
    if not raw:
        raise AssistantError("附件内容为空：%s" % _safe_name(filename))
    if len(raw) > MAX_ATTACHMENT_BYTES:
        raise AssistantError("单个附件需在 15MB 以内：%s" % _safe_name(filename))
    ident = "att-" + secrets.token_hex(8)
    name = _safe_name(filename)
    target_dir = attachments_dir(root)
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / ("%s_%s" % (ident, name))
    tmp = target.with_name(target.name + ".tmp")
    tmp.write_bytes(raw)
    os.replace(tmp, target)
    meta = {
        "id": ident,
        "name": name,
        "path": str(target.resolve()),
        "size": len(raw),
        "mime": _clean_mime(content_type, name),
        "created_at": datetime.now().astimezone().isoformat(
            timespec="seconds"),
        "preview_url": preview_url(ident),
    }
    with _lock(root):
        items = _load_index(root)
        items[ident] = meta
        _save_index(root, items)
    return _public_attachment(meta)


def parse_multipart(content_type: str, raw_body: bytes) -> list[dict[str, Any]]:
    """解析 ``multipart/form-data``（纯标准库），返回文件片段列表。"""
    ctype = str(content_type or "")
    if "multipart/form-data" not in ctype.lower():
        raise AssistantError("附件上传需要 multipart/form-data 请求。")
    header = ("Content-Type: " + ctype + "\r\n"
              "MIME-Version: 1.0\r\n\r\n").encode("utf-8", "replace")
    try:
        message = BytesParser(policy=email_policy).parsebytes(
            header + bytes(raw_body or b""))
    except Exception as exc:                            # noqa: BLE001
        raise AssistantError("multipart/form-data 解析失败：%s" % exc) from exc
    if not message.is_multipart():
        raise AssistantError("multipart/form-data 缺少文件分段。")
    files: list[dict[str, Any]] = []
    for part in message.iter_parts():
        filename = part.get_filename()
        if not filename:
            continue
        payload = part.get_payload(decode=True) or b""
        files.append({
            "filename": filename,
            "content_type": part.get_content_type(),
            "data": payload,
        })
    return files


def save_upload_payload(root: str | Path, content_type: str,
                        raw_body: bytes) -> dict[str, Any]:
    files = parse_multipart(content_type, raw_body)
    if not files:
        raise AssistantError("没有收到上传文件（字段名不限，需带 filename）。")
    if len(files) > MAX_UPLOAD_FILES:
        raise AssistantError("一次最多上传 %d 个附件。" % MAX_UPLOAD_FILES)
    total = sum(len(item["data"]) for item in files)
    if total > MAX_UPLOAD_TOTAL_BYTES:
        raise AssistantError("附件总大小需在 30MB 以内。")
    saved = []
    for item in files:
        row = save_attachment(
            root, item["filename"], item["data"],
            content_type=item["content_type"])
        pdf_meta = pdf_upload_meta(row.get("path"), root=root,
                                   mime=str(row.get("mime") or ""))
        if pdf_meta is not None:
            row = dict(row)
            row["pdf_meta"] = pdf_meta
        saved.append(row)
    return {
        "ok": True,
        "attachment_ids": [row["id"] for row in saved],
        "attachments": saved,
        "count": len(saved),
    }


def get_attachment(root: str | Path, attachment_id: str
                   ) -> dict[str, Any] | None:
    ident = str(attachment_id or "").strip()
    if not ATTACHMENT_ID_RE.match(ident):
        return None
    meta = _load_index(root).get(ident)
    if not isinstance(meta, dict):
        return None
    return _public_attachment(meta)


def attachment_file(root: str | Path, attachment_id: str) -> Path | None:
    meta = get_attachment(root, attachment_id)
    if not meta:
        return None
    path = Path(meta["path"])
    base = attachments_dir(root).resolve()
    try:
        resolved = path.resolve()
        resolved.relative_to(base)
    except (OSError, ValueError):
        return None
    return resolved if resolved.is_file() else None


def resolve_attachment_ids(root: str | Path,
                           ids: Iterable[Any] | None) -> list[dict[str, Any]]:
    if not isinstance(ids, (list, tuple)):
        return []
    items = _load_index(root)
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for raw in ids[:MAX_UPLOAD_FILES * 2]:
        ident = str(raw or "").strip()
        if ident in seen or ident not in items:
            continue
        meta = _public_attachment(items[ident])
        if not os.path.isfile(meta["path"]):
            continue
        seen.add(ident)
        out.append(meta)
    return out


# ------------------------------------------------------------ PDF 文本抽取 ----
PDF_MIME = "application/pdf"
PDF_MAX_PAGES_DEFAULT = 40
PDF_MAX_CHARS_DEFAULT = 16000
PDF_SCANNED_NOTE = "可能为扫描版或无文本层，已无法抽取正文，可改为上传截图或手动录入。"
PDF_MISSING_BACKEND_NOTE = (
    "未安装 pypdf 依赖，无法抽取 PDF 文本；可改为上传截图或手动录入。")
PDF_CACHE_LIMIT = 16
_PDF_TEXT_CACHE: "OrderedDict[tuple, dict[str, Any]]" = OrderedDict()


def _pdf_result(*, ok: bool, pages: int = 0, pages_read: int = 0,
                chars: int = 0, text: str = "", truncated: bool = False,
                note: str = "") -> dict[str, Any]:
    return {
        "ok": bool(ok),
        "pages": max(0, int(pages or 0)),
        "pages_read": max(0, int(pages_read or 0)),
        "chars": max(0, int(chars or 0)),
        "text": str(text or ""),
        "truncated": bool(truncated),
        "note": str(note or ""),
    }


def _has_symlink_component(path: Path, stop: Path | None = None) -> bool:
    """路径自身或其上级（到 stop 为止）含符号链接 / Windows junction 即视为不安全。"""
    current = path.absolute()
    while True:
        try:
            if current.is_symlink():
                return True
            is_junction = getattr(current, "is_junction", None)
            if callable(is_junction) and is_junction():
                return True
        except OSError:
            return True
        if stop is not None and current == stop:
            return False
        parent = current.parent
        if parent == current:
            return False
        current = parent


def extract_pdf_text(path: str | Path, *, max_pages: int = PDF_MAX_PAGES_DEFAULT,
                     max_chars: int = PDF_MAX_CHARS_DEFAULT,
                     root: str | Path | None = None,
                     mime: str = "") -> dict[str, Any]:
    """只读抽取 PDF 文本节选（不落盘、不打印正文）。

    返回 ``{ok, pages, pages_read, chars, text, truncated, note}``：
    - ``root`` 给定时会校验解析后的真实路径必须位于 ``attachments_dir(root)``
      之内（防止路径穿越），并拒绝符号链接 / junction；
    - 延迟导入 ``pypdf``，缺失时返回可读说明而不是抛异常；
    - 加密、损坏、非 PDF 文件头、扫描版无文本层均给出明确 note；
    - 按「真实路径 + 大小 + mtime + 上限」做进程内轻量缓存，同一附件追问不重复解析。
    """
    if not str(path or "").strip():
        return _pdf_result(ok=False, note="PDF 路径为空。")
    try:
        raw_path = Path(str(path))
    except (TypeError, ValueError):
        return _pdf_result(ok=False, note="PDF 路径无效。")
    base: Path | None = None
    if root is not None:
        try:
            base = attachments_dir(root).resolve()
        except OSError:
            return _pdf_result(ok=False, note="附件目录不可用。")
        if _has_symlink_component(raw_path, stop=base):
            return _pdf_result(ok=False, note="已拒绝符号链接形式的 PDF 附件。")
    elif _has_symlink_component(raw_path):
        return _pdf_result(ok=False, note="已拒绝符号链接形式的 PDF 附件。")
    try:
        if not raw_path.exists() or not raw_path.is_file():
            return _pdf_result(ok=False, note="PDF 文件不存在或不可读。")
        resolved = raw_path.resolve(strict=True)
    except OSError:
        return _pdf_result(ok=False, note="PDF 文件不存在或不可读。")
    if base is not None:
        try:
            resolved.relative_to(base)
        except ValueError:
            return _pdf_result(ok=False, note="PDF 路径不在附件目录内，已拒绝读取。")
    suffix_pdf = raw_path.suffix.lower() == ".pdf"
    mime_pdf = str(mime or "").split(";", 1)[0].strip().lower() == PDF_MIME
    if not suffix_pdf and not mime_pdf:
        return _pdf_result(ok=False, note="不是 PDF 附件（需 .pdf / application/pdf）。")
    try:
        stat = resolved.stat()
    except OSError:
        return _pdf_result(ok=False, note="PDF 文件不存在或不可读。")
    if stat.st_size <= 0:
        return _pdf_result(ok=False, note="PDF 文件为空（0 字节）。")
    try:
        with resolved.open("rb") as stream:
            head = stream.read(5)
    except OSError:
        return _pdf_result(ok=False, note="PDF 文件不存在或不可读。")
    if head != b"%PDF-":
        return _pdf_result(ok=False, note="文件头不是有效的 PDF（缺少 %PDF- 标识）。")

    limit_pages = max(1, int(max_pages or PDF_MAX_PAGES_DEFAULT))
    limit_chars = max(1, int(max_chars or PDF_MAX_CHARS_DEFAULT))
    cache_key = (str(resolved), int(stat.st_size), int(stat.st_mtime_ns),
                 limit_pages, limit_chars)
    cached = _PDF_TEXT_CACHE.get(cache_key)
    if cached is not None:
        _PDF_TEXT_CACHE.move_to_end(cache_key)
        return dict(cached)

    try:
        from pypdf import PdfReader  # 延迟导入：缺依赖时返回可读错误
    except Exception:  # noqa: BLE001
        return _pdf_result(ok=False, note=PDF_MISSING_BACKEND_NOTE)
    try:
        reader = PdfReader(str(resolved))
    except Exception:  # noqa: BLE001
        return _pdf_result(ok=False, note="PDF 解析失败：文件可能损坏或格式不受支持。")
    try:
        if getattr(reader, "is_encrypted", False):
            try:
                decrypted = reader.decrypt("")
            except Exception:  # noqa: BLE001
                decrypted = 0
            if not decrypted:
                try:
                    page_count = len(reader.pages)
                except Exception:  # noqa: BLE001
                    page_count = 0
                return _pdf_result(
                    ok=False, pages=page_count,
                    note="PDF 已加密，无法抽取正文；请解除密码后再上传，或改为上传截图。")
        pages = len(reader.pages)
    except Exception:  # noqa: BLE001
        return _pdf_result(ok=False, note="PDF 解析失败：文件可能损坏或格式不受支持。")

    chunks: list[str] = []
    total = 0
    pages_read = 0
    chars_cut = False
    for index in range(min(pages, limit_pages)):
        try:
            page_text = reader.pages[index].extract_text() or ""
        except Exception:  # noqa: BLE001
            return _pdf_result(
                ok=False, pages=pages, pages_read=pages_read,
                note="PDF 解析失败：读取第 %d 页时出错（文件可能损坏）。" % (index + 1))
        pages_read += 1
        page_text = str(page_text).replace("\r\n", "\n").replace("\r", "\n").strip()
        if not page_text:
            continue
        remaining = limit_chars - total
        if remaining <= 0:
            chars_cut = True
            break
        if len(page_text) > remaining:
            chunks.append(page_text[:remaining])
            total += remaining
            chars_cut = True
            break
        chunks.append(page_text)
        total += len(page_text)

    text = "\n\n".join(chunks).strip()
    if not text:
        result = _pdf_result(ok=True, pages=pages, pages_read=pages_read,
                             chars=0, text="", truncated=False,
                             note=PDF_SCANNED_NOTE)
    else:
        notes: list[str] = []
        if pages_read < pages:
            notes.append("仅读取前 %d/%d 页" % (pages_read, pages))
        if chars_cut:
            notes.append("正文超过 %d 字符已截断" % limit_chars)
        result = _pdf_result(ok=True, pages=pages, pages_read=pages_read,
                             chars=len(text), text=text,
                             truncated=bool(chars_cut or pages_read < pages),
                             note="；".join(notes))
    _PDF_TEXT_CACHE[cache_key] = dict(result)
    while len(_PDF_TEXT_CACHE) > PDF_CACHE_LIMIT:
        _PDF_TEXT_CACHE.popitem(last=False)
    return dict(result)


def _is_pdf_attachment_name(name: Any, mime: Any = "") -> bool:
    clean = str(mime or "").split(";", 1)[0].strip().lower()
    return clean == PDF_MIME or str(name or "").strip().lower().endswith(".pdf")


def pdf_upload_meta(path: str | Path, *, root: str | Path | None = None,
                    mime: str = "") -> dict[str, Any] | None:
    """上传响应附带的轻量 PDF 元信息（绝不含正文）；非 PDF 附件返回 None。

    复用 ``extract_pdf_text`` 的校验与进程内缓存，因此上传后的首轮对话抽取
    会直接命中缓存；响应只保留页数/加密/是否有文本层等轻量字段。
    """
    name = Path(str(path or "")).name
    if not _is_pdf_attachment_name(name, mime):
        return None
    info = extract_pdf_text(path, max_pages=PDF_MAX_PAGES_DEFAULT,
                            max_chars=PDF_MAX_CHARS_DEFAULT,
                            root=root, mime=mime)
    note = str(info.get("note") or "")
    return {
        "ok": bool(info.get("ok")),
        "pages": int(info.get("pages") or 0),
        "encrypted": bool(not info.get("ok") and "加密" in note),
        "has_text_sample": bool(info.get("ok") and info.get("text")),
        "truncated": bool(info.get("truncated")),
        "note": note,
    }


# ------------------------------------------------------------ 邮件钩子 ----
def _as_hook(value: Any, root: str | Path) -> Any:
    if value is None:
        return None
    hook = value
    if isinstance(hook, str):
        spec = hook.strip()
        if not spec:
            return None
        if spec.endswith(".py") and os.path.isfile(spec):
            path = Path(spec).resolve()
            module_name = "folio_assistant_mail_hook_" + str(
                abs(hash(str(path))))[:10]
            module_spec = importlib.util.spec_from_file_location(
                module_name, str(path))
            if module_spec is None or module_spec.loader is None:
                return None
            hook = importlib.util.module_from_spec(module_spec)
            module_spec.loader.exec_module(hook)
        else:
            hook = importlib.import_module(spec)
    getter = getattr(hook, "get_hook", None)
    if callable(getter):
        resolved = getter(str(root))
        if resolved is not None:
            hook = resolved
    if not callable(getattr(hook, "confirm_draft", None)):
        return None
    return hook


def resolve_mail_hook(root: str | Path, explicit: Any = None) -> Any:
    if explicit is not None:
        return _as_hook(explicit, root)
    spec = str(os.environ.get(MAIL_HOOK_ENV) or "").strip()
    if not spec:
        try:
            payload = json.loads(
                (Path(root) / "workspace.json").read_text(
                    encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError):
            payload = {}
        assistant = payload.get("assistant") if isinstance(payload, dict) else {}
        spec = str((assistant or {}).get("mail_hook") or "").strip() \
            if isinstance(assistant, dict) else ""
    if not spec:
        return None
    try:
        return _as_hook(spec, root)
    except Exception:                                   # noqa: BLE001
        return None


def resolve_session_id(payload: Mapping[str, Any] | None = None,
                       query: Mapping[str, Any] | None = None) -> str:
    data = payload if isinstance(payload, Mapping) else {}
    params = query if isinstance(query, Mapping) else {}

    def param(name: str) -> str:
        value = params.get(name)
        if isinstance(value, (list, tuple)):
            value = value[0] if value else ""
        return str(value or "").strip()

    raw = str(data.get("session") or data.get("session_id")
              or param("session") or "").strip()
    if raw and SESSION_RE.match(raw):
        return raw
    client = str(data.get("client_id") or param("client_id") or "").strip()
    if client and SESSION_RE.match(client):
        return "web:" + client
    return "web"


def public_draft(draft: Mapping[str, Any] | None,
                 root: str | Path | None = None) -> dict[str, Any] | None:
    if not isinstance(draft, Mapping):
        return None
    value = dict(draft)
    attachments: list[dict[str, Any]] = []
    for raw in value.get("attachments") or []:
        if isinstance(raw, Mapping):
            entry = dict(raw)
            path = str(entry.get("path") or "").strip()
            ident = str(entry.get("id") or "").strip()
        else:
            path = str(raw or "").strip()
            ident = ""
            entry = {"path": path, "name": os.path.basename(path)}
        if not path and not entry.get("name"):
            continue
        entry["path"] = path
        entry["name"] = str(entry.get("name") or os.path.basename(path)
                            or "attachment")
        if ident:
            entry["id"] = ident
            if root is not None:
                meta = get_attachment(root, ident)
                if meta:
                    entry["preview_url"] = meta["preview_url"]
                    entry["name"] = meta["name"]
        attachments.append(entry)
    value["attachments"] = attachments
    value["attachment_count"] = len(attachments)
    value["attachment_names"] = [item["name"] for item in attachments]
    body = str(value.get("body") or "")
    needs = bool(ATTACHMENT_MENTION_RE.search(body))
    value["needs_attachment"] = needs
    value["warning"] = (WEB_EMPTY_ATTACHMENT_HINT
                        if needs and not attachments else "")
    value["status"] = "pending"
    return value


def _web_draft_message(draft: dict[str, Any]) -> str:
    names = draft.get("attachment_names") or []
    suffix = ("（%s）" % "、".join(names[:6])) if names else ""
    return ("📧 已生成邮件草稿：收件人 %s · 主题 %s · 附件 %d 个%s。"
            "请在卡片中核对，点击「确认发送」或继续对话修改。"
            % (draft.get("to") or "待填写",
               draft.get("subject") or "（未填写主题）",
               len(draft.get("attachments") or []), suffix))


def _hook_error(message: str, code: str = "mail_unavailable") -> dict[str, Any]:
    return {"ok": False, "error": {"code": code, "message": message},
            "message": message, "blocked": False, "sent": False,
            "draft": None, "mail_draft": None}


def get_active_draft(root: str | Path, hook: Any, session_id: str,
                     *, channel: str = "web") -> dict[str, Any] | None:
    if hook is None:
        return None
    getter = getattr(hook, "get_draft", None)
    if not callable(getter):
        return None
    try:
        draft = getter(channel, session_id, workspace_root=str(root))
    except Exception:                                   # noqa: BLE001
        return None
    return public_draft(draft, root)


def create_mail_draft(root: str | Path, hook: Any, *, session_id: str,
                      to: Any = "", subject: Any = "", body: Any = "",
                      attachments: Iterable[Any] | None = None,
                      channel: str = "web") -> dict[str, Any]:
    if hook is None:
        return _hook_error(
            "邮件发信器不可用：请通过私有 Bot 桥接启动工作台网关/网页服务。")
    creator = getattr(hook, "create_draft", None)
    if not callable(creator):
        return _hook_error("邮件桥接未提供 create_draft 接口。")
    draft = creator(channel, session_id, to=str(to or ""),
                    subject=str(subject or ""), body=str(body or ""),
                    attachments=list(attachments or []),
                    workspace_root=str(root))
    public = public_draft(draft, root) or {}
    return {"ok": True, "draft": public, "mail_draft": public,
            "message": _web_draft_message(public),
            "preview": public.get("preview") or _web_draft_message(public)}


def handle_mail_draft(root: str | Path, hook: Any, action: str,
                      payload: Mapping[str, Any] | None = None,
                      *,
                      query: Mapping[str, Any] | None = None,
                      channel: str = "web") -> dict[str, Any]:
    action = str(action or "").strip().lower()
    if action not in ("confirm", "update", "cancel", "get"):
        return _hook_error("不支持的邮件草稿操作：%s" % action,
                           code="bad_action")
    if hook is None:
        return _hook_error(
            "邮件发信器不可用：未加载 MailDraftManager 桥接"
            "（STUDY_WORKBENCH_MAIL_HOOK）。")
    data = dict(payload) if isinstance(payload, Mapping) else {}
    session_id = resolve_session_id(data, query)
    if action == "get":
        draft = get_active_draft(root, hook, session_id, channel=channel)
        return {"ok": True, "mail_draft": draft, "draft": draft,
                "session": session_id}

    if action == "update":
        patch: dict[str, Any] = {}
        for field in ("to", "subject", "body"):
            if field in data and data[field] is not None:
                patch[field] = str(data[field])
        add_ids = data.get("add_attachment_ids")
        if add_ids is None and "attachment_ids" in data:
            add_ids = data.get("attachment_ids")
        adds = resolve_attachment_ids(root, add_ids)
        if adds:
            patch["add_attachments"] = adds
        removals = data.get("remove_attachment_ids")
        if removals is None:
            removals = data.get("remove_attachments")
        if isinstance(removals, (str, int)):
            removals = [removals]
        if isinstance(removals, (list, tuple)) and removals:
            patch["remove_attachments"] = [
                str(item).strip() for item in removals if str(item).strip()]
        updater = getattr(hook, "update_draft", None)
        if not callable(updater):
            return _hook_error("邮件桥接未提供 update_draft 接口。")
        updated = updater(channel, session_id, patch,
                          workspace_root=str(root)) if patch else None
        if not updated:
            return {"ok": False, "session": session_id, "mail_draft": None,
                    "draft": None, "blocked": False, "sent": False,
                    "message": "当前没有待确认的邮件草稿。",
                    "error": {"code": "no_draft",
                              "message": "当前没有待确认的邮件草稿。"}}
        public = public_draft(updated, root) or {}
        return {"ok": True, "session": session_id,
                "mail_draft": public, "draft": public,
                "message": _web_draft_message(public),
                "preview": public.get("preview") or ""}

    if action == "cancel":
        canceler = getattr(hook, "cancel_draft", None)
        if not callable(canceler):
            return _hook_error("邮件桥接未提供 cancel_draft 接口。")
        result = canceler(channel, session_id, workspace_root=str(root))
        result = dict(result) if isinstance(result, Mapping) else {
            "ok": True, "message": "已取消当前邮件草稿。"}
        result.setdefault("session", session_id)
        result["mail_draft"] = None
        result["draft"] = None
        return result

    confirmer = getattr(hook, "confirm_draft", None)
    if not callable(confirmer):
        return _hook_error("邮件桥接未提供 confirm_draft 接口。")
    update_fields = {
        field: str(data[field]) for field in ("to", "subject", "body")
        if field in data and data[field] is not None}
    if update_fields:
        updater = getattr(hook, "update_draft", None)
        if callable(updater):
            try:
                updater(channel, session_id, update_fields,
                        workspace_root=str(root))
            except Exception:                           # noqa: BLE001
                pass
    result = confirmer(channel, session_id, workspace_root=str(root))
    result = dict(result) if isinstance(result, Mapping) else {
        "ok": bool(result), "sent": bool(result),
        "message": "邮件已发送。" if result else "邮件发送失败。"}
    blocked = bool(result.get("blocked"))
    code = str(result.get("code") or "")
    draft = result.get("draft") or result.get("mail_draft")
    public = public_draft(draft, root) if draft else None
    message = str(result.get("message") or result.get("reason") or "")
    if blocked and code == "attachment_required":
        if public:
            public["warning"] = WEB_EMPTY_ATTACHMENT_HINT
            public["needs_attachment"] = True
        message = WEB_EMPTY_ATTACHMENT_HINT
    payload_out = {
        "ok": bool(result.get("ok")),
        "sent": bool(result.get("sent")),
        "blocked": blocked,
        "code": code,
        "session": session_id,
        "message": message,
        "reason": str(result.get("reason") or message),
        "preview": str(result.get("preview") or ""),
        "mail_draft": public if (public and not result.get("sent")) else None,
        "draft": public,
    }
    return payload_out
