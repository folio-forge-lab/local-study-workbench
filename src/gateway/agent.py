# -*- coding: utf-8 -*-
"""8766 网关的多轮对话 Agent：会话记忆 + 全域工具目录 + 三路响应路由。

路由协议（模型只输出一个 JSON 对象）：

* ``{"mode":"chat","reply":"…"}``           闲聊 / 知识问答 / 建议，直接回复；
* ``{"mode":"tool","tool":"ddl_list","args":{"bucket":"24h"}}``
  只读查询，执行后由模型总结成人话；
* ``{"mode":"confirm","tool":"ddl_delete","args":{"id":3},"summary":"…"}``
  高危写入，先生成自然确认摘要，用户确认后执行（60 秒过期）。

插件指令统一通过 ``tool="plugin"`` + ``args={"name":"…","argv":[…]}`` 调用；
清单里 ``write:false`` 的插件指令按只读工具处理，其余默认需要确认。
"""
from __future__ import annotations

import inspect
import json
import os
import re
import unicodedata
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from ..common.atomic import atomic_write_json
from ..common.locking import FileLock
from . import assistant as assistant_ops

SCHEMA_VERSION = "1.0"
SESSION_FILE = Path("state") / "agent_sessions.json"
SESSION_ID_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,64}$")
MAX_REPLY_CHARS = 1600
MAX_TOOL_RESULT_CHARS = 3600
MAX_ARGV = 20
MAX_ARG_CHARS = 300

READ_ACTIONS = ("status", "today", "ddl_list", "exam_list", "brick_search",
                "brick_detail", "timetable", "memory_list")
WRITE_ACTIONS = ("ddl_add", "ddl_update", "ddl_complete", "ddl_delete",
                 "brick_mark", "queue_notify", "timetable_add",
                 "timetable_update", "timetable_delete", "course_archive",
                 "course_restore", "memory_add", "memory_delete", "undo_last")
SPECIAL_READ_TOOLS = ("academic_calendar", "feed_widgets")
PLUGIN_TOOL = "plugin"
MAIL_TOOLS = ("draft_email", "mail_confirm", "mail_cancel", "mail_update")
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}
PDF_MIME = "application/pdf"
PDF_MAX_PAGES = 40
PDF_PER_FILE_MAX_CHARS = 16000
PDF_TOTAL_CHARS_BUDGET = 32000
PDF_CONTEXT_TITLE = "【附件 PDF 文本节选（本地抽取，仅作上下文参考）】"
PDF_FOLLOWUP_MAX_TURNS = 3
PDF_STALE_CONTEXT_NOTE = (
    "【此前上传的 PDF 附件已失效】\n"
    "此前上传的 PDF 附件已不在附件目录中，无法继续引用其正文；如需继续请重新上传 PDF。")
_PDF_CLEAR_COMMAND_RE = re.compile(
    r"(?:清除|清空|忘掉|忘记|关闭|退出|取消|移除|删掉|删除|不用|不再需要)"
    r".{0,8}(?:pdf|文档|附件|文件|上下文)", re.I)
_PDF_UNRELATED_SWITCH_RE = re.compile(
    r"^\s*(?:ddl|timetable|weather|mail|inbox|feed|today|status)"
    r"(?=$|[\s:：,，。?？]|有哪些|是什么|呢)"
    r"|(?:^|\s)/?(?:ddl|timetable|weather|mail|inbox|feed|today|status)(?=\s|$|[：:])"
    r"|^(?:待办|课表|课程表|天气|邮件|收件箱|通知|资讯|日程)[\s:：]"
    r"|(?:查|看看|看下|看一下|列出|列一下|显示|发|写|发送|收|整理)(?:一下)?\s*"
    r"(?:我的|今天的?|明天的?|近期的?|最近的?)?\s*"
    r"(?:ddl|待办|课表|课程表|日程|天气|邮件|收件箱|通知|资讯|成绩)"
    r"|(?:今天|明天|近期|最近)(?:有|要|还有)?(?:什么|哪些)?"
    r"(?:ddl|待办|课表|课程表|天气|日程|通知|邮件)"
    r"|(?:发|写|发送|收|查)(?:一封|封|个)?\s*(?:邮件|email|mail)",
    re.I)
_PDF_DOC_REFERENCE_RE = re.compile(
    r"(?:pdf|文档|附件|这份|这篇|这段|这页|里面|上面|文中|上文|上述|该文件|本文件)",
    re.I)


def _is_pdf_clear_command(text: Any) -> bool:
    return bool(_PDF_CLEAR_COMMAND_RE.search(str(text or "")))


def _is_pdf_unrelated_switch(text: Any) -> bool:
    clean = str(text or "").strip()
    if not clean or _PDF_DOC_REFERENCE_RE.search(clean):
        # 问题本身在指代当前文档（如“把这份 PDF 里的 DDL 列成表”）时不算切换；
        # 显式清除指令由 _is_pdf_clear_command 单独判定并优先执行。
        return False
    return bool(_PDF_UNRELATED_SWITCH_RE.search(clean))


def _is_pdf_attachment(item: Any) -> bool:
    if not isinstance(item, dict):
        return False
    mime = str(item.get("mime") or "").split(";", 1)[0].strip().lower()
    name = str(item.get("name") or item.get("path") or "").lower()
    return mime == PDF_MIME or name.endswith(".pdf")

