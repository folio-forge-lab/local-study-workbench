#!/usr/bin/env python3
# -*- coding: utf-8 -*-
r"""local-study-workbench 公开仓库隐私门禁。

用法：
    python tools/check_privacy.py             # 扫描仓库内全部公开文件
    python tools/check_privacy.py --list      # 只看检查项（值一律打码）
    python tools/check_privacy.py <路径>...   # 只扫指定文件 / 目录

规则文件默认读取仓库上级目录的 .secrets/privacy_patterns.txt，
可用 --rules 或环境变量 LOCAL_STUDY_PRIVACY_RULES 覆盖。
本仓库内置的 tools/privacy_patterns.ci.txt 始终叠加生效（用于声明
KaTeX 等已人工确认的二进制资产），两份文件按并集合并。
规则文件每行一条：

    # 注释
    literal|<字面量>        纯文本匹配，忽略大小写
    regex|<正则>            正则，区分大小写
    regex_i|<正则>          正则，忽略大小写
    allow_binary|<glob>     人工确认过的二进制文件（仓库相对路径）
    allow_text|<glob>       人工确认过的 vendored 文本资产：仅豁免外部规则，
                            内置通用检查（令牌/证件号/邮箱等）仍然生效

扫描范围：
    * 仓库内：git ls-files --cached --others --exclude-standard
      （自动尊重 .gitignore，忽略 inbox/work/output/state 等私有目录）；
    * 非 git 环境：目录遍历，跳过运行期与缓存目录；
    * 显式传入的路径优先，不受上述过滤影响。

退出码：0 干净 / 1 有命中 / 2 规则文件缺失或格式错误。

设计取舍：
    * 命中时只打印「类别 + 打码片段 + 行号」，绝不全量回显匹配内容，
      否则检查器自己就成了泄露渠道；
    * 规则文件位于仓库之外，真实姓名 / 学号 / 机构缩写 / 本机路径只写在
      外部文件里，公开仓库源码不携带任何真值；
    * 二进制文件默认报「需人工确认」，确认为安全后在规则文件中用
      allow_binary 显式登记并写明理由。
"""
from __future__ import annotations

import argparse
import fnmatch
import os
import re
import string
import subprocess
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
if str(BASE) not in sys.path:
    sys.path.insert(0, str(BASE))
from src.common.subprocess_utils import silent_subprocess_kwargs  # noqa: E402

# 本机私有规则优先；不存在时回退到仓库内置 CI 规则，保证公开环境开箱可用。
DEFAULT_RULES = Path(os.environ.get(
    "LOCAL_STUDY_PRIVACY_RULES")
    or (BASE.parent / ".secrets" / "privacy_patterns.txt"))
FALLBACK_RULES = BASE / "tools" / "privacy_patterns.ci.txt"

MAX_FILE_BYTES = 8 * 1024 * 1024
MAX_FINDINGS = 300

# 非 git 遍历与显式目录扫描时跳过的目录（私有/运行期目录）。
SKIP_DIRS = {
    ".git", "__pycache__", ".venv", ".venv_video", "venv", ".qoder",
    ".qoder_profiles", ".secrets", "node_modules",
    "work", "output", "state", "logs", "tmp", "cache", "_probe", "inbox",
}

# 内置兜底规则：形态上就不该出现在公开仓库的通用敏感信息。
# 与个人强相关的真值（姓名、学号、机构缩写、本机路径）只写在外部规则文件。
BUILTIN_PATTERNS = [
    ("本机用户目录", re.compile(r"[A-Za-z]:\\\\?Users\\\\?[^\\\s\"'<>|]+", re.I)),
    ("POSIX 用户目录", re.compile(r"/(?:home|Users)/[A-Za-z0-9._-]+")),
    ("访问令牌形态", re.compile(
        r"\b(?:gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{20,}|AKIA[0-9A-Z]{16})\b")),
    ("身份证号形态", re.compile(r"(?<!\d)\d{17}[\dXx](?!\d)")),
    ("邮箱地址", re.compile(r"[A-Za-z0-9._%+-]+@([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+)")),
]

