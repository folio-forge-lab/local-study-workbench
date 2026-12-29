# -*- coding: utf-8 -*-
"""统一离线 HTML + KaTeX 打印与 PDF 编译管线。

特性：
1. 零外网请求：全部样式/脚本/字体仅引用本机 ``src/web/assets/katex/``。
2. XSS 防护：所有用户文本先做 HTML 转义，再还原受控代码围栏、行内代码与 KaTeX 节点。
3. 货币符号保护：同一行如 ``"$10 至 $20"`` 不会被误判为数学公式。
4. PDF 降级链：``xelatex`` -> ``browser_katex`` (Edge/Chrome headless) -> ``reportlab`` -> ``none``。
"""
from __future__ import annotations

import functools
import html
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from src.common.subprocess_utils import silent_subprocess_kwargs

_FENCE_RE = re.compile(r"(?m)^```([^\n`]*)\n([\s\S]*?)^```[ \t]*$")
_INLINE_CODE_RE = re.compile(r"(`+)([^`\n]+?)\1")
_DISPLAY_DOLLAR_RE = re.compile(r"\$\$([\s\S]+?)\$\$")
_DISPLAY_BRACKET_RE = re.compile(r"\\\[([\s\S]+?)\\\]")
_INLINE_PAREN_RE = re.compile(r"\\\((.+?)\\\)", re.S)
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
_MATH_HINT_RE = re.compile(r"[\\^_{}=+\-*/()<>]")


def katex_asset_dir() -> Path:
    """定位仓内打包的本地 KaTeX 静态目录（零外网 CDN）。"""
    import src

    return Path(src.__file__).resolve().parent / "web" / "assets" / "katex"


@functools.lru_cache(maxsize=1)
def _has_cjk_system_font() -> bool:
    """检查运行环境是否具备可渲染简体中文的系统字体，防止无头浏览器打出空白豆腐块。"""
    if os.name == "nt" or sys.platform == "darwin":
        return True
    fc_list = shutil.which("fc-list")
    if fc_list:
        try:
            proc = subprocess.run(
                [fc_list, ":lang=zh", "family"],
                capture_output=True, text=True, timeout=5,
            )
            if proc.returncode == 0:
                return bool(proc.stdout.strip())
        except (OSError, subprocess.SubprocessError):
            pass
    cjk_markers = ("cjk", "wqy", "zenhei", "sourcehan", "notosanssc",
                   "notoserifsc", "uming", "ukai", "simsun", "simhei",
                   "yahei", "pingfang", "hiragino")
    for root in (Path("/usr/share/fonts"), Path("/usr/local/share/fonts"),
                 Path.home() / ".local" / "share" / "fonts"):
        if not root.is_dir():
            continue
        try:
            for item in root.rglob("*"):
                if item.suffix.lower() in (".ttf", ".otf", ".ttc", ".otc"):
                    name = item.name.lower()
                    if any(tok in name for tok in cjk_markers):
                        return True
        except OSError:
            continue
    return False