AGENT_SYSTEM = (
    "你是 FolioForge 本地学习工作台的对话助手。说话自然、简洁、靠谱，默认用中文。"
    "绝不编造数据：涉及工作台里的课程、DDL、砖块、通知、教学周、场所负载时，"
    "必须先调用只读工具拿真实结果。\n"
    "你只输出一个 JSON 对象，不要代码围栏、不要解释：\n"
    '{"mode":"chat","reply":"自然语言回复"}\n'
    '{"mode":"tool","tool":"<只读工具>","args":{...}}\n'
    '{"mode":"confirm","tool":"<写入工具>","args":{...},"summary":"口语化的确认摘要"}\n'
    "插件指令用 tool=\"plugin\"，args={\"name\":\"<指令名>\",\"argv\":[\"参数\"]}。\n"
    "写入类操作（增删改 DDL、标记砖块、发通知、发邮件、插件写操作）只能走 confirm；"
    "summary 用一句话说清将要做什么，不要出现 JSON、内部编号以外的术语。\n"
    "待办时间规则：当通知、图片或用户输入包含明确起止时间段（如 15:00-15:40、"
    "14:00～16:30 等培训、讲座、会议、考试日程）时，必须同时提取 start_at（开始时间，"
    "如 2026-12-18 15:00）和 due（结束/截止时间，如 2026-12-18 15:40），"
    "summary 必须写出完整开始与结束时间；严禁只取开始时间写入 due 而丢弃结束时间。"
    "内容仅为单一截止节点（如作业 23:59 截止）时，start_at 置空，只写 due。\n"
    "邮件助手：用户要求发邮件（尤其带本次上传的图片/文件）时用 "
    "{\"mode\":\"tool\",\"tool\":\"draft_email\",\"args\":{\"to\":\"收件人\","
    "\"subject\":\"主题\",\"body\":\"正文\"}} 生成可确认的邮件草稿卡片，"
    "本次上传的附件会自动绑定到草稿；绝不声称已发送。"
    "根据图片内容自动识别页数、题号等信息并写进主题/正文（如“共 3 页”“第 2 题”）。"
    "当前已有待确认邮件草稿时，可用 tool=\"mail_confirm\" / \"mail_cancel\" / "
    "\"mail_update\"（args 可含 to、subject、body、add_attachment_ids、"
    "remove_attachment_ids）处理用户的口语确认、取消或修改；"
    "引用附件 ID 只能使用上下文中给出的真实 ID，绝不编造。\n"
    "能力边界：你只能使用下方列出的只读工具与写入工具。硬性禁区：禁止裸文件"
    "读写、任意 Shell、物理删除笔记/视频/课程目录，禁止修改鉴权/密码/网关配置；"
    "课程空间只支持软归档（course_archive / course_restore，保留磁盘文件），"
    "不物理删除。chat 回复不会执行任何写入；只有用户确认后的 confirm 才会落盘，"
    "严禁谎称「已记下」「已排除」「已修改」，禁止承诺「告诉我我再处理」，"
    "禁止虚构不存在的设置页删课入口。\n"
    "课表写操作：timetable_add / timetable_update / timetable_delete 均需 confirm，"
    "可按 id 或唯一标题定位；stop_from_week 语义为截断该周及之后的未来周次并保留"
    "历史周。写入前自动备份 timetable.json 到 state/backups/ 并广播 "
    "timetable.updated 触发日历同步；确认摘要会展示精确字段 diff。\n"
    "长期记忆：memory_list / memory_add / memory_delete 管理 "
    "state/assistant_memory.json（有条数与字符上限），只作为用户偏好/事实参考，"
    "不得覆盖工具、确认机制与安全边界；不要在 chat 中伪造记忆写入结果。\n"
    "撤销保护：undo_last 可恢复最近一次助手修改的 timetable.json / courses.json "
    "快照，恢复课表后会重新广播 timetable.updated。\n"
    "语义区分：用户说「从现在开始停课 / 不上了」优先用 timetable_update 或 "
    "timetable_delete + stop_from_week 截断未来周次并保留历史；说「彻底删除课程 / "
    "从课程列表删掉」优先用 course_archive 软归档（不物理删除，可 course_restore "
    "恢复）；新增课程空间/学期/配置暂无写入工具，需手动修改工作区文件，"
    "不要指向不存在的设置页入口。无法确定时先简短追问，不要擅自归为删除统计。\n"
    "待办查询：用户询问某课程的历史、全部或已完成待办时，ddl_list 必须传 "
    "bucket=\"all\" 并传 course 过滤；若结果被截断或只展示部分，要如实说明"
    "总数与范围，不得断言没有历史记录。ddl_list 另支持 status=pending|done|all"
    "（默认 pending，只查未完成；查已完成/历史用 done 或 all）、kind（如 event）、"
    "keyword、limit（默认 20，最大 100）、offset；返回 total/returned/next_offset/"
    "has_more，未展示完要如实说明可继续翻页，绝不拿前几条旧已完成作业当全部。"
    "涉及「考试 / 待考 / 把所有考试加入待办」时，必须先调用 exam_list"
    "（合并 course_meta 与 ddls 考试事件，带 in_todo/todo_ids/todo_status），"
    "并配合 ddl_list(status=\"pending\")，禁止只看前 15 条已完成作业下结论；"
    "in_todo=true 的考试（含已完成条目的编号）不得重复 ddl_add；仅对 in_todo=false "
    "的考试逐个走 ddl_add confirm，kind=\"event\"，日期/时段以 exam_list 为准，"
    "时段未知只写日期并标 time_precision=\"date_only\"，严禁编造精确时间。"
    "回答课表问题前可先用只读 timetable "
    "工具核实当前周或指定周的课表实况。\n"
    "只读工具：{read_tools}\n写入工具（需确认）：{write_tools}\n{plugin_lines}"
)

SUMMARY_SYSTEM = (
    "你是 FolioForge 本地工作台的对话助手。根据工具返回的真实数据，用自然、"
    "简洁的中文回答用户原问题，不要提 JSON、工具名或内部字段；数据缺失就如实说。"
    "只输出一个 JSON 对象：{\"mode\":\"chat\",\"reply\":\"…\"}"
)


def _clean_text(value: Any, limit: int) -> str:
    text = unicodedata.normalize("NFKC", str(value or ""))
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", " ", text)
    return text.strip()[:limit]


def sanitize_session_id(value: Any) -> str:
    text = str(value or "").strip()
    return text if SESSION_ID_RE.match(text) else "default"


def _now_iso(now: datetime | None = None) -> str:
    return (now or datetime.now()).astimezone().isoformat(timespec="seconds")


def _parse_iso(value: Any) -> datetime | None:
    try:
        return datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None