# 邮箱类只报「个人地址」；示例域名与服务域名不算泄露。
EMAIL_ALLOWED_DOMAINS = {
    "example.com", "example.org", "example.net", "example.invalid",
    "localhost", "github.com",
    # 本仓库生成的日历 UID / 机器人身份等固定虚构域名
    "folioforge.local", "local-study-workbench.invalid",
}

# 版本号形态（如 pkg@1.2.3）不是邮箱：域名末段必须包含字母。
EMAIL_DOMAIN_RE = re.compile(
    r"^(?:[A-Za-z0-9-]+\.)*[A-Za-z-]*[A-Za-z][A-Za-z0-9-]*$")

# 64 位十六进制摘要内的连续数字段（如 sha256 随机片段）不是学号；
# 完整落在 32+ 位十六进制串内的正则命中按防误报跳过。
HEX_RUN_RE = re.compile(r"[0-9A-Fa-f]{32,}")
_HEX_CHARS = set(string.hexdigits)


def _inside_hex_digest(line: str, start: int, end: int) -> bool:
    if start >= end or any(ch not in _HEX_CHARS for ch in line[start:end]):
        return False
    for run in HEX_RUN_RE.finditer(line):
        if run.start() <= start and end <= run.end():
            return True
    return False


def mask(value: str) -> str:
    """打码：只留头 2 与尾 2 个字符，长度不精确暴露。"""
    v = str(value)
    if len(v) <= 4:
        return "*" * len(v)
    return "%s…%s(%d)" % (v[:2], v[-2:], len(v))


class Rules:
    def __init__(self) -> None:
        self.literals: list[str] = []
        self.regexes: list[tuple[str, re.Pattern[str]]] = []
        self.allow_binary: list[str] = []
        self.allow_text: list[str] = []


def load_rules(path: Path) -> Rules:
    return load_rules_merged([path])


def load_rules_merged(paths: list[Path]) -> Rules:
    """解析并合并多个规则文件：仓库内置规则 + 本机私有规则的并集。"""
    rules = Rules()
    for path in paths:
        _parse_rules_file(rules, path)
    if not rules.literals and not rules.regexes and not rules.allow_binary \
            and not rules.allow_text:
        print("!! 规则文件为空：%s（至少要有一条 literal / regex）" %
              ", ".join(str(path) for path in paths))
        raise SystemExit(2)
    return rules


def _parse_rules_file(rules: Rules, path: Path) -> None:
    errors: list[str] = []
    try:
        text = path.read_text(encoding="utf-8-sig")
    except OSError as exc:
        raise SystemExit(
            "!! 无法读取隐私规则文件：%s\n    原因：%s\n"
            "    请复制 tools/privacy_patterns.example.txt 到该路径并按本机情况填写，\n"
            "    或用 --rules / LOCAL_STUDY_PRIVACY_RULES 指向已有规则文件。" %
            (path, exc))
    for lineno, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if "|" not in line:
            errors.append("L%d：缺少 '|' 分隔符" % lineno)
            continue
        kind, payload = (part.strip() for part in line.split("|", 1))
        kind = kind.lower()
        if not payload:
            errors.append("L%d：内容为空" % lineno)
        elif kind == "literal":
            if len(payload) < 2:
                errors.append("L%d：literal 至少 2 个字符，避免大量误报" % lineno)
            else:
                rules.literals.append(payload)
        elif kind in ("regex", "regex_i"):
            flags = re.I if kind == "regex_i" else 0
            try:
                rules.regexes.append(("外部正则", re.compile(payload, flags)))
            except re.error as exc:
                errors.append("L%d：正则编译失败（%s）" % (lineno, exc))
        elif kind == "allow_binary":
            rules.allow_binary.append(payload)
        elif kind == "allow_text":
            rules.allow_text.append(payload)
        else:
            errors.append("L%d：未知类型 %r" % (lineno, kind))
    if errors:
        print("!! 规则文件格式错误：%s" % path)
        for item in errors:
            print("    " + item)
        raise SystemExit(2)