def find_browser_pdf_binary(*, require_cjk: bool = True) -> str | None:
    """探测本机可用于无头打印 PDF 的 Edge / Chrome 路径。"""
    if require_cjk and not _has_cjk_system_font():
        return None
    for name in ("msedge", "chrome", "chromium", "google-chrome",
                 "chromium-browser"):
        hit = shutil.which(name)
        if hit:
            return hit
    candidates: list[Path] = []
    if os.name == "nt":
        for root_env in ("PROGRAMFILES(X86)", "PROGRAMFILES", "LOCALAPPDATA"):
            base = str(os.environ.get(root_env) or "").strip()
            if not base:
                continue
            candidates.append(Path(base) / "Microsoft" / "Edge" / "Application" / "msedge.exe")
            candidates.append(Path(base) / "Google" / "Chrome" / "Application" / "chrome.exe")
        candidates.extend([
            Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
            Path(r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"),
            Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
            Path(r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"),
        ])
    else:
        candidates.extend([
            Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
            Path("/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"),
            Path("/usr/bin/google-chrome"),
            Path("/usr/bin/chromium"),
            Path("/usr/bin/chromium-browser"),
        ])
    seen: set[str] = set()
    for path in candidates:
        key = str(path)
        if key in seen:
            continue
        seen.add(key)
        if path.is_file():
            return key
    return None


def _is_likely_math_expr(inner: str, after: str) -> bool:
    """区分真实行内公式 ``$x+1$`` 与货币区间 ``$10 至 $20``。"""
    if not inner or "\n" in inner:
        return False
    if inner[0].isspace() or inner[-1].isspace():
        return False
    # 例如 "$10-$20" 或 "$10到$20"，闭合 $ 后紧接数字时几乎必为第二个金额
    if after and after[0].isdigit():
        return False
    # 含中文且不含 LaTeX 命令（如 "$10到$20"），不按公式解析
    if _CJK_RE.search(inner) and "\\" not in inner:
        return False
    # 纯数字金额或纯逗号数字（如 "$100" / "$1,200"），无数学操作符
    if inner[0].isdigit() and not _MATH_HINT_RE.search(inner):
        return False
    return True


def _replace_inline_dollars(line: str, register_math) -> str:
    """在同一行内安全替换行内 ``$...$``，跳过 ``\\$`` 与货币范围。"""
    out: list[str] = []
    i = 0
    n = len(line)
    while i < n:
        ch = line[i]
        if ch == "\\" and i + 1 < n and line[i + 1] == "$":
            out.append("$")
            i += 2
            continue
        if ch == "$" and (i == 0 or line[i - 1] != "\\"):
            # 跳过 $$（通常已在前序步骤剥离，此处保护防御）
            if i + 1 < n and line[i + 1] == "$":
                out.append("$$")
                i += 2
                continue
            j = i + 1
            matched_end = -1
            while j < n:
                if line[j] == "$" and line[j - 1] != "\\":
                    if j + 1 < n and line[j + 1] == "$":
                        j += 2
                        continue
                    inner = line[i + 1:j]
                    after = line[j + 1:j + 3]
                    if _is_likely_math_expr(inner, after):
                        matched_end = j
                    break
                j += 1
            if matched_end > i:
                out.append(register_math(line[i + 1:matched_end], display=False))
                i = matched_end + 1
                continue
        out.append(ch)
        i += 1
    return "".join(out)


def split_math_tokens(text: str) -> list[tuple[str, str]]:
    """供 TeX/纯文本渲染器复用的数学切分：返回 ``[(kind, chunk), ...]``。

    ``kind`` 为 ``"text"`` 或 ``"math"``（保留原定界符或转为可编译格式）。
    跳过 ``"$10 至 $20"`` 等普通货币表达。
    """
    raw = str(text or "")
    if not raw:
        return []
    blocks: list[tuple[str, str]] = []

    def _collect(line_or_seg: str) -> None:
        # 先按块级 $$...$$ 与 \[...\] 切分
        pattern = re.compile(r"(\$\$[\s\S]+?\$\$|\\\[[\s\S]+?\\\])")
        pos = 0
        for m in pattern.finditer(line_or_seg):
            if m.start() > pos:
                _collect_inline(line_or_seg[pos:m.start()])
            blocks.append(("math", m.group(0)))
            pos = m.end()
        if pos < len(line_or_seg):
            _collect_inline(line_or_seg[pos:])

    def _collect_inline(seg: str) -> None:
        paren_pat = re.compile(r"(\\\([\s\S]+?\\\))")
        pos = 0
        for m in paren_pat.finditer(seg):
            if m.start() > pos:
                _collect_dollar_inline(seg[pos:m.start()])
            blocks.append(("math", m.group(0)))
            pos = m.end()
        if pos < len(seg):
            _collect_dollar_inline(seg[pos:])

    def _collect_dollar_inline(seg: str) -> None:
        for line in seg.splitlines(keepends=True):
            buf: list[str] = []
            i = 0
            n = len(line)
            while i < n:
                if line[i] == "\\" and i + 1 < n and line[i + 1] == "$":
                    buf.append("\\$")
                    i += 2
                    continue
                if line[i] == "$" and (i == 0 or line[i - 1] != "\\"):
                    j = i + 1
                    end = -1
                    while j < n:
                        if line[j] == "$" and line[j - 1] != "\\":
                            inner = line[i + 1:j]
                            after = line[j + 1:j + 3]
                            if _is_likely_math_expr(inner, after):
                                end = j
                            break
                        j += 1
                    if end > i:
                        if buf:
                            blocks.append(("text", "".join(buf)))
                            buf = []
                        blocks.append(("math", line[i:end + 1]))
                        i = end + 1
                        continue
                buf.append(line[i])
                i += 1
            if buf:
                blocks.append(("text", "".join(buf)))

    _collect(raw)
    return blocks


def _inline_markup(escaped_text: str, placeholders: dict[str, str]) -> str:
    """对已 HTML 转义的行内文本做加粗/斜体与占位还原。"""
    s = re.sub(r"\*\*([^\n*]+?)\*\*", r"<strong>\1</strong>", escaped_text)
    s = re.sub(r"(?<!\*)\*([^\n*]+?)\*(?!\*)", r"<em>\1</em>", s)
    for token, replacement in placeholders.items():
        if token in s:
            s = s.replace(token, replacement)
    return s


def markdown_to_html(md_text: str) -> str:
    """将 Markdown（含数学公式与缩进代码块）安全渲染为受控 HTML。"""
    src = str(md_text or "").replace("\r\n", "\n").replace("\r", "\n")
    if not src.strip():
        return ""
    blocks: dict[str, str] = {}
    inlines: dict[str, str] = {}

    def reg_block(rendered_html: str) -> str:
        tok = f"\x00BLK{len(blocks)}\x00"
        blocks[tok] = rendered_html
        return f"\n{tok}\n"

    def reg_inline(rendered_html: str) -> str:
        tok = f"\x00INL{len(inlines)}\x00"
        inlines[tok] = rendered_html
        return tok

    def reg_math(expr: str, *, display: bool) -> str:
        clean = str(expr or "").strip()
        esc_tex = html.escape(clean, quote=True)
        if display:
            return reg_block(
                f'<div class="math-block" data-katex="{esc_tex}" '
                f'data-display="1"></div>')
        return reg_inline(
            f'<span class="math-inline" data-katex="{esc_tex}" '
            f'data-display="0"></span>')

    # 1. 代码围栏（保留完整缩进与换行）
    src = _FENCE_RE.sub(
        lambda m: reg_block(
            '<pre class="code-block"><code'
            + (f' class="lang-{html.escape(m.group(1).strip(), quote=True)}"'
               if m.group(1).strip() else "")
            + ">" + html.escape(m.group(2).rstrip("\n"), quote=True)
            + "</code></pre>"),
        src,
    )
    # 2. 行内反引号（防止内部 $ 被当作公式）
    src = _INLINE_CODE_RE.sub(
        lambda m: reg_inline(
            '<code class="inline-code">'
            + html.escape(m.group(2), quote=True) + "</code>"),
        src,
    )
    # 3. 块级数学公式 $$...$$ 与 \[...\]
    src = _DISPLAY_DOLLAR_RE.sub(
        lambda m: reg_math(m.group(1), display=True), src)
    src = _DISPLAY_BRACKET_RE.sub(
        lambda m: reg_math(m.group(1), display=True), src)
    # 4. 行内 \(...\)
    src = _INLINE_PAREN_RE.sub(
        lambda m: reg_math(m.group(1), display=False), src)
    # 5. 逐行货币安全行内 $...$
    lines_math = [
        _replace_inline_dollars(line, lambda tex, display=False: reg_math(tex, display=display))
        for line in src.split("\n")
    ]

    # 6. 块级 Markdown 结构
    out: list[str] = []
    i = 0
    total = len(lines_math)

    def fmt_inline(raw_line: str) -> str:
        return _inline_markup(html.escape(raw_line, quote=True), inlines)

    while i < total:
        line = lines_math[i]
        stripped = line.strip()
        if not stripped:
            i += 1
            continue
        if stripped in blocks and stripped.startswith("\x00BLK"):
            out.append(blocks[stripped])
            i += 1
            continue
        # 若占位符夹带前后文字，拆分处理
        if "\x00BLK" in line:
            part = line
            for tok, rep in blocks.items():
                if tok in part:
                    part = part.replace(tok, "\n" + rep + "\n")
            for sub in part.split("\n"):
                s2 = sub.strip()
                if not s2:
                    continue
                if s2.startswith("<div class=\"math-block\"") or s2.startswith("<pre "):
                    out.append(s2)
                else:
                    out.append(f"<p>{fmt_inline(s2)}</p>")
            i += 1
            continue
        # 标题
        hm = re.match(r"^(#{1,6})\s+(.+?)\s*$", stripped)
        if hm:
            lvl = min(6, max(2, len(hm.group(1)) + 1))
            out.append(f"<h{lvl}>{fmt_inline(hm.group(2))}</h{lvl}>")
            i += 1
            continue
        # 分隔线
        if re.match(r"^([-*_])\1{2,}$", stripped):
            out.append("<hr>")
            i += 1
            continue
        # 表格
        if "|" in stripped and i + 1 < total and re.match(
                r"^\|?\s*:?-{2,}:?(?:\s*\|\s*:?-{2,}:?)*\s*\|?$",
                lines_math[i + 1].strip()):
            def _split_cells(row_str: str) -> list[str]:
                inner_row = row_str.strip()
                if inner_row.startswith("|"):
                    inner_row = inner_row[1:]
                if inner_row.endswith("|"):
                    inner_row = inner_row[:-1]
                return [c.strip() for c in inner_row.split("|")]
            ths = "".join(f"<th>{fmt_inline(c)}</th>"
                          for c in _split_cells(stripped))
            i += 2
            trs: list[str] = []
            while i < total and "|" in lines_math[i] and lines_math[i].strip():
                tds = "".join(f"<td>{fmt_inline(c)}</td>"
                              for c in _split_cells(lines_math[i]))
                trs.append(f"<tr>{tds}</tr>")
                i += 1
            out.append(
                "<table><thead><tr>" + ths + "</tr></thead>"
                + ("<tbody>" + "".join(trs) + "</tbody>" if trs else "")
                + "</table>")
            continue
        # 引用块
        if stripped.startswith(">"):
            q_lines: list[str] = []
            while i < total and lines_math[i].strip().startswith(">"):
                q_lines.append(lines_math[i].strip().lstrip(">").strip())
                i += 1
            out.append(
                "<blockquote>"
                + "<br>".join(fmt_inline(q) for q in q_lines if q)
                + "</blockquote>")
            continue
        # 无序列表
        if re.match(r"^[-*+]\s+", stripped):
            items: list[str] = []
            while i < total:
                cur = lines_math[i].strip()
                m_ul = re.match(r"^[-*+]\s+(.*)$", cur)
                if not m_ul:
                    break
                items.append(f"<li>{fmt_inline(m_ul.group(1))}</li>")
                i += 1
            out.append("<ul>" + "".join(items) + "</ul>")
            continue
        # 有序列表
        if re.match(r"^\d+[.)]\s+", stripped):
            items = []
            while i < total:
                cur = lines_math[i].strip()
                m_ol = re.match(r"^\d+[.)]\s+(.*)$", cur)
                if not m_ol:
                    break
                items.append(f"<li>{fmt_inline(m_ol.group(1))}</li>")
                i += 1
            out.append("<ol>" + "".join(items) + "</ol>")
            continue
        # 普通段落
        para: list[str] = []
        while i < total:
            cur_raw = lines_math[i]
            cur = cur_raw.strip()
            if not cur or cur.startswith(("#", ">")) or "\x00BLK" in cur_raw \
                    or re.match(r"^[-*+]\s+", cur) \
                    or re.match(r"^\d+[.)]\s+", cur) \
                    or re.match(r"^([-*_])\1{2,}$", cur):
                break
            para.append(fmt_inline(cur))
            i += 1
        if para:
            out.append("<p>" + "<br>".join(para) + "</p>")

    return "\n".join(out)


_DOC_CSS = """
@page {
  size: A4;
  margin: 16mm 15mm 18mm 15mm;
}
* { box-sizing: border-box; }
html, body {
  margin: 0;
  padding: 0;
  background: #ffffff;
  color: #0f172a;
  font-family: "Microsoft YaHei", "PingFang SC", "Noto Sans SC", "Noto Sans CJK SC", "WenQuanYi Micro Hei", "Source Han Sans SC", "Hiragino Sans GB", "SimSun", sans-serif;
  font-size: 10.5pt;
  line-height: 1.65;
  -webkit-print-color-adjust: exact;
  print-color-adjust: exact;
}
.print-toolbar {
  position: sticky;
  top: 0;
  z-index: 20;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 10px 20px;
  background: #f8fafc;
  border-bottom: 1px solid #cbd5e1;
  font-size: 13px;
}
.print-toolbar button {
  border: 1px solid #2563eb;
  background: #2563eb;
  color: #fff;
  padding: 6px 14px;
  border-radius: 7px;
  font-size: 13px;
  cursor: pointer;
}
.doc-wrap {
  max-width: 190mm;
  margin: 0 auto;
  padding: 16px 20px 28px;
}
.doc-header {
  border-bottom: 2px solid #0f172a;
  padding-bottom: 10px;
  margin-bottom: 14px;
}
.doc-title {
  margin: 0 0 6px;
  font-size: 18pt;
  font-weight: 700;
  line-height: 1.3;
  color: #0f172a;
}
.doc-meta {
  font-size: 9.5pt;
  color: #475569;
  display: flex;
  flex-wrap: wrap;
  gap: 6px 14px;
}
.doc-notice {
  margin: 10px 0 14px;
  padding: 8px 12px;
  background: #f8fafc;
  border-left: 3px solid #64748b;
  font-size: 9.5pt;
  color: #334155;
}
.section-hd {
  margin: 18px 0 8px;
  padding-bottom: 4px;
  border-bottom: 1px solid #cbd5e1;
  font-size: 13pt;
  font-weight: 700;
  color: #1e293b;
  page-break-after: avoid;
  break-after: avoid;
}
.item-card {
  margin: 10px 0 14px;
  padding: 10px 12px;
  border: 1px solid #e2e8f0;
  border-radius: 6px;
  background: #ffffff;
  break-inside: avoid;
  page-break-inside: avoid;
}
.item-title {
  font-weight: 700;
  font-size: 11pt;
  margin-bottom: 4px;
  color: #0f172a;
}
.item-meta {
  font-size: 9pt;
  color: #475569;
  margin-bottom: 6px;
}
.item-subblock {
  margin-top: 8px;
  padding: 8px 10px;
  border-radius: 5px;
  background: #f8fafc;
  border-left: 3px solid #2563eb;
}
.item-subblock.hint {
  border-left-color: #d97706;
  background: #fffbeb;
}
.item-subblock.answer {
  border-left-color: #059669;
  background: #f0fdf4;
}
.subblock-label {
  font-weight: 700;
  font-size: 9.5pt;
  color: #1e293b;
  margin-bottom: 4px;
}
.blank-box {
  margin-top: 8px;
  border: 1px dashed #cbd5e1;
  border-radius: 4px;
  padding: 6px 10px;
  font-size: 8.5pt;
  color: #64748b;
}
.blank-lines {
  display: flex;
  flex-direction: column;
  gap: 16px;
  margin-top: 6px;
}
.blank-lines i {
  display: block;
  border-bottom: 1px solid #e2e8f0;
  height: 1px;
}
.math-block {
  margin: 8px 0;
  text-align: center;
  overflow-x: auto;
}
.katex-display { margin: 6px 0 !important; }
.code-block {
  margin: 8px 0;
  padding: 9px 11px;
  background: #f8fafc;
  border: 1px solid #cbd5e1;
  border-radius: 5px;
  font-family: "Consolas", "Cascadia Mono", "DejaVu Sans Mono", monospace;
  font-size: 9pt;
  line-height: 1.45;
  white-space: pre-wrap;
  word-break: break-word;
  break-inside: avoid;
}
.inline-code {
  font-family: "Consolas", "Cascadia Mono", monospace;
  font-size: 9.2pt;
  background: #f1f5f9;
  padding: 1px 4px;
  border-radius: 3px;
}
blockquote {
  margin: 6px 0;
  padding: 6px 10px;
  border-left: 3px solid #94a3b8;
  background: #f8fafc;
  color: #334155;
  break-inside: avoid;
}
table {
  width: 100%;
  border-collapse: collapse;
  margin: 8px 0;
  font-size: 9.5pt;
  break-inside: avoid;
}
th, td {
  border: 1px solid #cbd5e1;
  padding: 5px 8px;
  text-align: left;
}
th { background: #f1f5f9; font-weight: 700; }
p { margin: 4px 0 6px; }
ul, ol { margin: 4px 0 8px 18px; padding: 0; }
.appendix-break {
  page-break-before: always;
  break-before: page;
}
@media print {
  .no-print { display: none !important; }
  .doc-wrap { max-width: none; padding: 0; }
}
"""


def build_document_html(*, title: str, meta_lines: list[str] | None = None,
                        notice: str = "", body_html: str = "",
                        local_file_uris: bool = False,
                        print_mode: bool = False) -> str:
    """组装完全离线可打印的 HTML 文档（零外网 CDN）。"""
    if local_file_uris:
        katex_dir = katex_asset_dir().resolve()
        asset_base = katex_dir.as_uri().rstrip("/") + "/"
    else:
        # 浏览器通过工作台 HTTP 打开时仅走同源 /assets/katex/，不含任何 file:/// 路径
        asset_base = "/assets/katex/"
    head_assets = (
        f'<link rel="stylesheet" href="{html.escape(asset_base + "katex.min.css", quote=True)}">\n'
        f'<script src="{html.escape(asset_base + "katex.min.js", quote=True)}"></script>\n'
        f'<script src="{html.escape(asset_base + "contrib/mhchem.min.js", quote=True)}"></script>'
    )
    meta_html = "".join(
        f"<span>{html.escape(str(item))}</span>"
        for item in (meta_lines or []) if str(item or "").strip()
    )
    notice_html = (
        f'<div class="doc-notice">{html.escape(notice)}</div>'
        if str(notice or "").strip() else ""
    )
    toolbar_html = "" if print_mode else (
        '<div class="print-toolbar no-print">'
        f'<span>{html.escape(title)} · 离线排版预览（零外部网络请求）</span>'
        '<button type="button" onclick="window.print()">打印 / 另存为 PDF</button>'
        '</div>'
    )
    render_mode = "html" if print_mode else "htmlAndMathml"
    render_script = (
        "<script>\n"
        "(function(){\n"
        "  if(!window.katex || typeof window.katex.render !== 'function') return;\n"
        "  var nodes = document.querySelectorAll('[data-katex]');\n"
        "  for(var i = 0; i < nodes.length; i++){\n"
        "    var el = nodes[i];\n"
        "    var tex = el.getAttribute('data-katex') || '';\n"
        "    var disp = el.getAttribute('data-display') === '1';\n"
        "    try{\n"
        "      window.katex.render(tex, el, {\n"
        "        displayMode: disp,\n"
        f"        output: '{render_mode}',\n"
        "        throwOnError: false,\n"
        "        strict: 'ignore',\n"
        "        trust: false\n"
        "      });\n"
        "    }catch(_e){\n"
        "      el.textContent = tex;\n"
        "    }\n"
        "  }\n"
        "})();\n"
        "</script>"
    )
    return (
        "<!doctype html>\n"
        '<html lang="zh-CN">\n<head>\n'
        '<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width,initial-scale=1">\n'
        f"<title>{html.escape(title)}</title>\n"
        f"{head_assets}\n"
        f"<style>{_DOC_CSS}</style>\n"
        "</head>\n<body>\n"
        f"{toolbar_html}\n"
        '<main class="doc-wrap">\n'
        '<header class="doc-header">\n'
        f'<h1 class="doc-title">{html.escape(title)}</h1>\n'
        f'<div class="doc-meta">{meta_html}</div>\n'
        "</header>\n"
        f"{notice_html}\n"
        f"{body_html}\n"
        "</main>\n"
        f"{render_script}\n"
        "</body>\n</html>\n"
    )


def compile_html_to_pdf(print_html: str, pdf_path: Path, *,
                        browser_bin: str | None = None,
                        timeout: int = 45) -> bool:
    """使用无头 Edge / Chrome 将自包含离线 HTML 打印为高精度 PDF。"""
    exe = browser_bin or find_browser_pdf_binary()
    if not exe:
        return False
    target = Path(pdf_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_dir = Path(tempfile.mkdtemp(prefix="folio-katex-pdf-"))
    try:
        html_file = tmp_dir / "document.html"
        profile_dir = tmp_dir / "profile"
        profile_dir.mkdir(parents=True, exist_ok=True)
        out_tmp = tmp_dir / "out.pdf"
        html_file.write_text(print_html, encoding="utf-8", newline="\n")
        cmd = [
            exe,
            "--headless=new",
            "--disable-gpu",
            "--no-sandbox",
            "--disable-dev-shm-usage",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-extensions",
            "--disable-background-networking",
            "--allow-file-access-from-files",
            "--no-pdf-header-footer",
            "--virtual-time-budget=5000",
            f"--user-data-dir={profile_dir}",
            f"--print-to-pdf={out_tmp}",
            html_file.resolve().as_uri(),
        ]
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=max(10, int(timeout)),
                **silent_subprocess_kwargs(),
            )
        except (OSError, subprocess.SubprocessError):
            return False
        if proc.returncode != 0 or not out_tmp.is_file():
            return False
        try:
            head = out_tmp.read_bytes()[:8]
        except OSError:
            return False
        if not head.startswith(b"%PDF-"):
            return False
        os.replace(out_tmp, target)
        return True
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)
