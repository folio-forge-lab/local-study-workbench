# -*- coding: utf-8 -*-
"""跨平台文本解码与 UTF-8 子进程环境。

英文版 Windows 的默认 ANSI 编码是 cp1252，直接 ``text=True`` 或默认
``open()`` 会因中文内容抛 UnicodeEncodeError/UnicodeDecodeError。
本模块统一提供：

* ``utf8_child_env()``：为子进程强制 ``PYTHONIOENCODING=utf-8`` 与
  ``PYTHONUTF8=1``（对 Python 子进程生效，对其他命令无害）；
* ``decode_bytes()``：按 UTF-8 → 系统 locale → cp1252 → gb18030 的顺序
  解码外部命令输出。
"""
from __future__ import annotations

import locale
import os


def utf8_child_env() -> dict[str, str]:
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    return env


def decode_bytes(data: bytes) -> str:
    if not data:
        return ""
    encodings = ["utf-8"]
    local = locale.getpreferredencoding(False)
    if local:
        encodings.append(local)
    encodings.extend(("cp1252", "gb18030"))
    seen: set[str] = set()
    for encoding in encodings:
        key = encoding.lower()
        if key in seen:
            continue
        seen.add(key)
        try:
            return data.decode(encoding)
        except (UnicodeDecodeError, LookupError):
            continue
    return data.decode("utf-8", "replace")
