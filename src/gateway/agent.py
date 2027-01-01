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
import time
import unicodedata
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from ..common.atomic import atomic_write_json
from ..common.locking import FileLock
from . import assistant as assistant_ops
from . import assistant_state
from . import tool_trace

SCHEMA_VERSION = "1.0"
SESSION_FILE = Path("state") / "agent_sessions.json"
SESSION_ID_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,64}$")
MAX_REPLY_CHARS = 1600
MAX_TOOL_RESULT_CHARS = 3600
MAX_ARGV = 20
MAX_ARG_CHARS = 300

READ_ACTIONS = ("status", "today", "ddl_list", "ddl_get", "exam_list",
                "resolve_exam_room", "brick_search",
                "brick_detail", "timetable", "memory_list")
WRITE_ACTIONS = ("ddl_add", "ddl_update", "ddl_complete", "ddl_delete",
                 "ddl_confirm_pending", "ddl_ignore_pending",
                 "brick_mark", "queue_notify", "timetable_add",
                 "timetable_update", "timetable_delete", "course_archive",
                 "course_restore", "course_complete", "course_reactivate",
                 "course_evergreen", "exam_archive", "exam_reactivate",
                 "memory_add", "memory_delete",
                 "memory_note_add", "undo_last")
LIGHT_ACTIONS = ("memory_note_add",)
TOOL_LOG_LIMIT = 30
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
    "考完软归档：exam_list / ddl_list 默认不返回已归档/已过期考试（结束时间已过超过 2 小时"
    "或手动标记完成/归档），查完整历史需显式传 include_archived=true；ddl_update 支持 "
    "status=archived（软归档，与 deleted 严格区分）或 status=completed 标记已考完，"
    "review_active=true（或 force_active=true）重新激活复习且不会被自动兜底再次隐藏，"
    "evergreen=true 标记常青参考；search_knowledge 默认仍检索已归档科目的知识砖。"
    "用户泛指“安排今天复习”时只针对活跃科目；显式点名已归档科目（如“复习一下线代”）"
    "时不受归档状态拦截，正常调用题库/笔记/模考流程。用户说“把 XX 标记已考完 / 归档 XX”"
    "用 course_complete；“重新激活 XX 复习”用 course_reactivate；“把 XX 设为常青”用 "
    "course_evergreen（evergreen=true）；这些写入走 confirm，完成后可回复撤销/撤回或调用 "
    "undo_last 回滚。\n"
    "只读工具：{read_tools}\n写入工具（需确认）：{write_tools}\n{plugin_lines}"
)

SUMMARY_SYSTEM = (
    "你是 FolioForge 本地工作台的对话助手。根据工具返回的真实数据，用自然、"
    "简洁的中文回答用户原问题，不要提 JSON、工具名或内部字段；数据缺失就如实说。"
    "只输出一个 JSON 对象：{\"mode\":\"chat\",\"reply\":\"…\"}"
)

