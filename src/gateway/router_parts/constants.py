# -*- coding: utf-8 -*-
"""指令路由常量、帮手文案与通用纯辅助函数。"""
from __future__ import annotations

import json
import re
import shlex
import threading
from datetime import datetime
from pathlib import Path
from typing import Any

CONFIRM_WORDS = {"确认", "确定", "confirm", "yes", "y", "是", "好", "ok",
                 "发吧", "发", "行", "可以", "执行"}
MAIL_CONFIRM_WORDS = CONFIRM_WORDS | {"发送"}
STRICT_CONFIRM_WORDS = {"确认", "确定", "confirm"}
CANCEL_WORDS = {"取消", "放弃", "cancel", "no", "n", "不", "算了", "不用了"}
STRICT_CANCEL_WORDS = {"取消", "放弃", "cancel"}
UNDO_WORDS = {"撤回", "undone", "undo", "撤销", "回滚"}
WRITE_ACTIONS = {"ddl_add", "ddl_update", "ddl_complete", "ddl_delete",
                 "ddl_confirm_pending", "ddl_ignore_pending",
                 "brick_mark", "queue_notify", "plugin_command",
                 "timetable_add", "timetable_update", "timetable_delete",
                 "course_archive", "course_restore",
                 "course_complete", "course_reactivate", "course_evergreen",
                 "exam_archive", "exam_reactivate",
                 "memory_add", "memory_delete", "memory_note_add", "undo_last"}
LIGHT_WRITE_FIELDS = {"title", "location", "note", "notes"}
# ignored 与 dropped 同属终态；pending_confirm 默认保留在列表里（前端收件箱渲染）。
DDL_HIDDEN_BY_DEFAULT = {"dropped", "cancelled", "archived", "deleted", "ignored"}
# 同会话 in-flight 去重：重复到达的完全相同自然语言消息直接返回提示，
# 避免原请求仍在处理时排队再执行多遍（HTTP 重试 / 连点 / 多端重复提交）。
_INFLIGHT_LOCK = threading.Lock()
_INFLIGHT_NATURAL: dict[tuple, float] = {}
INFLIGHT_MAX_AGE_SEC = 180.0
_EXACT_ID_QUERY_RE = re.compile(
    r"^\s*(?:查(?:一下|看|询)?|看(?:一下|看)?|查看|查询)?\s*[#＃]\s*(\d+)\s*"
    r"(?:这条|那条|的详情|详情)?\s*$")
_STUDENT_ROOM_FAST_RE = re.compile(
    r"^\s*(?:请)?按学号\s*(?:填写|填|查询|查|核对|解析|更新|改)(?:一下)?\s*"
    r"(?:[#＃]\s*(\d+)\s*(?:这?条|那?条)?\s*(?:的)?\s*(?:考场|地点)"
    r"|(?:考场|地点)\s*[#＃]\s*(\d+))\s*[。.!！?？]?\s*$")
_MULTI_INDEX_AMBIGUOUS_RE = re.compile(
    r"(?:^|\s)(?:第?\s*\d{1,2}\s*(?:和|与|、|,|，)\s*第?\s*\d{1,2}\s*(?:条|个|项)?"
    r"|前[两二三四五1-9][条个项]|这[两三几][条个项]).*(?:完成|删除|删掉|删|推迟|延后|延期|改到)"
)
_INDEX_CMD_RE = re.compile(
    r"^\s*(?:把|将)?\s*(?:第\s*)?(\d{1,2})\s*(?:条|个|项|号)?\s*"
    r"(完成|标记完成|已交|做完|done|删掉|删除|移除|del|delete|"
    r"转通知|转为通知|设为通知|改成通知|"
    r"(?:\+|推迟|延后|延期|改到|改为).+?)\s*[。.!！]?\s*$", re.I
)
TIMETABLE_ACTIONS = {"timetable_add", "timetable_update", "timetable_delete"}
READ_ACTIONS = {"status", "today", "timetable", "brick_search",
                "brick_detail", "ddl_list", "ddl_get", "exam_list",
                "resolve_exam_room", "memory_list",
                "mock_paper", "mock_hint", "help"}