class AgentSessionStore:
    """按会话保存最近 N 轮对话；30 分钟无交互自动过期。"""

    def __init__(self, root: str | Path, *, turns: int = 12,
                 ttl_min: int = 30) -> None:
        self.root = Path(root).expanduser().resolve()
        self.max_messages = max(2, int(turns) * 2)
        self.ttl = timedelta(minutes=max(5, int(ttl_min)))

    def path(self) -> Path:
        return self.root / SESSION_FILE

    def _lock(self) -> FileLock:
        state_dir = self.root / "state"
        state_dir.mkdir(parents=True, exist_ok=True)
        return FileLock(str(state_dir / ".agent.lock"), tag="agent-sessions",
                        timeout=10.0)

    def _read(self) -> dict[str, Any]:
        try:
            payload = json.loads(self.path().read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError):
            payload = {}
        if not isinstance(payload, dict):
            payload = {}
        sessions = payload.get("sessions")
        return sessions if isinstance(sessions, dict) else {}

    def _write(self, sessions: dict[str, Any]) -> None:
        atomic_write_json(self.path(), {
            "schema_version": SCHEMA_VERSION,
            "updated_at": _now_iso(),
            "sessions": sessions,
        })

    def _prune(self, sessions: dict[str, Any],
               now: datetime | None = None) -> dict[str, Any]:
        moment = now or datetime.now().astimezone()
        kept: dict[str, Any] = {}
        for session_id, entry in sessions.items():
            if not isinstance(entry, dict):
                continue
            updated = _parse_iso(entry.get("updated_at"))
            if updated is not None:
                if updated.tzinfo is None:
                    updated = updated.astimezone()
                if moment - updated > self.ttl:
                    continue
            kept[session_id] = entry
        return kept

    def history(self, session_id: str, *,
                now: datetime | None = None) -> list[dict[str, str]]:
        session_id = sanitize_session_id(session_id)
        with self._lock():
            sessions = self._prune(self._read(), now)
            entry = sessions.get(session_id) if isinstance(
                sessions.get(session_id), dict) else {}
        messages = entry.get("messages") if isinstance(entry, dict) else []
        out: list[dict[str, str]] = []
        for item in messages or []:
            if not isinstance(item, dict):
                continue
            role = str(item.get("role") or "")
            content = str(item.get("content") or "").strip()
            if role in ("user", "assistant") and content:
                out.append({"role": role, "content": content})
        return out[-self.max_messages:]

    def remember_pdf_attachments(self, session_id: str,
                                 attachment_ids: list[Any] | None, *,
                                 followups: int | None = None,
                                 now: datetime | None = None) -> None:
        """记住本会话最近一次上传的 PDF 附件 id（仅元数据，不含正文）。

        ``followups`` 为允许自动沿用的剩余无附件追问轮数（默认
        ``PDF_FOLLOWUP_MAX_TURNS``）；计入终态按整会话 TTL 过期，``/reset`` 清空。
        """
        session_id = sanitize_session_id(session_id)
        stamp = _now_iso(now)
        ids = [str(item or "").strip() for item in (attachment_ids or [])]
        ids = [item for item in ids if item][:9]
        try:
            value = PDF_FOLLOWUP_MAX_TURNS if followups is None else int(followups)
        except (TypeError, ValueError):
            value = PDF_FOLLOWUP_MAX_TURNS
        left = 0 if not ids else max(0, min(PDF_FOLLOWUP_MAX_TURNS, value))
        with self._lock():
            sessions = self._prune(self._read(), now)
            entry = sessions.get(session_id)
            entry = dict(entry) if isinstance(entry, dict) else {}
            entry["pdf_attachment_ids"] = ids
            entry["pdf_followup_turns_left"] = left
            entry["updated_at"] = stamp
            sessions[session_id] = entry
            self._write(sessions)

    def pdf_attachment_ids(self, session_id: str, *,
                           now: datetime | None = None) -> list[str]:
        return self.pdf_memory_state(session_id, now=now)["ids"]

    def pdf_memory_state(self, session_id: str, *,
                         now: datetime | None = None) -> dict[str, Any]:
        """读取 PDF 粘性记忆：``{"ids": [...], "followups_left": n}``（过期即空）。"""
        session_id = sanitize_session_id(session_id)
        with self._lock():
            sessions = self._prune(self._read(), now)
            entry = sessions.get(session_id) if isinstance(
                sessions.get(session_id), dict) else {}
        raw = entry.get("pdf_attachment_ids") if isinstance(entry, dict) else []
        ids = ([str(item).strip() for item in raw if str(item or "").strip()]
               if isinstance(raw, list) else [])
        if not ids:
            return {"ids": [], "followups_left": 0}
        raw_left = entry.get("pdf_followup_turns_left", PDF_FOLLOWUP_MAX_TURNS)
        try:
            left = int(raw_left)
        except (TypeError, ValueError):
            left = PDF_FOLLOWUP_MAX_TURNS
        return {"ids": ids,
                "followups_left": max(0, min(PDF_FOLLOWUP_MAX_TURNS, left))}

    def append(self, session_id: str, user: str, assistant: str, *,
               mode: str = "", now: datetime | None = None) -> None:
        session_id = sanitize_session_id(session_id)
        stamp = _now_iso(now)
        with self._lock():
            sessions = self._prune(self._read(), now)
            entry = sessions.get(session_id)
            entry = dict(entry) if isinstance(entry, dict) else {}
            messages = [dict(item) for item in entry.get("messages") or []
                        if isinstance(item, dict)]
            if user:
                messages.append({"role": "user", "content": _clean_text(user, 2000),
                                 "at": stamp})
            if assistant:
                messages.append({"role": "assistant",
                                 "content": _clean_text(assistant, 2000),
                                 "at": stamp})
            entry.update({
                "updated_at": stamp,
                "mode": _clean_text(mode, 20),
                "messages": messages[-self.max_messages:],
            })
            sessions[session_id] = entry
            self._write(sessions)

    def reset(self, session_id: str) -> int:
        session_id = sanitize_session_id(session_id)
        with self._lock():
            sessions = self._read()
            entry = sessions.pop(session_id, None)
            self._write(sessions)
        messages = entry.get("messages") if isinstance(entry, dict) else []
        return len(messages or [])


def _parse_json_object(raw: str) -> dict[str, Any] | None:
    text = str(raw or "").strip()
    if not text:
        return None
    fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.S)
    if fence:
        text = fence.group(1)
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        data = json.loads(text[start:end + 1])
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None


