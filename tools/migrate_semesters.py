#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把旧工作区无损迁移到「顶层学期维度」布局。

默认仅演练（dry-run）；``--apply`` 才会写入。执行顺序：

1. 生成带时间戳的完整备份并做 SHA-256 全量校验；
2. 写入 ``semesters.json``（活跃学期 + 历史学期别名）；
3. 把 ``courses.json`` 中各课程的 ``semester`` 规范为新学期，旧值存入
   ``legacy_semester``；
4. 将 ``courses/<slug>/`` 移动到 ``courses/<semester>/<slug>/``；
5. 对比迁移前后的课程 / 讲次 / 知识砖 / 题库 / 知识点 / DDL 计数，
   并逐文件核对哈希；任何不一致都会以非零退出码报错。

示例：

    python tools/migrate_semesters.py --data-dir ./my-workbench \
        --semester 2026-2027-fall --start-date 2026-09-07
    python tools/migrate_semesters.py --data-dir ./my-workbench \
        --semester 2026-2027-fall --apply
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.common import semesters as semester_registry  # noqa: E402
from src.common.atomic import atomic_write_json  # noqa: E402

SKIP_SUFFIXES = {".lock", ".tmp"}


def _read_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return default


def _show(value: str) -> str:
    try:
        return value.encode("utf-8", "replace").decode("utf-8", "replace")
    except Exception:  # noqa: BLE001
        return value


def _manifest(root: Path) -> dict[str, tuple[int, str]]:
    result: dict[str, tuple[int, str]] = {}
    for path in sorted(root.rglob("*")):
        if not path.is_file() or path.suffix.lower() in SKIP_SUFFIXES:
            continue
        rel = path.relative_to(root).as_posix()
        result[rel] = (path.stat().st_size,
                       hashlib.sha256(path.read_bytes()).hexdigest())
    return result


def _course_stats(data_dir: Path, semester_id: str) -> dict[str, int]:
    from src.common.workspace import Workspace  # 延迟导入，避免无谓副作用

    workspace = Workspace.open(data_dir, semester=semester_id)
    stats = {"courses": 0, "sessions": 0, "bricks": 0, "questions": 0,
             "kps": 0, "files": 0}
    for binding in workspace.all_courses:
        stats["courses"] += 1
        paths = workspace.paths(binding.course_slug)
        sessions = _read_json(paths["sessions_index"], {})
        stats["sessions"] += len(sessions.get("sessions") or [])
        index = _read_json(paths["bricks_index"], {})
        counts = index.get("counts") if isinstance(index, dict) else {}
        stats["bricks"] += int((counts or {}).get("bricks") or 0)
        bank = _read_json(paths["question_bank"], {})
        stats["questions"] += len(bank.get("questions") or [])
        kp = _read_json(paths["kp_sources"], {})
        stats["kps"] += len(kp.get("by_kp_id") or {})
        for path in paths["course_meta"].parent.rglob("*"):
            if path.is_file() and path.suffix.lower() not in SKIP_SUFFIXES:
                stats["files"] += 1
    ddls = _read_json(data_dir / "ddls.json", [])
    if isinstance(ddls, dict):
        ddls = ddls.get("items") or []
    stats["ddls"] = len(ddls) if isinstance(ddls, list) else 0
    return stats


def _backup(data_dir: Path, target: Path) -> dict[str, int]:
    if target.exists():
        raise SystemExit(f"备份目录已存在，拒绝覆盖：{target}")
    shutil.copytree(data_dir, target)
    src = _manifest(data_dir)
    dst = _manifest(target)
    if src != dst:
        raise SystemExit("备份校验失败：源目录与备份哈希不一致。")
    return {"files": len(src),
            "bytes": sum(item[0] for item in src.values())}