def git_public_files() -> list[str] | None:
    """用 git 枚举公开文件：已跟踪 + 未跟踪但未被忽略。"""
    try:
        cp = subprocess.run(
            ["git", "-C", str(BASE), "ls-files", "-z", "--cached",
             "--others", "--exclude-standard"],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=60,
            **silent_subprocess_kwargs())
    except (OSError, subprocess.TimeoutExpired):
        return None
    if cp.returncode != 0:
        return None
    names = [n for n in cp.stdout.decode("utf-8", "replace").split("\0") if n]
    return names or None


def walk_files(root: Path) -> list[str]:
    out: list[str] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
        for name in sorted(filenames):
            rel = os.path.relpath(os.path.join(dirpath, name), BASE)
            out.append(rel.replace(os.sep, "/"))
    return out


def resolve_targets(args: list[str]) -> list[str]:
    if args:
        picked: list[str] = []
        for raw in args:
            path = (BASE / raw).resolve() if not os.path.isabs(raw) else Path(raw).resolve()
            try:
                path.relative_to(BASE.resolve())
            except ValueError:
                raise SystemExit("!! 只允许扫描仓库内的路径：%s" % raw)
            if path.is_dir():
                picked.extend(walk_files(path))
            elif path.is_file():
                picked.append(path.relative_to(BASE.resolve()).as_posix())
            else:
                print("!! 目标不存在：%s" % raw)
        return picked
    found = git_public_files()
    if found is None:
        found = walk_files(BASE)
    return found


def read_text(path: Path) -> str | None:
    """容忍 UTF-16 BOM / UTF-8 BOM / GB18030；二进制返回 None。"""
    raw = path.read_bytes()
    if raw.startswith(b"\xff\xfe") or raw.startswith(b"\xfe\xff"):
        try:
            return raw.decode("utf-16")
        except UnicodeDecodeError:
            return None
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw.decode("utf-8-sig", errors="replace")
    if b"\x00" in raw[:8192]:
        return None
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        try:
            return raw.decode("gb18030")
        except UnicodeDecodeError:
            return raw.decode("utf-8", errors="replace")


def scan_text(text: str, rules: Rules, *,
              check_external: bool = True) -> list[tuple[str, str, int, str]]:
    """返回 [(类别, 打码片段, 行号, 来源)]。"""
    findings: list[tuple[str, str, int, str]] = []
    lines = text.splitlines()
    lower_text = "\n".join(lines).lower()

    if check_external:
        for value in rules.literals:
            if value.lower() not in lower_text:
                continue
            for lineno, line in enumerate(lines, 1):
                if value.lower() in line.lower():
                    findings.append(("外部字面量", mask(value), lineno, "literal"))
                    break

    patterns = (list(rules.regexes) if check_external else []) + BUILTIN_PATTERNS
    for label, pattern in patterns:
        per_pattern = 0
        for lineno, line in enumerate(lines, 1):
            if per_pattern >= 5:
                break
            for match in pattern.finditer(line):
                matched = match.group(0)
                if label == "邮箱地址":
                    domain = (match.group(1) or "").lower()
                    if domain in EMAIL_ALLOWED_DOMAINS or \
                            not EMAIL_DOMAIN_RE.match(domain):
                        continue
                if _inside_hex_digest(line, match.start(), match.end()):
                    continue
                findings.append((label, mask(matched), lineno, "regex"))
                per_pattern += 1
                if per_pattern >= 5:
                    break
    return findings


