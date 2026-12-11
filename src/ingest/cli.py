# -*- coding: utf-8 -*-
"""命令行入口：python -m src.ingest <init-course|import-questions> ..."""
from __future__ import annotations

import argparse
import json
import sys

from ..common.workspace import WorkspaceError
from ..contracts.models import ContractError, UpstreamSource
from . import IngestError, import_questions, init_course


def _parse_source_spec(raw: str) -> UpstreamSource:
    pairs: dict[str, str] = {}
    for part in str(raw).split(";"):
        chunk = part.strip()
        if not chunk:
            continue
        if "=" not in chunk:
            raise IngestError(
                f"--source 需要 key=value 形式（以 ; 分隔）：{raw!r}")
        key, value = chunk.split("=", 1)
        pairs[key.strip().lower()] = value.strip()
    return UpstreamSource.from_dict(pairs)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m src.ingest",
        description="复习工作台资料入库管线")
    sub = parser.add_subparsers(dest="command", required=True)

    init_parser = sub.add_parser(
        "init-course",
        help="初始化 <data_dir>/courses/<course_slug>/ 标准布局并注册课程绑定")
    init_parser.add_argument("--data-dir", default=None,
                             help="工作区根目录（默认读 STUDY_WORKBENCH_DATA_DIR 或 ./data）")
    init_parser.add_argument("--slug", required=True, help="课程目录标识，如 calculus-1")
    init_parser.add_argument("--name", required=True, help="课程显示名（虚构名即可）")
    init_parser.add_argument("--domain", default="", help="学科域，如 math / cs")
    init_parser.add_argument("--prefix", default="", help="默认笔记前缀（缺省为 slug 大写）")
    init_parser.add_argument("--semester", default="", help="学期标识，如 2026-fall")
    init_parser.add_argument(
        "--source", action="append", default=[], dest="sources",
        help="上游讲义源：source_id=..;kind=lecture|recitation;"
             "layout=core_output|flat_dir;root=..;prefix=..（可重复）")
    init_parser.add_argument("--textbook-title", default="", help="教材标题（虚构）")
    init_parser.add_argument("--textbook-page-offset", type=int, default=0,
                             help="印刷页码 = PDF 物理页码 + offset")
    init_parser.add_argument("--exam-date", default="", help="考试日期 YYYY-MM-DD")
    init_parser.add_argument("--force", action="store_true",
                             help="覆盖 course_meta / kp_sources 骨架（保留 by_kp_id）")
    init_parser.add_argument("--json", action="store_true", help="以 JSON 输出结果")

    import_parser = sub.add_parser(
        "import-questions",
        help="导入 Markdown / JSON 题集并重建 FTS5 索引")
    import_parser.add_argument("--data-dir", default=None)
    import_parser.add_argument("--course", required=True, help="已注册的 course_slug")
    import_parser.add_argument("--input", action="append", default=[], dest="inputs",
                               required=True, help="题集文件（.md/.txt/.json，可重复）")
    import_parser.add_argument("--replace", action="store_true",
                               help="question_id 冲突时覆盖旧题")
    import_parser.add_argument("--json", action="store_true", help="以 JSON 输出结果")
    return parser


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:  # noqa: BLE001
                pass
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "init-course":
            result = init_course(
                data_dir=args.data_dir,
                slug=args.slug,
                name=args.name,
                domain=args.domain,
                prefix=args.prefix,
                semester=args.semester,
                sources=[_parse_source_spec(spec) for spec in args.sources],
                textbook_title=args.textbook_title,
                textbook_page_offset=args.textbook_page_offset,
                exam_date=args.exam_date,
                force=args.force,
            )
        else:
            result = import_questions(
                data_dir=args.data_dir,
                course=args.course,
                inputs=args.inputs,
                replace=args.replace,
            )
    except (WorkspaceError, ContractError, IngestError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2

    if getattr(args, "json", False):
        print(json.dumps(result, ensure_ascii=False, indent=2))
    elif args.command == "init-course":
        print(f"✔ 课程已初始化：{result['course_slug']}")
        print(f"  数据目录：{result['data_dir']}")
        print(f"  课程目录：{result['course_dir']}")
        print(f"  上游源：{len(result['sources'])} 个")
        print(f"  sessions_index：{result['sessions_total']} 讲"
              f"（{result['sessions_index']}）")
        for warning in result["warnings"]:
            print(f"  ! {warning}")
    else:
        print(f"✔ 题库已更新：{result['course_slug']}")
        print(f"  导入 {result['imported']} 题 / 跳过 {result['skipped']} 题 / "
              f"现有 {result['bank_count']} 题")
        print(f"  FTS5：{result['fts']['indexed']} 条（tokenizer="
              f"{result['fts']['tokenizer']}）")
        for warning in result["warnings"]:
            print(f"  ! {warning}")
    return 0