def migrate(data_dir: Path, *, semester_id: str, display_name: str,
            start_date: str, apply: bool, backup_dir: Path | None
            ) -> dict[str, Any]:
    semester_id = semester_registry.normalize_id(semester_id)
    start_date = semester_registry.normalize_date(start_date)
    courses_path = data_dir / "courses.json"
    if not courses_path.is_file():
        raise SystemExit(f"找不到 {courses_path}；请确认 --data-dir。")
    payload = _read_json(courses_path, {})
    entries = [item for item in (payload.get("courses") or [])
               if isinstance(item, dict)] if isinstance(payload, dict) else []
    if not entries:
        raise SystemExit("courses.json 中没有课程，无需迁移。")

    plan = []
    aliases: list[str] = []
    for entry in entries:
        slug = str(entry.get("course_slug") or "").strip()
        if not slug:
            continue
        old = semester_registry.normalize_id_safe(entry.get("semester"))
        if old and old != semester_id and old not in aliases:
            aliases.append(old)
        legacy = data_dir / "courses" / slug
        bucket = data_dir / "courses" / semester_id / slug
        plan.append({
            "slug": slug,
            "old_semester": old,
            "legacy": legacy,
            "bucket": bucket,
            "move": legacy.is_dir() and not bucket.is_dir(),
        })
    conflicts = [row["slug"] for row in plan
                 if row["legacy"].is_dir() and row["bucket"].is_dir()]
    if conflicts:
        raise SystemExit(
            "目标目录已存在，拒绝自动合并：" + "、".join(conflicts))

    before = _course_stats(data_dir, semester_id)
    backup_info = {"files": 0, "bytes": 0, "path": ""}
    if apply:
        target = backup_dir or data_dir.parent / (
            f"{data_dir.name}_backup_{datetime.now():%Y%m%d_%H%M%S}")
        backup_info = _backup(data_dir, target)
        backup_info["path"] = str(target)

        # 先登记学期与课程路由，再移动目录；中途失败时仍可按旧路径兜底读取。
        registry = semester_registry.load_registry(data_dir, entries)
        entry, _created = semester_registry.ensure_semester(
            registry, semester_id, display_name=display_name,
            start_date=start_date, aliases=aliases)
        semester_registry.update_semester(
            registry, entry["id"], display_name=display_name,
            start_date=start_date or None, aliases=aliases)
        registry["semesters"] = [
            item for item in registry["semesters"]
            if item["id"] == entry["id"] or item["id"] not in aliases]
        semester_registry.set_active(registry, semester_id)
        semester_registry.save_registry(data_dir, registry)

        for row in plan:
            if not row["move"]:
                continue
            row["bucket"].parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(row["legacy"]), str(row["bucket"]))

        for entry_raw in entries:
            slug = str(entry_raw.get("course_slug") or "").strip()
            old = semester_registry.normalize_id_safe(
                entry_raw.get("semester"))
            if old and old != semester_id:
                entry_raw.setdefault("legacy_semester", old)
            entry_raw["semester"] = semester_id
        payload["courses"] = entries
        payload["updated_at"] = datetime.now().astimezone().isoformat(
            timespec="seconds")
        atomic_write_json(courses_path, payload)

    after = _course_stats(data_dir, semester_id)
    checks: list[str] = []
    ok = True
    for key in ("courses", "sessions", "bricks", "questions", "kps", "ddls",
                "files"):
        if before.get(key) != after.get(key):
            ok = False
            checks.append(f"{key}: {before.get(key)} -> {after.get(key)}")
    if apply and backup_info["files"]:
        # 逐文件核对：源备份中的课程文件必须在新布局下哈希一致。
        src_manifest = _manifest(Path(backup_info["path"]))
        dst_manifest = _manifest(data_dir)
        missing = []
        for rel, meta in src_manifest.items():
            if rel in ("courses.json", "semesters.json") or \
                    rel.startswith("state/"):
                continue
            new_rel = rel
            if rel.startswith("courses/"):
                parts = rel.split("/", 2)
                if len(parts) == 3 and parts[1] not in (semester_id,) and \
                        (data_dir / "courses" / semester_id / parts[1]).is_dir():
                    new_rel = f"courses/{semester_id}/{parts[1]}/{parts[2]}"
            if dst_manifest.get(new_rel) != meta:
                missing.append(rel)
            if len(missing) >= 5:
                break
        if missing:
            ok = False
            checks.append("文件哈希不一致：" + "、".join(missing))
    return {
        "ok": ok,
        "applied": apply,
        "data_dir": str(data_dir),
        "semester": semester_id,
        "aliases": aliases,
        "start_date": start_date,
        "backup": backup_info,
        "before": before,
        "after": after,
        "moves": [{"slug": row["slug"], "from": str(row["legacy"]),
                   "to": str(row["bucket"]), "moved": row["move"]}
                  for row in plan],
        "mismatches": checks,
        "note": "dry-run；加 --apply 才会写入与移动。" if not apply else "",
    }


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:  # noqa: BLE001
                pass
    parser = argparse.ArgumentParser(
        prog="tools/migrate_semesters.py",
        description="把工作区迁移到 courses/<semester>/<course_slug> 布局")
    parser.add_argument("--data-dir", required=True)
    parser.add_argument("--semester", default="2026-2027-fall")
    parser.add_argument("--display-name", default="")
    parser.add_argument("--start-date", default="",
                        help="可选；YYYY-MM-DD，用于计算教学周")
    parser.add_argument("--apply", action="store_true",
                        help="实际写入与移动目录（默认 dry-run）")
    parser.add_argument("--backup-dir", default="",
                        help="自定义备份目录（默认 <data_dir>_backup_<ts>）")
    args = parser.parse_args(argv)
    data_dir = Path(args.data_dir).expanduser().resolve()
    backup_dir = Path(args.backup_dir).expanduser().resolve() \
        if args.backup_dir else None
    result = migrate(
        data_dir, semester_id=args.semester,
        display_name=args.display_name or args.semester,
        start_date=args.start_date, apply=bool(args.apply),
        backup_dir=backup_dir)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["ok"] else 2


if __name__ == "__main__":
    sys.exit(main())