AGENT_TOOL_PROTOCOL = (
    "【硬约束补充（工具调度层强制）】\n"
    "1. 禁止「嘴上改了」：未拿到写工具真实成功返回值（已执行）或待确认卡片之前，"
    "严禁在回复里声称「已修改/已删除/已精简/已更新/已记下」；纯 chat 不会执行任何写入。\n"
    "2. 涉及 #id 必须先调用 ddl_get(id) 精确直查，禁止用课程名模糊匹配顶替；"
    "用户问「纯考试 / 考试安排」优先调用 exam_list 或 ddl_list(kind=\"exam\")；"
    "问考场地点可先用 resolve_exam_room(ddl_id) 按学号确定性解析。\n"
    "3. 写分级：ddl_update 仅修改单条 title / location / note（且 location 来自 "
    "resolve_exam_room 高置信度结果或用户原话）时可用 mode:\"tool\" 直接执行（L1 自动、"
    "免二次确认、可撤回）；删除、status=dropped、批量修改、修改起止时间或课程归属、"
    "低置信度/歧义地点写入、通知/邮件/课表/课程写入必须走 mode:\"confirm\" 等 60 秒确认。\n"
    "4. 「记住：……」类非敏感偏好或课程别名用 memory_note_add（L1 自动追加到 "
    "assistant_memory.md，可撤回）；不要写入密码、Cookie、学号等敏感信息。\n"
    "5. 屏幕视野：用户说「这个 / 刚才那个 / 再改一下 / 填地点」且未写 #id 时，优先用"
    "【屏幕视野 ui_context】的 selected_ddl_id 或【会话实体 active_entities】的 "
    "last_ddl_id，先调 ddl_get(id) 核实；存在多候选时先澄清，严禁盲猜。\n"
    "6. 多步任务：拿到工具返回后可继续输出 tool / confirm JSON（最多 6 步），"
    "完成后再输出 chat 总结。工具返回的 id / course / kind / status / location / "
    "time_precision / source_excerpt 是权威数据，不要二次压扁或臆造。\n"
    "7. resolve_exam_room 是当前已挂载的可用只读工具：即便 ddl_get 返回的 location "
    "已非空，只要用户问「按学号填/查/核对考场或地点」，也必须真实调用 "
    "resolve_exam_room(ddl_id) 核实后才能作答/下结论，禁止凭猜测跳过。\n"
    "8. 未收到任何工具 error 记录时，严禁在回复里声称某工具「未连接 / 调用失败 / "
    "读不到 / 不可用」；L1 自动执行成功时直接复述「已执行：…」回执，不得再提示"
    "用户「再走确认 / 二次确认」。\n"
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

    @staticmethod
    def _default_entities() -> dict[str, Any]:
        return {"last_ddl_id": None, "last_course": "",
                "last_action_id": ""}

    def active_entities(self, session_id: str, *,
                        now: datetime | None = None) -> dict[str, Any]:
        session_id = sanitize_session_id(session_id)
        with self._lock():
            sessions = self._prune(self._read(), now)
            entry = sessions.get(session_id) if isinstance(
                sessions.get(session_id), dict) else {}
        raw = entry.get("active_entities") if isinstance(entry, dict) else None
        out = self._default_entities()
        if isinstance(raw, dict):
            try:
                last_id = raw.get("last_ddl_id")
                out["last_ddl_id"] = int(last_id) if last_id not in (
                    None, "") else None
            except (TypeError, ValueError):
                out["last_ddl_id"] = None
            out["last_course"] = _clean_text(raw.get("last_course"), 80)
            out["last_action_id"] = _clean_text(
                raw.get("last_action_id"), 80)
        return out

    def update_active_entities(self, session_id: str, *,
                               now: datetime | None = None,
                               **updates: Any) -> dict[str, Any]:
        session_id = sanitize_session_id(session_id)
        stamp = _now_iso(now)
        with self._lock():
            sessions = self._prune(self._read(), now)
            entry = sessions.get(session_id)
            entry = dict(entry) if isinstance(entry, dict) else {}
            current = self._default_entities()
            raw = entry.get("active_entities")
            if isinstance(raw, dict):
                current.update(raw)
            for key in ("last_ddl_id", "last_course", "last_action_id"):
                if key in updates and updates[key] is not None:
                    current[key] = updates[key]
            if current.get("last_ddl_id") not in (None, ""):
                try:
                    current["last_ddl_id"] = int(current["last_ddl_id"])
                except (TypeError, ValueError):
                    current["last_ddl_id"] = None
            current["last_course"] = _clean_text(
                current.get("last_course"), 80)
            current["last_action_id"] = _clean_text(
                current.get("last_action_id"), 80)
            entry["active_entities"] = current
            entry.setdefault("updated_at", stamp)
            sessions[session_id] = entry
            self._write(sessions)
        return current

    def append_tool_log(self, session_id: str, item: dict[str, Any], *,
                        now: datetime | None = None) -> None:
        session_id = sanitize_session_id(session_id)
        stamp = _now_iso(now)
        entry_row = {
            "at": stamp,
            "tool": _clean_text(item.get("tool"), 40),
            "status": _clean_text(item.get("status"), 20),
            "error": _clean_text(item.get("error"), 160),
            "matched_ids": [int(x) for x in (item.get("matched_ids") or [])
                            if str(x).lstrip("#＃").isdigit()][:20],
            "result_count": int(item.get("result_count") or 0),
            "undo_id": _clean_text(item.get("undo_id"), 60),
            "write_tier": _clean_text(item.get("write_tier"), 20),
            "summary": _clean_text(item.get("summary"), 240),
        }
        with self._lock():
            sessions = self._prune(self._read(), now)
            entry = sessions.get(session_id)
            entry = dict(entry) if isinstance(entry, dict) else {}
            log = [dict(row) for row in entry.get("tool_log") or []
                   if isinstance(row, dict)]
            log.append(entry_row)
            entry["tool_log"] = log[-TOOL_LOG_LIMIT:]
            entry.setdefault("updated_at", stamp)
            sessions[session_id] = entry
            self._write(sessions)

    def tool_log(self, session_id: str, *,
                 now: datetime | None = None) -> list[dict[str, Any]]:
        session_id = sanitize_session_id(session_id)
        with self._lock():
            sessions = self._prune(self._read(), now)
            entry = sessions.get(session_id) if isinstance(
                sessions.get(session_id), dict) else {}
        return [dict(row) for row in entry.get("tool_log") or []
                if isinstance(row, dict)]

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
            "ddl_list(args: status=pending|done|dropped|archived|all（默认 pending，按时间升序；"
            "默认不返回 dropped 与已归档/已过期考试）, include_archived?（默认 false，"
            "true 可查已归档/已过期/已考完历史）, kind?, keyword?, course?, id? 显式传 id 等于精确直查, "
            "limit?=20, offset?=0；返回 total/returned/next_offset；查某课程历史/全部待办"
            "必须 bucket=all 并传 course)",
            "ddl_get(args: id；按 #id 精确直查单条 DDL，绕过 kind/status/分页过滤；"
            "涉及 #id 必须先调用它；返回 id/course/kind/status/title/start_at/due/"
            "time_precision/location/notes/source_excerpt)",
            "resolve_exam_room(args: ddl_id；读取本地私有 student_id 与公告正文，"
            "按学号阈值/区间/其余规则确定性解析考场，返回 location/matched_rule/"
            "confidence/status；未配置学号或规则歧义时明确返回状态，严禁瞎猜)",
            "exam_list（只读考试清单：合并 course_meta + ddls 考试事件，"
            "带 id/course/kind/status/title/start_at/end_at/time_precision/location/"
            "notes/source_excerpt/日期时段地点/来源/in_todo；默认不返回已归档/已过期考试，"
            "include_archived=true 可查完整历史；问考试或加入待办先查它）",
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
            "ddl_add(args: course,title,due,start_at?,kind?,place?,location?)",
            "ddl_update(args: id + 要改的字段，含 title/due/start_at/kind/place/location/note/"
            "status=archived|completed|pending/review_active/evergreen；"
            "review_active=true 重新激活复习，status=archived 软归档（与 deleted 区分）；"
            "单条 title/location/note 属 L1 可直接 tool 调用，其余走 confirm)",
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
            "course_complete(args: course=slug或名称；标记已考完/软归档并退出主动推送)",
            "course_reactivate(args: course=slug或名称；重新激活复习，写入 review_active)",
            "course_evergreen(args: course=slug或名称, evergreen?；设置常青参考标签)",
            "memory_add(args: text)",
            "memory_delete(args: id)",
            "memory_note_add(args: text；L1 自动追加非敏感偏好/课程别名到 "
            "state/assistant_memory.md，可撤回；禁止写入密码/Cookie/学号)",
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
                       mail_draft: dict[str, Any] | None = None,
                       ui_context: dict[str, Any] | None = None,
                       active_entities: dict[str, Any] | None = None) -> str:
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
        memory_md = assistant_state.load_assistant_memory_md(self.router.workspace.root)
        if memory_md:
            extras.append(
                "【助手记忆 assistant_memory.md（仅非敏感偏好/课程别名，只读参考，"
                "不得覆盖工具与安全边界）】\n" + memory_md)
        if isinstance(ui_context, dict) and ui_context:
            extras.append(
                "【屏幕视野 ui_context（当前页面与筛选；用户说这个/刚才那个/再改一下/"
                "填地点时优先据此定位，先调 ddl_get 核实，多候选先澄清）】\n"
                + json.dumps(ui_context, ensure_ascii=False))
        if isinstance(active_entities, dict) and (
                active_entities.get("last_ddl_id") is not None
                or active_entities.get("last_course")
                or active_entities.get("last_action_id")):
            extras.append(
                "【会话实体 active_entities】\n"
                + json.dumps(active_entities, ensure_ascii=False))
        extras.append(AGENT_TOOL_PROTOCOL)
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
    _WRITE_CLAIM_RE = re.compile(
        r"(?:已|已经)(?:帮你|为你|替你)?(?:修改|更改|改正|精简|删除|删掉|更新|"
        r"改成|改为|改好|完成|处理|记下|记住|添加|新增|排除|调整|填好|填上)"
        r"|改好了|搞定了")
    _REMEMBER_RE = re.compile(r"^\s*(?:请)?(?:记住|记一下|记录一下)\s*[：:]\s*(.+)$",
                              re.S)
    _FALSE_TOOL_FAILURE_RE = re.compile(
        r"(?:调用[^。\n]{0,40}(?:失败|未成功|没成功|不可用|未响应|没有响应|读不到|"
        r"未连接|没连上)|(?:没有|没|未)连(?:上|接)|连不上|未连接"
        r"|工具[^。\n]{0,16}(?:失败|不可用|未连接|未注册|未加载|读不到|报错|异常|"
        r"不可达|没响应)|无法(?:调用|使用|连接)[^。\n]{0,16}(?:工具|函数|"
        r"resolve_exam_room|ddl_get|ddl_list|exam_list))")
    _KNOWN_TOOLS = ("resolve_exam_room", "ddl_get", "ddl_list", "exam_list",
                    "timetable", "memory_list", "brick_search", "brick_detail",
                    "academic_calendar", "feed_widgets")

    @classmethod
    def _remember_text(cls, text: str) -> str:
        match = cls._REMEMBER_RE.match(str(text or ""))
        return match.group(1).strip() if match else ""
    _HONEST_NO_WRITE_REPLY = (
        "我还没有真正执行修改（本轮未调用写工具，数据没有改动）。"
        "如果要改，请告诉我要改哪一条、改成什么，我会先查实再按分级处理。")

    @staticmethod
    def _sanitize_ui_context(value: Any) -> dict[str, Any]:
        if not isinstance(value, dict):
            return {}
        out: dict[str, Any] = {}
        for key in ("tab", "view", "page"):
            text = _clean_text(value.get(key), 40)
            if text:
                out[key] = text
        filters = value.get("filters")
        if isinstance(filters, dict):
            clean_filters = {}
            for key in ("status", "course", "kind"):
                text = _clean_text(filters.get(key), 80)
                if text:
                    clean_filters[key] = text
            if clean_filters:
                out["filters"] = clean_filters
        selected = value.get("selected_ddl_id")
        if selected not in (None, ""):
            try:
                out["selected_ddl_id"] = int(str(selected).lstrip("#＃"))
            except (TypeError, ValueError):
                pass
        visible = value.get("visible_ddl_ids")
        if isinstance(visible, (list, tuple)):
            ids = []
            for item in visible[:30]:
                try:
                    ids.append(int(str(item).lstrip("#＃")))
                except (TypeError, ValueError):
                    continue
            out["visible_ddl_ids"] = ids
        return out

    @staticmethod
    def _extract_matched_ids(result: dict[str, Any] | None) -> list[int]:
        result = result if isinstance(result, dict) else {}
        ids: list[int] = []

        def add(value: Any) -> None:
            try:
                number = int(str(value).lstrip("#＃"))
            except (TypeError, ValueError):
                return
            if number > 0 and number not in ids:
                ids.append(number)

        for value in result.get("matched_ids") or []:
            add(value)
        for key in ("id", "ddl_id"):
            if result.get(key) not in (None, ""):
                add(result.get(key))
        item = result.get("item")
        if isinstance(item, dict):
            add(item.get("id"))
        for row in result.get("items") or []:
            if isinstance(row, dict):
                add(row.get("id"))
        for row in result.get("exams") or []:
            if isinstance(row, dict):
                add(row.get("id"))
        return ids

    @staticmethod
    def _result_count(tool: str, ok: bool, result: dict[str, Any]
                      ) -> int:
        if not isinstance(result, dict):
            return 1 if ok else 0
        for key in ("total", "count"):
            if result.get(key) is not None:
                try:
                    return int(result.get(key))
                except (TypeError, ValueError):
                    pass
        for key in ("items", "exams", "entries"):
            if isinstance(result.get(key), list):
                return len(result[key])
        if tool in ("ddl_get", "resolve_exam_room") and ok:
            return 1
        return 1 if ok else 0

    def _record_tool(self, turn: dict[str, Any], tool: str,
                     args: dict[str, Any], ok: bool, message: str,
                     result: dict[str, Any], *, write_tier: str = "read_only",
                     undo_id: str = "", status: str = "",
                     error: str = "") -> None:
        result = result if isinstance(result, dict) else {}
        ids = self._extract_matched_ids(result)
        session_id = turn.get("session_id") or "default"
        if tool == "ddl_get" and ok:
            for value in ids:
                turn["seen_ddl_ids"].add(value)
        if tool == "resolve_exam_room":
            ddl_id = result.get("ddl_id")
            try:
                ddl_id = int(ddl_id)
            except (TypeError, ValueError):
                ddl_id = 0
            if ddl_id:
                turn["seen_ddl_ids"].add(ddl_id)
                if ok and str(result.get("confidence") or "") == "high" \
                        and result.get("location"):
                    turn["verified_locations"][ddl_id] = str(
                        result.get("location"))
            if ddl_id and not ids:
                ids = [ddl_id]
        for value in ids:
            if value not in turn["matched_ids"]:
                turn["matched_ids"].append(value)
        course = ""
        item = result.get("item") if isinstance(result.get("item"), dict) else {}
        course = str(result.get("course") or item.get("course") or "").strip()
        if not course and isinstance(result.get("exams"), list) and result["exams"]:
            course = str((result["exams"][0] or {}).get("name") or "")
        if course:
            turn["last_course"] = course
        last_ddl = None
        raw_id = args.get("id") if isinstance(args, dict) else None
        if raw_id in (None, "") and isinstance(args, dict):
            raw_id = args.get("ddl_id")
        try:
            last_ddl = int(str(raw_id).lstrip("#＃")) if raw_id not in (
                None, "") else None
        except (TypeError, ValueError):
            last_ddl = None
        if last_ddl is None and len(ids) == 1:
            last_ddl = ids[0]
        updates: dict[str, Any] = {}
        if last_ddl:
            updates["last_ddl_id"] = last_ddl
        if turn.get("last_course"):
            updates["last_course"] = turn["last_course"]
        action_id = undo_id or turn.get("pending_id") or ""
        if action_id:
            updates["last_action_id"] = action_id
        if updates:
            self.store.update_active_entities(session_id, **updates)
        status_text = status or ("ok" if ok else "error")
        if not error and not ok:
            error = _clean_text(message, 160)
        diff_summary = result.get("diff_summary")
        if diff_summary is None and result.get("diff"):
            diff_summary = {"diff": result.get("diff")}
        if tool == "ddl_list" and ok and isinstance(result.get("items"), list):
            turn["ddl_list_items"] = list(result["items"])
        turn["trace_calls"].append({
            "tool": tool, "args": args if isinstance(args, dict) else {},
            "result_count": self._result_count(tool, ok, result),
            "matched_ids": list(ids), "status": status_text,
            "error": error, "write_tier": write_tier, "undo_id": undo_id,
            "diff_summary": diff_summary})
        try:
            self.store.append_tool_log(session_id, {
                "tool": tool, "status": status_text, "error": error,
                "matched_ids": ids,
                "result_count": self._result_count(tool, ok, result),
                "undo_id": undo_id, "write_tier": write_tier,
                "summary": message})
        except Exception:  # noqa: BLE001 - 会话日志失败不影响工具结果
            pass

    @staticmethod
    def _reference_hint(text: str, ui_context: dict[str, Any],
                        active_entities: dict[str, Any]) -> str:
        """省略/指代且未写 #id 时，把焦点 DDL 或多候选提示注入系统视野。"""
        value = str(text or "")
        if re.search(r"[#＃]\s*\d+", value):
            return ""
        if not re.search(r"(这个|那个|刚才|这条|那条|它|再改|填地点|改一下|"
                         r"删掉|改好|精简)", value):
            return ""
        selected = ui_context.get("selected_ddl_id")
        if selected in (None, ""):
            selected = active_entities.get("last_ddl_id")
        if selected not in (None, ""):
            try:
                number = int(selected)
            except (TypeError, ValueError):
                number = 0
            if number > 0:
                return (
                    "【指代提示（本地确定性）】用户未写 #id；当前焦点 DDL 为 #%d"
                    "（来自 ui_context.selected_ddl_id / active_entities.last_ddl_id）。"
                    "涉及查询或写入前必须先调用 ddl_get(%d) 核实，严禁盲猜或改错条目。"
                    % (number, number))
        visible = [int(item) for item in (ui_context.get("visible_ddl_ids") or [])
                   if str(item).lstrip("#＃").isdigit()][:10]
        if len(visible) == 1:
            return (
                "【指代提示（本地确定性）】用户未写 #id；当前唯一可见候选 DDL 为 #%d，"
                "请先调用 ddl_get(%d) 核实后再操作。" % (visible[0], visible[0]))
        if len(visible) > 1:
            return (
                "【指代提示（本地确定性）】用户未写 #id 且当前没有唯一焦点"
                "（可见候选：%s）；请先向用户澄清指哪一条，严禁盲猜选中其中一条。"
                % "、".join("#%d" % item for item in visible))
        return ""

    def _emit_turn_traces(self, turn: dict[str, Any], *,
                          error: str = "") -> list[dict[str, Any]]:
        if turn.get("traces_emitted"):
            return turn.get("traces") or []
        turn["traces_emitted"] = True
        meta = turn.get("model_meta") or {}
        route = str(getattr(self.router.llm, "mode", "") or
                    self.router.llm_config.get("mode") or "llm")
        latency_ms = int(meta.get("latency_ms") or
                         (time.monotonic() - turn["started"]) * 1000)
        base = {
            "turn_id": turn["turn_id"],
            "entry": turn.get("entry") or "web",
            "user_query_preview": turn.get("user_text") or "",
            "route": route,
            "stage": str(meta.get("stage") or ""),
            "model": str(meta.get("model") or route),
            "fallback_used": bool(meta.get("fallback_used")),
            "latency_ms": latency_ms,
            "tokens": meta.get("tokens"),
            "step_parse_error": str(turn.get("step_parse_error") or ""),
            "raw_mode": str(turn.get("raw_mode") or ""),
        }
        calls = turn.get("trace_calls") or []
        entries: list[dict[str, Any]] = []
        if not calls:
            calls = [{
                "tool": "chat", "args": {}, "result_count": 0,
                "matched_ids": list(turn.get("matched_ids") or []),
                "status": "error" if error else "ok",
                "error": error, "write_tier": "read_only", "undo_id": ""}]
        for call in calls:
            record = dict(base)
            record.update({
                "tool_name": call.get("tool") or "",
                "sanitized_args": call.get("args") or {},
                "result_count": call.get("result_count") or 0,
                "matched_ids": call.get("matched_ids") or [],
                "status": call.get("status") or "",
                "error": call.get("error") or error,
                "write_tier": call.get("write_tier") or "read_only",
                "undo_id": call.get("undo_id") or "",
                "diff_summary": call.get("diff_summary"),
            })
            entries.append(tool_trace.append_trace(
                self.router.workspace.root, record))
        turn["traces"] = entries
        return entries

    def _tool_payload(self, text: str, tool: str, ok: bool,
                      message: str, result: dict[str, Any]) -> dict[str, Any]:
        result_payload: dict[str, Any] = result
        if tool == "ddl_list" and isinstance(result, dict):
            compact_items = []
            for item in result.get("items") or []:
                if not isinstance(item, dict):
                    continue
                row = {key: item[key] for key in (
                    "id", "course", "title", "start_at", "due", "end_at",
                    "status", "kind", "time_precision", "repeat", "place",
                    "location", "source_excerpt", "notes")
                    if item.get(key) not in (None, "")}
                if isinstance(row.get("notes"), str) and len(row["notes"]) > 240:
                    row["notes"] = row["notes"][:240] + "…"
                compact_items.append(row)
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
                "matched_ids": result.get("matched_ids") or [],
                "items": compact_items,
            }
        if tool == "exam_list" and isinstance(result, dict):
            compact_exams = []
            for item in result.get("exams") or []:
                if not isinstance(item, dict):
                    continue
                row = {key: item[key] for key in (
                    "id", "slug", "name", "course", "kind", "ddl_kind",
                    "status", "title", "date", "start_at", "end_at",
                    "start_time", "end_time", "time_text", "time_status",
                    "time_precision", "location", "place", "form",
                    "days_left", "in_todo", "todo_ids", "todo_status",
                    "time_source_label", "source_excerpt")
                    if item.get(key) not in (None, "", [])}
                if item.get("notes"):
                    notes = str(item["notes"])
                    row["notes"] = notes[:300] + ("…" if len(notes) > 300 else "")
                if isinstance(row.get("source_excerpt"), str) \
                        and len(row["source_excerpt"]) > 300:
                    row["source_excerpt"] = row["source_excerpt"][:300] + "…"
                compact_exams.append(row)
            result_payload = {
                "total": result.get("total", len(compact_exams)),
                "in_todo_count": result.get("in_todo_count"),
                "missing_todo": result.get("missing_todo") or [],
                "matched_ids": result.get("matched_ids") or [],
                "exams": compact_exams,
            }
        payload = {
            "用户原话": text,
            "工具": tool,
            "ok": ok,
            "message": str(message or "")[:1200],
            "result": result_payload,
        }
        return payload

    def _tool_result_message(self, text: str, tool: str, ok: bool,
                             message: str, result: dict[str, Any],
                             step: int) -> str:
        payload = self._tool_payload(text, tool, ok, message, result)
        raw_result = json.dumps(payload, ensure_ascii=False)
        if len(raw_result) > MAX_TOOL_RESULT_CHARS:
            raw_result = raw_result[:MAX_TOOL_RESULT_CHARS] + "…（已截断）"
        return ("【工具返回 #%d】%s\n%s\n如果还需要调用工具或发起确认，请继续只输出一个 JSON "
                "对象；否则输出 {\"mode\":\"chat\",\"reply\":\"...\"} 作答。"
                % (step + 1, tool, raw_result))

    def _guard_claimed_write(self, reply: str,
                             turn: dict[str, Any]) -> tuple[str, dict[str, Any]] | None:
        if turn.get("write_done") or turn.get("pending_id"):
            return None
        text = str(reply or "")
        if not self._WRITE_CLAIM_RE.search(text):
            return None
        return self._HONEST_NO_WRITE_REPLY, {
            "claimed_without_tool": True,
            "original_claim_preview": _clean_text(text, 120)}

    def _guard_false_tool_failure(self, reply: str, turn: dict[str, Any]
                                  ) -> tuple[str, dict[str, Any]] | None:
        """模型声称工具失败/未连接但本轮 trace 没有对应 error 时，拦截并如实提示。"""
        text = str(reply or "")
        if not self._FALSE_TOOL_FAILURE_RE.search(text):
            return None
        calls = [call for call in (turn.get("trace_calls") or [])
                 if isinstance(call, dict)]
        mentioned = [name for name in self._KNOWN_TOOLS if name in text]
        if mentioned:
            false_claim = any(
                not any(call.get("tool") == name and (
                    str(call.get("status") or "") == "error"
                    or bool(call.get("error")))
                    for call in calls)
                for name in mentioned)
            if not false_claim:
                return None
        else:
            had_error = any(
                str(call.get("status") or "") == "error"
                or bool(call.get("error")) for call in calls)
            if had_error:
                return None
        ok_names = []
        for call in calls:
            name = str(call.get("tool") or "")
            if name and str(call.get("status") or "") == "ok" \
                    and name not in ok_names:
                ok_names.append(name)
        if ok_names:
            replacement = (
                "本轮没有收到任何工具错误记录（已成功调用：%s），相关工具当前可用；"
                "请重试，或直接发送「按学号填 #id 的考场」走确定性核对。"
                % "、".join(ok_names))
        else:
            replacement = (
                "本轮没有调用任何工具，也没有工具错误记录；相关工具当前可用，"
                "请不要凭猜测声称工具失败，请重试。")
        return replacement, {
            "false_tool_failure_guard": True,
            "claimed_tool_failure_preview": _clean_text(text, 120)}

    def _sync_model_meta(self, turn: dict[str, Any]) -> None:
        """把 LLM 客户端最近一次调用的真实 meta 写回本轮（成功与异常路径都要）。"""
        meta = getattr(self.router.llm, "last_meta", None)
        if isinstance(meta, dict) and meta:
            turn["model_meta"] = dict(meta)

    def _forced_exam_lookup(self, text: str
                            ) -> tuple[bool, str, dict[str, Any]] | None:
        value = str(text or "")
        if not any(token in value for token in ("纯考试", "考试安排", "几场考试",
                                                "哪些考试", "所有考试")):
            return None
        ok, message, result, _error = self.router._execute("exam_list", {})
        return ok, message, result or {}

    def respond(self, text: str, *, session_id: str = "default",
                request_id: str = "",
                attachments: list[dict[str, Any]] | None = None,
                mail_draft: dict[str, Any] | None = None,
                ui_context: dict[str, Any] | None = None,
                debug_trace: bool = False) -> dict[str, Any]:
        session_id = sanitize_session_id(session_id)
        history = self.store.history(session_id)
        active_entities = self.store.active_entities(session_id)
        clean_ui = self._sanitize_ui_context(ui_context)
        pdf_block, _pdf_used = self._pdf_context_block(session_id, attachments, text)
        user_content = text
        if pdf_block:
            user_content = ((text.rstrip() + "\n\n" + pdf_block)
                            if text.strip() else pdf_block)
        try:
            timeout_sec = float(self.config.get("tool_loop_timeout_sec")
                                or 75.0)
        except (TypeError, ValueError):
            timeout_sec = 75.0
        turn: dict[str, Any] = {
            "turn_id": tool_trace.new_turn_id(),
            "entry": "web",
            "user_text": text,
            "started": time.monotonic(),
            "deadline": time.monotonic() + max(5.0, timeout_sec),
            "messages": history + [{"role": "user", "content": user_content}],
            "system": self._system_prompt(
                attachments=attachments, mail_draft=mail_draft,
                ui_context=clean_ui, active_entities=active_entities),
            "seen_ddl_ids": set(),
            "verified_locations": {},
            "tools_used": [],
            "matched_ids": [],
            "trace_calls": [],
            "last_tool": "",
            "last_tool_ok": True,
            "write_done": None,
            "pending_id": "",
            "undo_id": "",
            "last_course": "",
            "model_meta": {},
            "session_id": session_id,
            "debug_trace": bool(debug_trace),
        }
        ref_note = self._reference_hint(text, clean_ui, active_entities)
        if ref_note:
            turn["system"] = turn["system"] + "\n\n" + ref_note
        try:
            max_steps = int(self.config.get("max_tool_steps") or 6)
        except (TypeError, ValueError):
            max_steps = 6
        max_steps = max(1, min(max_steps, 12))
        final_reply = ""
        last_result_payload: dict[str, Any] = {}
        for step in range(max_steps):
            if time.monotonic() > turn["deadline"]:
                final_reply = "这次处理超时了，请稍后再试或把请求拆小一点。"
                break
            try:
                raw = self._complete_with_attachments(
                    turn["messages"], turn["system"], attachments)
            except Exception as exc:  # noqa: BLE001 - LLM 故障降级
                # 失败路径也要回填真实 stage/model/fallback_used（例如 qodercn 忙后
                # 回退 codex 仍超时时 fallback_used=true），trace 不能记成 false。
                self._sync_model_meta(turn)
                if not turn["tools_used"]:
                    self._emit_turn_traces(
                        turn, error="%s: %s" % (type(exc).__name__, str(exc)[:160]))
                    response = self.router._response(
                        True, text,
                        "AI 助手暂时不可用（%s: %s）。\n可直接使用斜杠指令：\n%s"
                        % (type(exc).__name__, str(exc)[:160],
                           self.router.help_text()),
                        {"handled": False, "llm_error": type(exc).__name__},
                        request_id=request_id)
                    response["session"] = session_id
                    return response
                final_reply = "工具已执行，但生成总结时模型暂不可用，请直接查看数据变化或稍后重试。"
                break
            self._sync_model_meta(turn)
            data = _parse_json_object(raw)
            if data is None:
                turn["step_parse_error"] = _clean_text(str(raw or ""), 200)
                turn["raw_mode"] = "unparsed"
                candidate = str(raw or "").strip()[:MAX_REPLY_CHARS] or "我在。"
                guard = self._guard_false_tool_failure(candidate, turn)
                if guard is not None:
                    candidate, meta_extra = guard
                    last_result_payload.update(meta_extra)
                write_guard = self._guard_claimed_write(candidate, turn)
                if write_guard is not None:
                    candidate, meta_extra = write_guard
                    last_result_payload.update(meta_extra)
                final_reply = candidate
                break
            mode = str(data.get("mode") or "").strip().lower()
            turn["raw_mode"] = mode or "unknown"
            tool, args = self._tool_spec(data)
            if mode in ("tool", "confirm") and tool in MAIL_TOOLS:
                self._emit_turn_traces(turn)
                return self._handle_mail_tool(
                    text, session_id, request_id, tool, args,
                    attachments=attachments, mail_draft=mail_draft)
            if mode == "chat":
                remember = self._remember_text(text)
                if remember and not turn["tools_used"]:
                    outcome = self.router.run_light_write(
                        "memory_note_add", {"text": remember},
                        user_text=text,
                        verified_locations=turn["verified_locations"])
                    if outcome is not None:
                        ok, message, result, error, undo_id = outcome
                        self._record_tool(
                            turn, "memory_note_add", {"text": remember},
                            ok, message, result, write_tier="L1_auto",
                            undo_id=undo_id)
                        turn["write_done"] = {
                            "tool": "memory_note_add", "ok": ok,
                            "undo_id": undo_id, "diff": []}
                        turn["undo_id"] = undo_id or turn["undo_id"]
                        turn["tools_used"].append("memory_note_add")
                        final_reply = message if ok else ("未记住：" + message)
                        last_result_payload = {
                            "tool": "memory_note_add", "tool_ok": ok,
                            "write_tier": "L1_auto", "undo_id": undo_id}
                        break
                reply = str(data.get("reply") or "").strip() \
                    or str(raw or "").strip()[:MAX_REPLY_CHARS] or "我在。"
                false_guard = self._guard_false_tool_failure(reply, turn)
                if false_guard is not None:
                    reply, meta_extra = false_guard
                    last_result_payload.update(meta_extra)
                guard = self._guard_claimed_write(reply, turn)
                if guard is not None:
                    reply, meta_extra = guard
                    last_result_payload.update(meta_extra)
                final_reply = reply
                break
            is_write = (tool in WRITE_ACTIONS or tool in LIGHT_ACTIONS
                        or self._is_write_plugin(tool, args))
            if mode == "tool" and not is_write:
                ok, message, result = self._run_read(tool, args)
                if tool == "ddl_get" and ok and result.get("id") is not None:
                    turn["seen_ddl_ids"].add(int(result["id"]))
                if tool == "resolve_exam_room" and ok:
                    try:
                        rid = int(result.get("ddl_id") or 0)
                    except (TypeError, ValueError):
                        rid = 0
                    if rid:
                        turn["seen_ddl_ids"].add(rid)
                        if str(result.get("confidence") or "") == "high" \
                                and result.get("location"):
                            turn["verified_locations"][rid] = str(
                                result["location"])
                self._record_tool(turn, tool, args, ok, message, result,
                                  write_tier="read_only")
                turn["last_tool"] = tool
                turn["last_tool_ok"] = ok
                turn["tools_used"].append(tool)
                last_result_payload = {"tool": tool, "tool_ok": ok}
                turn["messages"].append({"role": "assistant", "content": raw})
                turn["messages"].append({
                    "role": "user",
                    "content": self._tool_result_message(
                        text, tool, ok, message, result, step)})
                continue
            if mode in ("tool", "confirm") and is_write:
                action = tool
                if tool == PLUGIN_TOOL:
                    tier = "L2_confirm"
                else:
                    tier = self.router.classify_write_tier(
                        action, args, user_text=text,
                        verified_locations=turn["verified_locations"])
                if tier == "L1_auto":
                    outcome = self.router.run_light_write(
                        action, args, user_text=text,
                        verified_locations=turn["verified_locations"])
                    if outcome is not None:
                        ok, message, result, error, undo_id = outcome
                        self._record_tool(
                            turn, tool, args, ok, message, result,
                            write_tier="L1_auto", undo_id=undo_id)
                        turn["write_done"] = {
                            "tool": tool, "ok": ok, "undo_id": undo_id,
                            "diff": (result or {}).get("diff") or []}
                        turn["undo_id"] = undo_id or turn["undo_id"]
                        turn["last_tool"] = tool
                        turn["last_tool_ok"] = ok
                        turn["tools_used"].append(tool)
                        reply = message if ok else ("执行失败：" + message)
                        return self._finish_chat(
                            text, session_id, reply, request_id,
                            mode="tool",
                            result={"tool": tool, "tool_ok": ok,
                                    "write_tier": "L1_auto",
                                    "undo_id": undo_id,
                                    "diff": (result or {}).get("diff") or []},
                            turn=turn, debug_trace=debug_trace)
                resp = self._handle_confirm(
                    text, session_id, data, request_id, turn=turn)
                return resp
            if mode == "confirm":
                resp = self._handle_confirm(
                    text, session_id, data, request_id, turn=turn)
                return resp
            final_reply = str(data.get("reply") or "").strip() \
                or str(raw or "").strip()[:MAX_REPLY_CHARS] or "我在。"
            false_guard = self._guard_false_tool_failure(final_reply, turn)
            if false_guard is not None:
                final_reply, meta_extra = false_guard
                last_result_payload.update(meta_extra)
            write_guard = self._guard_claimed_write(final_reply, turn)
            if write_guard is not None:
                final_reply, meta_extra = write_guard
                last_result_payload.update(meta_extra)
            break
        if not final_reply:
            final_reply = ("已处理到最大步数，请查看工作台数据或把请求拆小一点。"
                           if turn["tools_used"] else "我在。")
        if not turn["tools_used"] and not turn["write_done"] \
                and not turn["pending_id"]:
            forced = self._forced_widget_lookup(text)
            if forced is not None:
                ok, message, result = forced
                self._record_tool(turn, "feed_widgets",
                                  {"widget_id": "auto"}, ok, message, result,
                                  write_tier="read_only")
                final_reply = self._summarize(text, "feed_widgets", ok,
                                              message, result)
                last_result_payload = {"tool": "feed_widgets", "tool_ok": ok}
            else:
                exam_forced = self._forced_exam_lookup(text)
                if exam_forced is not None:
                    ok, message, result = exam_forced
                    self._record_tool(turn, "exam_list", {}, ok, message,
                                      result, write_tier="read_only")
                    final_reply = self._summarize(text, "exam_list", ok,
                                                  message, result)
                    last_result_payload = {"tool": "exam_list", "tool_ok": ok}
        response = self._finish_chat(
            text, session_id, final_reply, request_id,
            mode=("tool" if turn["tools_used"] else "chat"),
            result=last_result_payload, turn=turn,
            debug_trace=debug_trace)
        return response

    def _finish_chat(self, text: str, session_id: str, reply: str,
                     request_id: str, *, mode: str = "chat",
                     result: dict[str, Any] | None = None,
                     turn: dict[str, Any] | None = None,
                     debug_trace: bool = False) -> dict[str, Any]:
        reply = unicodedata.normalize("NFC", str(reply or ""))
        reply = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", " ", reply).strip()
        reply = reply[:MAX_REPLY_CHARS]
        self.store.append(session_id, text, reply, mode=mode)
        payload = dict(result or {})
        traces: list[dict[str, Any]] = []
        if isinstance(turn, dict):
            traces = self._emit_turn_traces(turn)
            if turn.get("undo_id"):
                payload.setdefault("undo_id", turn["undo_id"])
            if turn.get("write_done"):
                payload.setdefault("write_tier", "L1_auto")
                payload.setdefault("diff", turn["write_done"].get("diff") or [])
            payload.setdefault("matched_ids", list(turn.get("matched_ids") or []))
        response = self.router._response(True, text, reply, {
            "handled": True, "mode": mode, **payload},
            request_id=request_id, traces=traces)
        response["session"] = session_id
        response["intent"] = mode
        if isinstance(turn, dict) and turn.get("ddl_list_items"):
            list_msg_id = (str(request_id or "").strip()
                           or str(turn.get("turn_id") or ""))
            bound = assistant_state.save_list_index_map(
                self.router.workspace.root, session_id,
                message_id=list_msg_id, items=turn["ddl_list_items"],
                now=self.router.now_provider())
            response["index_map"] = bound["index_map"]
            response["list_message_id"] = bound["message_id"]
            response["index_expires_at"] = bound["expires_at"]
            response["items_preview"] = bound["items_preview"]
        if debug_trace and traces:
            response["trace"] = traces[-1] if len(traces) == 1 else traces
        return response

    # ------------------------------------------------------------ 只读工具 ----
    def _tool_spec(self, data: dict[str, Any]) -> tuple[str, dict[str, Any]]:
        tool = str(data.get("tool") or "").strip()
        args = data.get("args") if isinstance(data.get("args"), dict) else {}
        return tool, args

    def _handle_tool(self, text: str, session_id: str,
                     data: dict[str, Any], request_id: str) -> dict[str, Any]:
        tool, args = self._tool_spec(data)
        if tool in WRITE_ACTIONS or tool in LIGHT_ACTIONS \
                or self._is_write_plugin(tool, args):
            return self._handle_confirm(text, session_id, data, request_id)
        ok, message, result = self._run_read(tool, args)
        reply = self._summarize(text, tool, ok, message, result)
        return self._finish_chat(text, session_id, reply, request_id,
                                 mode="tool",
                                 result={"tool": tool, "tool_ok": ok})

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
        payload = self._tool_payload(text, tool, ok, message, result)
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
    @staticmethod
    def _stub_turn(text: str, session_id: str) -> dict[str, Any]:
        return {
            "turn_id": tool_trace.new_turn_id(), "entry": "web",
            "user_text": text, "started": time.monotonic(),
            "deadline": time.monotonic() + 75.0,
            "messages": [], "system": "", "seen_ddl_ids": set(),
            "verified_locations": {}, "tools_used": [], "matched_ids": [],
            "trace_calls": [], "last_tool": "", "last_tool_ok": True,
            "write_done": None, "pending_id": "", "undo_id": "",
            "last_course": "", "model_meta": {},
            "session_id": sanitize_session_id(session_id),
            "debug_trace": False,
        }

    def _handle_confirm(self, text: str, session_id: str,
                        data: dict[str, Any], request_id: str, *,
                        turn: dict[str, Any] | None = None) -> dict[str, Any]:
        turn = turn if isinstance(turn, dict) \
            else self._stub_turn(text, session_id)
        tool, args = self._tool_spec(data)
        summary = _clean_text(data.get("summary"), 160)
        if tool == PLUGIN_TOOL:
            name = _clean_text(args.get("name"), 40).lower()
            entry = self.router.registry.gateway_command(name)
            if entry is None:
                return self._finish_chat(
                    text, session_id,
                    f"这个插件指令现在不可用：/{name}", request_id,
                    turn=turn, debug_trace=bool(turn.get("debug_trace")))
            argv = _string_list(args.get("argv"))
            action, action_args = "plugin_command", {"name": name, "argv": argv}
            summary = summary or ("执行插件指令 /%s %s" % (name, " ".join(argv)))
            tier = "L2_confirm"
        elif tool in WRITE_ACTIONS or tool in LIGHT_ACTIONS:
            action, action_args = tool, args
            tier = self.router.classify_write_tier(
                action, args, user_text=text,
                verified_locations=turn.get("verified_locations"))
            if tier == "L1_auto":
                outcome = self.router.run_light_write(
                    action, args, user_text=text,
                    verified_locations=turn.get("verified_locations"))
                if outcome is not None:
                    ok, message, result, error, undo_id = outcome
                    self._record_tool(
                        turn, tool, args, ok, message, result,
                        write_tier="L1_auto", undo_id=undo_id)
                    turn["write_done"] = {
                        "tool": tool, "ok": ok, "undo_id": undo_id,
                        "diff": (result or {}).get("diff") or []}
                    turn["undo_id"] = undo_id or turn.get("undo_id") or ""
                    reply = message if ok else ("执行失败：" + message)
                    return self._finish_chat(
                        text, session_id, reply, request_id, mode="tool",
                        result={"tool": tool, "tool_ok": ok,
                                "write_tier": "L1_auto",
                                "undo_id": undo_id,
                                "diff": (result or {}).get("diff") or []},
                        turn=turn,
                        debug_trace=bool(turn.get("debug_trace")))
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
                request_id, turn=turn,
                debug_trace=bool(turn.get("debug_trace")))
        if not self.config.get("confirm_writes", True):
            ok, message, result, error = self.router._execute(action, action_args)
            reply = ("已执行：" if ok else "执行失败：") + message
            self._record_tool(
                turn, tool, args, ok, message, result or {},
                write_tier=tier, status="ok" if ok else "error")
            return self._finish_chat(
                text, session_id, reply, request_id, mode="confirm",
                result={"tool": tool, "tool_ok": ok, "executed": ok,
                        "write_tier": tier,
                        "diff": (result or {}).get("diff") or [],
                        "error": error or {}},
                turn=turn, debug_trace=bool(turn.get("debug_trace")))
        pending = self.router._create_pending(action, action_args, summary,
                                              session_id)
        turn["pending_id"] = str(pending.get("id") or "")
        self._record_tool(
            turn, tool, args, True, summary, {}, write_tier="L2_confirm",
            status="pending_confirm")
        reply = ("先跟你确认一下：%s\n回复「确认 / 发吧 / 行」在 %d 秒内执行，"
                 "回复「取消」放弃。" % (summary, self.router.confirmation_ttl_sec))
        self.store.append(session_id, text, reply, mode="confirm")
        traces = self._emit_turn_traces(turn)
        response = self.router._response(
            True, text, reply,
            {"handled": True, "mode": "confirm", "intent": action,
             "tool": tool, "tool_ok": True, "write_tier": "L2_confirm",
             "pending": pending.get("id"),
             "matched_ids": list(turn.get("matched_ids") or [])},
            confirm={"id": pending.get("id"), "summary": summary,
                     "expires_at": pending.get("expires_at")},
            request_id=request_id)
        response["session"] = session_id
        if turn.get("debug_trace") and traces:
            response["trace"] = traces[-1] if len(traces) == 1 else traces
        return response