ALL_ACTIONS = WRITE_ACTIONS | READ_ACTIONS
STUDY_ACTIONS = {"brick_search", "brick_detail", "brick_mark",
                 "mock_paper", "mock_hint"}

BASE_HELP_TEXT = """FolioForge 指令帮助
/status                         工作区总览
/today                          今日待办 + 24h 内 DDL
/ddl [list] [pending|overdue|24h|7d|all]  DDL 列表
/ddl add <空间> <截止> <标题…>    新增 DDL
/ddl update <id> 字段=值 …        更新 DDL
/ddl done <id>                   标记完成
/ddl delete <id>                 删除 DDL
/archive <课程>                  标记已考完/软归档课程空间（可撤销）
/reactivate <课程>               重新激活课程复习
/evergreen <课程> [on|off]       设置/取消常青参考标签
/undo                            撤销最近一次助手修改（含课程归档/常青）
/reset                          清空当前会话的多轮对话上下文
/help                           显示本帮助"""

HELP_TEXT = """FolioForge 指令帮助
/status                         工作区总览
/today                          今日冲刺拆包 + 24h DDL
/brick <关键词或 brick_id>       检索砖块
/brick <brick_id> red|yellow|green  标记掌握度
/brick mark <课程> <brick_id> <评级>  显式标记
/mock <课程> [题量]              生成笔试练习卷
/mock oj <课程> [题量]           生成 OJ 限时练习卷
/mock hint <课程> <题目ID> [1-3] 展开渐进提示
/ddl [list] [pending|overdue|24h|7d|all]  DDL 列表
/ddl add <课程> <截止> <标题…>    新增 DDL
/ddl update <id> 字段=值 …        更新 DDL
/ddl done <id>                   标记完成
/ddl delete <id>                 删除 DDL
/archive <课程>                  标记已考完/软归档课程空间（可撤销）
/reactivate <课程>               重新激活课程复习
/evergreen <课程> [on|off]       设置/取消常青参考标签
/undo                            撤销最近一次助手修改（含课程归档/常青）
/reset                          清空当前会话的多轮对话上下文
/help                           显示本帮助"""

PLUGIN_DISABLED_MESSAGE = (
    "学习插件（Study Pack）未启用：请在 Web 右上角「插件中心」启用后重试。")


def _help_text(study_enabled: bool) -> str:
    return HELP_TEXT if study_enabled else BASE_HELP_TEXT

NL_SYSTEM = (
    "你是 FolioForge 本地复习工作台的指令解析器。只输出 JSON："
    "{\"action\":\"...\",\"args\":{...},\"reply\":\"一句话确认\"}。"
    "可用 action：status, today, brick_search, brick_detail, brick_mark, "
    "ddl_list, ddl_add, ddl_update, ddl_complete, ddl_delete, mock_paper, "
    "mock_hint, queue_notify, course_complete, course_reactivate, "
    "course_evergreen, undo_last, help, none。"
    "把课程标记已考完/归档用 course_complete{args:{course}}；重新激活复习用 "
    "course_reactivate{args:{course}}；设置/取消常青参考用 course_evergreen"
    "{args:{course, evergreen?:bool}}；course 可用课程 slug 或名称。"
    "写入类动作必须给出完整 args；不确定时 action=none。不要输出其他文字。")


class GatewayError(RuntimeError):
    pass


def _now_default() -> datetime:
    return datetime.now()


def _norm_word(text: str) -> str:
    return re.sub(r"[\s。！!，,.]", "", str(text or "")).casefold()


def _split_args(text: str) -> list[str]:
    try:
        return shlex.split(text, posix=True)
    except ValueError:
        return text.split()


def _read_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return default