def scan_file(rel: str, rules: Rules) -> list[tuple[str, str, int, str]]:
    path = BASE / rel
    try:
        size = path.stat().st_size
    except OSError as exc:
        return [("<读取失败>", "%s(%s)" % (type(exc).__name__, exc.errno), 0, "io")]
    if size > MAX_FILE_BYTES:
        return [("文件过大未扫描", mask(rel), 0, "%d bytes" % size)]
    try:
        text = read_text(path)
    except OSError as exc:
        return [("<读取失败>", type(exc).__name__, 0, "io")]
    if text is None:
        if any(fnmatch.fnmatch(rel, pat) for pat in rules.allow_binary):
            return []
        return [("二进制文件需人工确认", mask(rel), 0, "binary")]
    check_external = not any(fnmatch.fnmatch(rel, pat)
                             for pat in rules.allow_text)
    return scan_text(text, rules, check_external=check_external)


def list_rules(rules_paths: list[Path], rules: Rules) -> int:
    print("规则文件：")
    for path in rules_paths:
        print("  %s" % path)
    print("外部字面量（值已打码）：")
    if not rules.literals:
        print("  （无）")
    for value in rules.literals:
        print("  %s" % mask(value))
    print("外部正则：%d 条（内容不回显）" % len(rules.regexes))
    print("人工确认的二进制：%d 条" % len(rules.allow_binary))
    print("人工确认的 vendored 文本：%d 条" % len(rules.allow_text))
    print("内置兜底规则：")
    for label, _ in BUILTIN_PATTERNS:
        print("  %s" % label)
    return 0


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:  # noqa: BLE001
                pass

    ap = argparse.ArgumentParser(description="公开仓库隐私门禁")
    ap.add_argument("targets", nargs="*", help="只扫描指定文件/目录（默认扫描整个仓库）")
    ap.add_argument("--rules", default=str(DEFAULT_RULES), help="外部私有规则文件路径")
    ap.add_argument("--list", action="store_true", help="只列出检查项，不扫文件")
    args = ap.parse_args(argv)

    requested = Path(args.rules).expanduser()
    rule_paths: list[Path] = []
    if FALLBACK_RULES.is_file() and FALLBACK_RULES != requested:
        rule_paths.append(FALLBACK_RULES)
    if requested.is_file():
        rule_paths.append(requested)
    elif requested == DEFAULT_RULES and rule_paths:
        print("!! 未找到本机私有规则 %s" % requested)
        print("   仅使用仓库内置规则：%s" % FALLBACK_RULES)
    else:
        print("!! 规则文件不存在：%s" % requested)
        print("   请复制 tools/privacy_patterns.example.txt 到该路径并按本机情况填写。")
        return 2
    if not rule_paths:
        print("!! 没有可用的规则文件。")
        return 2
    rules = load_rules_merged(rule_paths)

    if args.list:
        return list_rules(rule_paths, rules)

    targets = resolve_targets(args.targets)
    if not targets:
        print("!! 没有找到可扫描的文件。")
        return 2

    total = 0
    dirty_files = 0
    truncated = False
    for rel in targets:
        if total >= MAX_FINDINGS:
            truncated = True
            break
        findings = scan_file(rel, rules)
        if not findings:
            continue
        dirty_files += 1
        print("✘ %s —— %d 处命中，禁止对外：" % (rel, len(findings)))
        for label, masked, lineno, how in findings:
            print("    L%-5d %-18s %s  [%s]" % (lineno, label, masked, how))
            total += 1
            if total >= MAX_FINDINGS:
                truncated = True
                break

    print()
    if total == 0:
        print("结论：扫描 %d 个文件，0 处命中，可以提交或发布。" % len(targets))
        return 0
    print("结论：扫描 %d 个文件，%d 个文件共 %d 处命中%s。请先清除再提交。" % (
        len(targets), dirty_files, total, "（已截断）" if truncated else ""))
    return 1


if __name__ == "__main__":
    sys.exit(main())