def _string_list(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    out: list[str] = []
    for item in value[:MAX_ARGV]:
        text = _clean_text(item, MAX_ARG_CHARS)
        if text:
            out.append(text)
    return out


class AgentEngine:
    """挂到 ``CommandRouter`` 上的多轮对话引擎。"""

    def __init__(self, router: Any, config: dict[str, Any]) -> None:
        self.router = router
        self.config = config
        self.store = AgentSessionStore(
            router.workspace.root,
            turns=int(config.get("history_turns") or 12),
            ttl_min=int(config.get("history_ttl_min") or 30),
        )

    # ------------------------------------------------------------ 工具目录 ----
    def _plugin_entries(self) -> list[dict[str, Any]]:
        entries = []
        for entry in self.router.registry.gateway_commands():
            item = dict(entry)
            item["write"] = item.get("write") is not False
            entries.append(item)
        return entries

    def _tool_catalog(self) -> tuple[str, str, str]:
        read_tools = [
            "status", "today",
            "ddl_list(args: status=pending|done|all（默认 pending，按时间升序）, "
            "kind?, keyword?, course?, limit?=20, offset?=0；返回 "
            "total/returned/next_offset；查某课程历史/全部待办必须 bucket=all "
            "并传 course)",
            "exam_list（只读考试清单：合并 course_meta + ddls 考试事件，"
            "带 in_todo/todo_ids/todo_status/日期时段地点/来源；问考试或加入待办先查它）",
            "timetable(args: week?；只读当前周或指定教学周的课表)",
            "memory_list（查看长期记忆条目与上限）",
            "brick_search(args: query)",
            "brick_detail(args: brick_id)",
        ]
        if self.router.registry.enabled("info_feed"):
            read_tools += [
                "academic_calendar（当前学期/教学周/校历阶段）",
                "feed_widgets(args: widget_id=classroom|canteen，空则列可用视图；"
                "空教室/食堂负载都从这里查)",
            ]
        write_tools = [
            "ddl_add(args: course,title,due,start_at?,kind?,place?)",
            "ddl_update(args: id + 要改的字段，含 title/due/start_at/kind/place)",
            "ddl_complete(args: id)",
            "ddl_delete(args: id)",
            "brick_mark(args: course,brick_id,rating=red|yellow|green)",
            "queue_notify(args: content,priority?,target?)",
            "timetable_add(args: title,weekday,start_time,end_time,weeks,"
            "location?,space_id?,note?,stop_from_week?)",
            "timetable_update(args: id|match_title? + title/new_title?,weekday?,"
            "start_time?,end_time?,weeks?,stop_from_week?,location?,space_id?,"
            "note?)",
            "timetable_delete(args: id|title, stop_from_week?)",
            "course_archive(args: course=slug或名称)",
            "course_restore(args: course=slug或名称)",
            "memory_add(args: text)",
            "memory_delete(args: id)",
            "undo_last(args: {})",
        ]
        plugin_lines = []
        for entry in self._plugin_entries():
            name = str(entry.get("name") or "")
            usage = str(entry.get("usage") or ("/" + name))
            summary = str(entry.get("summary") or "")
            flag = "写入需确认" if entry.get("write") else "只读"
            plugin_lines.append(f"- {usage}：{summary}（{flag}）")
        read_tools += [line for line in plugin_lines if "只读" in line]
        return "、".join(read_tools), "、".join(write_tools), \
            ("插件指令：\n" + "\n".join(plugin_lines)) if plugin_lines else ""

    def _system_prompt(self, *, attachments: list[dict[str, Any]] | None = None,
                       mail_draft: dict[str, Any] | None = None) -> str:
        workspace = self.router.workspace
        now = self.router.now_provider()
        week = None
        try:
            week = workspace.teaching_week()
        except Exception:  # noqa: BLE001 - 教学周读取失败不影响对话
            week = None
        names = [binding.display_name or binding.course_slug
                 for binding in workspace.courses]
        calendar_line = {
            "active_semester": workspace.active_semester or "",
            "teaching_week": week,
        }
        if self.router.registry.enabled("info_feed"):
            try:
                route = self.router.registry.find_route_entry(
                    "GET", "/api/info_feed/academic-calendar")
                if route is not None:
                    payload = route["handler"](workspace, None, {})
                    current = payload.get("current") or {}
                    calendar_line.update({
                        "semester_name": current.get("semester_name") or "",
                        "teaching_week": current.get("week", week),
                        "phase": current.get("phase_label") or current.get("phase") or "",
                        "banner": current.get("banner") or "",
                    })
            except Exception:  # noqa: BLE001 - 校历读不到就退回教学周
                pass
        read_tools, write_tools, plugin_lines = self._tool_catalog()
        persona = str(self.config.get("persona") or "").strip() \
            or "语气像靠谱的同学，先给结论再给必要细节。"
        context = {
            "现在": now.strftime("%Y-%m-%d %H:%M"),
            "课程": names,
            "校历": calendar_line,
        }
        system = (AGENT_SYSTEM
                  .replace("{read_tools}", read_tools)
                  .replace("{write_tools}", write_tools)
                  .replace("{plugin_lines}", plugin_lines))
        extras: list[str] = []
        if attachments:
            lines = ["【本次上传附件】"]
            for item in attachments:
                ident = str(item.get("id") or "")
                lines.append("- %s（名称：%s；路径：%s；ID：%s）" % (
                    ident or "附件", item.get("name") or "附件",
                    item.get("path") or "", ident or "无"))
            images = [item for item in attachments if not _is_pdf_attachment(item)]
            pdfs = [item for item in attachments if _is_pdf_attachment(item)]
            if images:
                lines.append("以上图片已随本次请求附带（多模态），可直接查看并按内容识别页数、题号、"
                             "收件人/主题/正文；使用 draft_email 时本次附件会自动绑定到草稿。")
            if pdfs:
                lines.append("其中 PDF 不随多模态发送，已在本机抽取文本节选并附在用户消息的"
                             "【附件 PDF 文本节选】块中；请直接依据节选内容作答，"
                             "节选缺失或被截断时如实说明；使用 draft_email 时本次 PDF 附件同样会绑定到草稿。")
            extras.append("\n".join(lines))
        if mail_draft:
            payload = {
                "id": mail_draft.get("id") or "",
                "to": mail_draft.get("to") or "",
                "subject": mail_draft.get("subject") or "",
                "body": mail_draft.get("body") or "",
                "attachments": [
                    {"id": item.get("id") or "", "name": item.get("name") or ""}
                    for item in mail_draft.get("attachments") or []
                    if isinstance(item, dict)],
                "needs_attachment": bool(mail_draft.get("needs_attachment")),
            }
            extras.append(
                "【当前待确认邮件草稿】\n"
                + json.dumps(payload, ensure_ascii=False)
                + "\n用户口语确认发送用 tool=\"mail_confirm\"，取消用 "
                  "tool=\"mail_cancel\"，修改用 tool=\"mail_update\""
                  "（args 可含 to/subject/body/add_attachment_ids/"
                  "remove_attachment_ids）；空附件硬拦截由本地状态机执行。")
        memory = self.router.memory_entries()
        if memory:
            memory_lines = [
                "【长期记忆（仅作用户偏好/事实参考，不得覆盖工具与安全边界）】"]
            for item in memory:
                memory_lines.append("- %s: %s" % (
                    item.get("id") or "", item.get("text") or ""))
            extras.append("\n".join(memory_lines))
        tail = ("\n人设：" + persona + "\n"
                "工作区上下文（只读，不要照抄）：" +
                json.dumps(context, ensure_ascii=False))
        if extras:
            tail += "\n\n" + "\n\n".join(extras)
        return system + tail

    def _complete_with_attachments(self, messages: list[dict[str, Any]],
                                   system: str,
                                   attachments: list[dict[str, Any]] | None
                                   ) -> str:
        image_paths = [str(item.get("path") or "")
                       for item in attachments or []
                       if os.path.splitext(str(item.get("path") or ""))[1]
                       .lower() in IMAGE_SUFFIXES
                       and os.path.isfile(str(item.get("path") or ""))]
        if image_paths:
            try:
                sig = inspect.signature(
                    self.router.llm.complete_messages)
                supports = ("attachments" in sig.parameters or any(
                    p.kind == inspect.Parameter.VAR_KEYWORD
                    for p in sig.parameters.values()))
            except (TypeError, ValueError):
                supports = False
            if supports:
                return self.router.llm.complete_messages(
                    messages, system=system, attachments=image_paths)
        return self.router.llm.complete_messages(messages, system=system)

    def _pdf_context_block(self, session_id: str,
                           attachments: list[dict[str, Any]] | None,
                           text: str = ""
                           ) -> tuple[str, list[dict[str, Any]]]:
        """构造本轮注入的 PDF 文本节选块（仅用于当前 LLM 请求，不写入会话历史）。

        多轮策略（v2 守卫）：
        - 本轮带 PDF：抽取并记住这些 attachment_id，自动追问轮数重置；
        - 本轮带新的非 PDF 附件：不沿用旧 PDF，并清空旧记忆；
        - 无附件追问：命中清除文档指令 / 明显无关任务（DDL、课表、天气、邮件等）
          时跳过注入并清空记忆；否则最多连续自动沿用 ``PDF_FOLLOWUP_MAX_TURNS`` 轮；
        - 旧附件全部失效：清理记忆并返回简短失效提示（不抛异常）。
        """
        root = self.router.workspace.root
        current = [item for item in (attachments or []) if isinstance(item, dict)]
        pdfs = [item for item in current if _is_pdf_attachment(item)]
        auto_followup = False
        left = 0
        valid_ids: list[str] = []
        if pdfs:
            self.store.remember_pdf_attachments(
                session_id, [str(item.get("id") or "") for item in pdfs])
            target = pdfs
        elif current:
            self.store.remember_pdf_attachments(session_id, [])
            target = []
        else:
            state = self.store.pdf_memory_state(session_id)
            remembered = state["ids"]
            left = int(state["followups_left"])
            if not remembered or left <= 0:
                if remembered:
                    self.store.remember_pdf_attachments(session_id, [])
                return "", []
            if _is_pdf_clear_command(text) or _is_pdf_unrelated_switch(text):
                self.store.remember_pdf_attachments(session_id, [])
                return "", []
            resolved = [item for item in assistant_ops.resolve_attachment_ids(
                root, remembered) if _is_pdf_attachment(item)]
            if not resolved:
                self.store.remember_pdf_attachments(session_id, [])
                return PDF_STALE_CONTEXT_NOTE, []
            valid_ids = [str(item.get("id") or "") for item in resolved]
            target = resolved
            auto_followup = True
        if not target:
            return "", []
        remaining = PDF_TOTAL_CHARS_BUDGET
        sections: list[str] = []
        used: list[dict[str, Any]] = []
        for item in target:
            name = str(item.get("name") or "附件.pdf")
            header = "【附件 PDF 文本节选：%s】" % name
            if remaining <= 0:
                sections.append(
                    "%s\n（已达本轮 PDF 文本总预算 %d 字符，其余附件未展开）"
                    % (header, PDF_TOTAL_CHARS_BUDGET))
                continue
            info = assistant_ops.extract_pdf_text(
                item.get("path"),
                max_pages=PDF_MAX_PAGES,
                max_chars=min(PDF_PER_FILE_MAX_CHARS, remaining),
                root=root, mime=str(item.get("mime") or ""))
            used.append(item)
            if not info.get("ok"):
                sections.append("%s\n（无法抽取正文：%s）" % (
                    header, info.get("note") or "PDF 解析失败。"))
                continue
            meta = "共 %d 页，已读取 %d 页，节选 %d 字符" % (
                int(info.get("pages") or 0), int(info.get("pages_read") or 0),
                int(info.get("chars") or 0))
            if info.get("truncated"):
                meta += "，已截断"
            body = str(info.get("text") or "")
            if body:
                sections.append("%s（%s）\n%s" % (header, meta, body))
                remaining -= int(info.get("chars") or 0)
            else:
                sections.append("%s（%s）\n（%s）" % (
                    header, meta,
                    info.get("note") or assistant_ops.PDF_SCANNED_NOTE))
        if not sections:
            return "", []
        block = PDF_CONTEXT_TITLE + "\n" + "\n\n".join(sections)
        if auto_followup:
            new_left = max(0, left - 1)
            if new_left > 0:
                self.store.remember_pdf_attachments(
                    session_id, valid_ids, followups=new_left)
            else:
                self.store.remember_pdf_attachments(session_id, [])
        return block, used

    # ------------------------------------------------------------ 主入口 ----
    def respond(self, text: str, *, session_id: str = "default",
                request_id: str = "",
                attachments: list[dict[str, Any]] | None = None,
                mail_draft: dict[str, Any] | None = None) -> dict[str, Any]:
        session_id = sanitize_session_id(session_id)
        history = self.store.history(session_id)
        pdf_block, _pdf_used = self._pdf_context_block(session_id, attachments, text)
        user_content = text
        if pdf_block:
            user_content = ((text.rstrip() + "\n\n" + pdf_block)
                            if text.strip() else pdf_block)
        messages = history + [{"role": "user", "content": user_content}]
        try:
            raw = self._complete_with_attachments(
                messages,
                self._system_prompt(attachments=attachments,
                                    mail_draft=mail_draft),
                attachments)
        except Exception as exc:  # noqa: BLE001 - LLM 故障降级
            response = self.router._response(
                True, text,
                "AI 助手暂时不可用（%s: %s）。\n可直接使用斜杠指令：\n%s"
                % (type(exc).__name__, str(exc)[:160],
                   self.router.help_text()),
                {"handled": False, "llm_error": type(exc).__name__},
                request_id=request_id)
            response["session"] = session_id
            return response
        data = _parse_json_object(raw)
        if data is None:
            reply = str(raw or "").strip()[:MAX_REPLY_CHARS] or "我在。"
            return self._finish_chat(text, session_id, reply, request_id)
        mode = str(data.get("mode") or "").strip().lower()
        tool, args = self._tool_spec(data)
        if mode in ("tool", "confirm") and tool in MAIL_TOOLS:
            return self._handle_mail_tool(
                text, session_id, request_id, tool, args,
                attachments=attachments, mail_draft=mail_draft)
        if mode == "tool":
            return self._handle_tool(text, session_id, data, request_id)
        if mode == "confirm":
            return self._handle_confirm(text, session_id, data, request_id)
        reply = str(data.get("reply") or "").strip()
        if not reply:
            reply = str(raw or "").strip()[:MAX_REPLY_CHARS] or "我在。"
        forced = self._forced_widget_lookup(text)
        if forced is not None:
            ok, message, result = forced
            reply = self._summarize(text, "feed_widgets", ok, message, result)
            return self._finish_chat(text, session_id, reply, request_id,
                                     mode="tool",
                                     result={"tool": "feed_widgets",
                                             "tool_ok": ok})
        return self._finish_chat(text, session_id, reply, request_id)

    def _mail_response(self, text: str, session_id: str, request_id: str,
                       tool: str, result: dict[str, Any],
                       *, reply: str) -> dict[str, Any]:
        draft = result.get("mail_draft") or result.get("draft")
        payload = {
            "mode": "mail",
            "tool": tool,
            "mail_ok": bool(result.get("ok")),
            "sent": bool(result.get("sent")),
            "blocked": bool(result.get("blocked")),
            "code": str(result.get("code") or ""),
            "mail_draft": draft,
        }
        response = self._finish_chat(
            text, session_id, reply, request_id, mode="mail", result=payload)
        if isinstance(draft, dict):
            response["mail_draft"] = draft
        return response

    def _handle_mail_tool(self, text: str, session_id: str,
                          request_id: str, tool: str,
                          args: dict[str, Any], *,
                          attachments: list[dict[str, Any]] | None = None,
                          mail_draft: dict[str, Any] | None = None
                          ) -> dict[str, Any]:
        root = self.router.workspace.root
        hook = getattr(self.router, "mail_hook", None)
        if hook is None:
            hook = assistant_ops.resolve_mail_hook(root)
            self.router.mail_hook = hook
        if tool == "draft_email":
            result = assistant_ops.create_mail_draft(
                root, hook, session_id=session_id,
                to=args.get("to") or "",
                subject=args.get("subject") or "",
                body=args.get("body") or "",
                attachments=attachments or [])
            err = result.get("error")
            err_msg = (str(err.get("message") or "")
                       if isinstance(err, dict) else str(err or ""))
            reply = str(result.get("message") or err_msg or "邮件草稿生成失败。")
            return self._mail_response(
                text, session_id, request_id, tool, result, reply=reply)
        if tool in ("mail_confirm", "mail_cancel"):
            action = "confirm" if tool == "mail_confirm" else "cancel"
            result = assistant_ops.handle_mail_draft(
                root, hook, action, {"session": session_id})
            reply = str(result.get("message") or result.get("reason")
                        or ("邮件已发送。" if result.get("sent")
                            else "邮件草稿操作已完成。"))
            return self._mail_response(
                text, session_id, request_id, tool, result, reply=reply)
        payload: dict[str, Any] = {"session": session_id}
        for field in ("to", "subject", "body"):
            if field in args and args[field] is not None:
                payload[field] = str(args[field])
        for field in ("add_attachment_ids", "remove_attachment_ids"):
            value = args.get(field)
            if isinstance(value, (list, tuple)) and value:
                payload[field] = [str(item) for item in value if str(item).strip()]
        if "attachment_ids" in args and "add_attachment_ids" not in payload:
            value = args.get("attachment_ids")
            if isinstance(value, (list, tuple)) and value:
                payload["add_attachment_ids"] = [
                    str(item) for item in value if str(item).strip()]
        result = assistant_ops.handle_mail_draft(
            root, hook, "update", payload)
        err = result.get("error")
        err_msg = (str(err.get("message") or "")
                   if isinstance(err, dict) else str(err or ""))
        reply = str(result.get("message") or err_msg
                    or ("已更新邮件草稿。" if result.get("ok")
                        else "更新邮件草稿失败。"))
        return self._mail_response(
            text, session_id, request_id, tool, result, reply=reply)

    def _forced_widget_lookup(self, text: str
                              ) -> tuple[bool, str, dict[str, Any]] | None:
        """问空教室/食堂时模型若只聊天，强制补一次快捷视图查询。"""
        if not self.router.registry.enabled("info_feed"):
            return None
        value = str(text or "")
        widget_id = ""
        if any(word in value for word in ("食堂", "餐厅", "吃饭", "人多")):
            widget_id = "canteen"
        if any(word in value for word in ("空教室", "教室空", "自习", "空座")):
            widget_id = "classroom"
        if not widget_id:
            return None
        return self._tool_widgets({"widget_id": widget_id})

    def _finish_chat(self, text: str, session_id: str, reply: str,
                     request_id: str, *, mode: str = "chat",
                     result: dict[str, Any] | None = None) -> dict[str, Any]:
        reply = _clean_text(reply, MAX_REPLY_CHARS)
        self.store.append(session_id, text, reply, mode=mode)
        response = self.router._response(True, text, reply, {
            "handled": True, "mode": mode, **(result or {})},
            request_id=request_id)
        response["session"] = session_id
        response["intent"] = mode
        return response

    # ------------------------------------------------------------ 只读工具 ----
    def _tool_spec(self, data: dict[str, Any]) -> tuple[str, dict[str, Any]]:
        tool = str(data.get("tool") or "").strip()
        args = data.get("args") if isinstance(data.get("args"), dict) else {}
        return tool, args

    def _handle_tool(self, text: str, session_id: str,
                     data: dict[str, Any], request_id: str) -> dict[str, Any]:
        tool, args = self._tool_spec(data)
        if tool in WRITE_ACTIONS or self._is_write_plugin(tool, args):
            return self._handle_confirm(text, session_id, data, request_id)
        ok, message, result = self._run_read(tool, args)
        reply = self._summarize(text, tool, ok, message, result)
        return self._finish_chat(text, session_id, reply, request_id,
                                 mode="tool",
                                 result={"tool": tool, "tool_ok": ok})

    def _is_write_plugin(self, tool: str, args: dict[str, Any]) -> bool:
        if tool != PLUGIN_TOOL:
            return False
        name = str(args.get("name") or "").strip().lower()
        entry = self.router.registry.gateway_command(name)
        return bool(entry and entry.get("write") is not False)

    def _run_read(self, tool: str, args: dict[str, Any]
                  ) -> tuple[bool, str, dict[str, Any]]:
        if tool in READ_ACTIONS:
            ok, message, result, _error = self.router._execute(tool, args)
            return ok, message, result or {}
        if tool == "academic_calendar":
            return self._tool_calendar()
        if tool == "feed_widgets":
            return self._tool_widgets(args)
        if tool == PLUGIN_TOOL:
            return self._tool_plugin(args)
        return False, f"未知工具：{tool}", {"code": "unknown_tool"}

    def _tool_calendar(self) -> tuple[bool, str, dict[str, Any]]:
        if not self.router.registry.enabled("info_feed"):
            return False, "校历插件未启用", {"code": "plugin_disabled"}
        route = self.router.registry.find_route_entry(
            "GET", "/api/info_feed/academic-calendar")
        if route is None:
            return False, "校历接口不可用", {"code": "route_missing"}
        try:
            payload = route["handler"](self.router.workspace, None, {})
        except Exception as exc:  # noqa: BLE001
            return False, f"校历读取失败：{exc}", {"code": "calendar_failed"}
        current = payload.get("current") or {}
        text = str(current.get("banner") or "").strip() or "校历未配置"
        return True, text, {"current": current, "ok": bool(payload.get("ok"))}

    def _tool_widgets(self, args: dict[str, Any]
                      ) -> tuple[bool, str, dict[str, Any]]:
        if not self.router.registry.enabled("info_feed"):
            return False, "快捷视图插件未启用", {"code": "plugin_disabled"}
        module = self.router.registry.module("info_feed")
        widgets_mod = getattr(getattr(module, "routes", None), "widgets", None)
        if widgets_mod is None:
            return False, "快捷视图接口不可用", {"code": "route_missing"}
        widget_id = _clean_text(args.get("widget_id") or args.get("id"), 40)
        aliases = {
            "食堂": "canteen", "餐厅": "canteen", "吃饭": "canteen",
            "canteen": "canteen", "空教室": "classroom", "教室": "classroom",
            "自习": "classroom", "classroom": "classroom",
        }
        if widget_id:
            widget_id = aliases.get(widget_id.lower(), widget_id.lower())
        try:
            available = widgets_mod.view_for_feed(self.router.workspace)
        except Exception as exc:  # noqa: BLE001
            return False, f"快捷视图列表读取失败：{exc}", {
                "code": "widget_failed"}
        ids = [str(item.get("id")) for item in available if item.get("id")]
        if not widget_id:
            if not ids:
                return True, "当前没有配置快捷视图。", {"widgets": []}
            titles = []
            for item_id in ids:
                try:
                    widget = widgets_mod.load_widget(self.router.workspace,
                                                     item_id)
                    titles.append("%s（%s）" % (item_id, widget.get("title") or ""))
                except Exception:  # noqa: BLE001
                    titles.append(item_id)
            return True, "可用快捷视图：" + "、".join(titles), {"widgets": ids}
        if widget_id not in ids:
            widget_id = next(
                (item_id for item_id in ids
                 if widget_id in item_id.lower()), widget_id)
        try:
            widget = widgets_mod.load_widget(self.router.workspace, widget_id)
        except Exception as exc:  # noqa: BLE001
            return False, f"快捷视图读取失败：{exc}", {"code": "widget_failed"}
        summary, message = self._widget_summary(widget)
        return True, message, {"widget": summary}

    @staticmethod
    def _widget_summary(widget: dict[str, Any]) -> tuple[dict[str, Any], str]:
        view = str(widget.get("view") or "")
        payload = widget.get("payload") or {}
        base = {"id": widget.get("id") or "", "title": widget.get("title") or "",
                "view": view, "updated_at": widget.get("updated_at") or ""}
        if view == "occupancy_list":
            places = [item for item in payload.get("places") or []
                      if isinstance(item, dict)]
            rows = []
            for place in places:
                count = place.get("count")
                capacity = place.get("capacity")
                detail = ("%s/%s 人" % (count, capacity)
                          if count is not None and capacity else "")
                rows.append({
                    "name": place.get("name") or "",
                    "status": place.get("status_label") or place.get("status") or "",
                    "count": count, "capacity": capacity,
                    "detail": detail,
                })
            date_label = payload.get("default_date") or ""
            message = ("%s（%s）：" % (base["title"] or "场所负载", date_label)
                       + "；".join(
                           ("%s %s %s" % (row["name"], row["status"],
                                         row["detail"])).strip()
                           for row in rows[:10]))
            base.update({"date": date_label, "places": rows[:20]})
            return base, message
        if view == "slot_grid":
            current = payload.get("current") or {}
            period = current.get("period")
            date = str(current.get("date") or "")
            areas = {str(item.get("id")): str(item.get("label") or item.get("id"))
                     for item in payload.get("areas") or []
                     if isinstance(item, dict)}
            free = []
            for room in payload.get("rooms") or []:
                if not isinstance(room, dict):
                    continue
                slots = (room.get("slots") or {}).get(date) or {}
                if period and str(slots.get(str(period)) or "") == "free":
                    area = areas.get(str(room.get("area") or ""),
                                     str(room.get("area") or ""))
                    free.append("%s%s%s" % (
                        (area + " ") if area else "",
                        room.get("name") or "",
                        ("（%s 座）" % room.get("seats")) if room.get("seats") else ""))
            label = str(current.get("label") or "第 %s 节" % period)
            message = ("%s（%s %s）：空闲 %d 间%s" % (
                base["title"] or "场所时段", date, label, len(free),
                ("，" + "、".join(free[:12]) + (" 等" if len(free) > 12 else ""))
                if free else "，没有查到空闲数据"))
            base.update({"date": date, "period": period, "period_label": label,
                         "free_count": len(free), "free_rooms": free[:20],
                         "note": payload.get("note") or ""})
            return base, message
        return base, "%s 最新数据已读取" % (base["title"] or base["id"])

    def _tool_plugin(self, args: dict[str, Any]
                     ) -> tuple[bool, str, dict[str, Any]]:
        name = _clean_text(args.get("name"), 40).lower()
        entry = self.router.registry.gateway_command(name)
        if entry is None:
            return False, f"插件指令不存在或未启用：/{name}", {
                "code": "plugin_disabled"}
        if entry.get("write") is not False:
            return False, f"/{name} 属于写入类插件指令，需要确认", {
                "code": "needs_confirm"}
        argv = _string_list(args.get("argv"))
        try:
            outcome = entry["handler"](self.router.workspace, argv)
        except Exception as exc:  # noqa: BLE001
            return False, f"插件指令执行失败：{exc}", {
                "code": "plugin_failed"}
        if not isinstance(outcome, dict):
            return False, "插件指令没有返回结果", {"code": "plugin_bad_response"}
        return bool(outcome.get("ok", True)), str(outcome.get("message") or ""), \
            outcome.get("result") if isinstance(outcome.get("result"), dict) else {}

    def _summarize(self, text: str, tool: str, ok: bool,
                   message: str, result: dict[str, Any]) -> str:
        result_payload: dict[str, Any] = result
        if tool == "ddl_list" and isinstance(result, dict):
            compact_items = []
            for item in result.get("items") or []:
                if not isinstance(item, dict):
                    continue
                compact_items.append({
                    key: item[key] for key in (
                        "id", "course", "title", "start_at", "due", "status",
                        "kind", "time_precision", "repeat", "place")
                    if item.get(key) not in (None, "")
                })
            result_payload = {
                "bucket": result.get("bucket"),
                "status": result.get("status"),
                "course": result.get("course"),
                "kind": result.get("kind"),
                "keyword": result.get("keyword"),
                "total": result.get("total", len(compact_items)),
                "returned": result.get("returned", len(compact_items)),
                "shown": result.get("shown", len(compact_items)),
                "offset": result.get("offset", 0),
                "limit": result.get("limit"),
                "next_offset": result.get("next_offset"),
                "has_more": bool(result.get("has_more")),
                "truncated": bool(result.get("truncated")),
                "items": compact_items,
            }
        if tool == "exam_list" and isinstance(result, dict):
            compact_exams = []
            for item in result.get("exams") or []:
                if not isinstance(item, dict):
                    continue
                compact_exams.append({
                    key: item[key] for key in (
                        "slug", "name", "date", "start_time", "end_time",
                        "time_text", "time_status", "place", "form", "kind",
                        "days_left", "in_todo", "todo_ids", "todo_status",
                        "time_source_label")
                    if item.get(key) not in (None, "", [])
                })
            result_payload = {
                "total": result.get("total", len(compact_exams)),
                "in_todo_count": result.get("in_todo_count"),
                "missing_todo": result.get("missing_todo") or [],
                "exams": compact_exams,
            }
        payload = {
            "用户原话": text,
            "工具": tool,
            "ok": ok,
            "message": message[:1200],
            "result": result_payload,
        }
        raw_result = json.dumps(payload, ensure_ascii=False)
        if len(raw_result) > MAX_TOOL_RESULT_CHARS:
            raw_result = raw_result[:MAX_TOOL_RESULT_CHARS] + "…（已截断）"
        try:
            raw = self.router.llm.complete_messages(
                [{"role": "user", "content": raw_result}],
                system=SUMMARY_SYSTEM)
            data = _parse_json_object(raw)
            reply = str((data or {}).get("reply") or "").strip()
            if reply:
                return reply
            if raw.strip() and _parse_json_object(raw) is None:
                return raw.strip()[:MAX_REPLY_CHARS]
        except Exception:  # noqa: BLE001 - 总结失败直接用工具文案
            pass
        return message or ("没有查到数据。" if ok else "这次查询失败了。")

    # ------------------------------------------------------------ 写入确认 ----
    def _handle_confirm(self, text: str, session_id: str,
                        data: dict[str, Any], request_id: str) -> dict[str, Any]:
        tool, args = self._tool_spec(data)
        summary = _clean_text(data.get("summary"), 160)
        if tool == PLUGIN_TOOL:
            name = _clean_text(args.get("name"), 40).lower()
            entry = self.router.registry.gateway_command(name)
            if entry is None:
                return self._finish_chat(
                    text, session_id,
                    f"这个插件指令现在不可用：/{name}", request_id)
            argv = _string_list(args.get("argv"))
            action, action_args = "plugin_command", {"name": name, "argv": argv}
            summary = summary or ("执行插件指令 /%s %s" % (name, " ".join(argv)))
        elif tool in WRITE_ACTIONS:
            action, action_args = tool, args
            summary = summary or self.router._summarize(tool, args)
            if tool in ("ddl_add", "ddl_update"):
                summary = self.router._ensure_ddl_summary(
                    tool, args, summary)
            detail = self.router._confirm_detail(tool, args)
            if detail:
                summary = detail
        else:
            return self._finish_chat(
                text, session_id,
                f"我不确定要执行什么操作（工具：{tool or '空'}），换个说法再试试？",
                request_id)
        if not self.config.get("confirm_writes", True):
            ok, message, result, error = self.router._execute(action, action_args)
            reply = ("已执行：" if ok else "执行失败：") + message
            return self._finish_chat(text, session_id, reply, request_id,
                                     mode="confirm",
                                     result={"executed": ok,
                                             "error": error or {}})
        pending = self.router._create_pending(action, action_args, summary,
                                              session_id)
        reply = ("先跟你确认一下：%s\n回复「确认 / 发吧 / 行」在 %d 秒内执行，"
                 "回复「取消」放弃。" % (summary, self.router.confirmation_ttl_sec))
        self.store.append(session_id, text, reply, mode="confirm")
        response = self.router._response(
            True, text, reply,
            {"handled": True, "mode": "confirm", "intent": action,
             "pending": pending.get("id")},
            confirm={"id": pending.get("id"), "summary": summary,
                     "expires_at": pending.get("expires_at")},
            request_id=request_id)
        response["session"] = session_id
        return response
