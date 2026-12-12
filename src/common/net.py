# -*- coding: utf-8 -*-
"""监听地址判定：只关心“是否本机回环”，不在仓库写死任何具体 IP 字面量。"""
from __future__ import annotations

import ipaddress
import socket


def is_local_host(host: str) -> bool:
    """localhost、回环 IPv4/IPv6、以及解析到回环的主机名都视为本机。"""
    text = str(host or "").strip().lower()
    if not text:
        return False
    if text.startswith("[") and text.endswith("]"):
        text = text[1:-1]
    if text == "localhost":
        return True
    try:
        return ipaddress.ip_address(text).is_loopback
    except ValueError:
        pass
    try:
        infos = socket.getaddrinfo(text, None)
    except OSError:
        return False
    for info in infos:
        address = str(info[4][0]).split("%", 1)[0]
        try:
            if ipaddress.ip_address(address).is_loopback:
                return True
        except ValueError:
            continue
    return False
