# -*- coding: utf-8 -*-
"""多端访问预检与 Windows 防火墙放行（仅本机调用）。

预检只读取本机网络配置与防火墙规则，不返回个人 IP；防火墙修复使用固定
规则名与固定端口/远端范围（当前局域网 + Tailscale CGNAT），通过 UAC
提权执行，避免把放行范围扩大到公网。
"""
from __future__ import annotations

import base64
import ipaddress
import json
import os
import subprocess
from pathlib import Path
from typing import Any

from ..common.net import is_local_host
from ..common.subprocess_utils import silent_subprocess_kwargs

WEB_STATE = Path("state") / "web_server.json"
WEB_PORT = 8765
GATEWAY_PORT = 8766
RULE_NAME = "FolioForge Device Bridge"
TAILSCALE_CIDR = "100.64.0.0/10"


def _run_powershell(script: str, timeout: float = 25.0) -> tuple[int, str, str]:
    # Windows PowerShell 对 ``-Command -`` 读取多行脚本存在兼容问题，
    # 这里直接作为单个参数传入（脚本为固定内容，不含用户输入）。
    completed = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive",
         "-Command", script],
        capture_output=True, text=True, timeout=timeout,
        encoding="utf-8", errors="replace",
        **silent_subprocess_kwargs())
    return completed.returncode, completed.stdout or "", completed.stderr or ""


def _ps_json(script: str) -> Any:
    rc, out, _err = _run_powershell(script)
    if rc != 0 or not out.strip():
        return None
    text = out.strip().lstrip("\ufeff")
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        start, end = text.find("["), text.rfind("]")
    if start < 0 or end <= start:
        return None
    try:
        return json.loads(text[start:end + 1])
    except json.JSONDecodeError:
        return None


NETWORK_SCRIPT = r"""
$ErrorActionPreference = 'SilentlyContinue'
$profiles = Get-NetConnectionProfile |
  Where-Object { $_.InterfaceAlias -notmatch 'Tailscale|vEthernet|WSL|Loopback|Hyper-V|VMware|VirtualBox|Bluetooth' }
foreach ($p in $profiles) {
  $ip = Get-NetIPAddress -InterfaceAlias $p.InterfaceAlias -AddressFamily IPv4 |
    Where-Object { $_.IPAddress -notlike '169.254.*' -and
                   $_.IPAddress -notlike '127.*' -and
                   $_.IPAddress -notlike '198.18.*' -and
                   $_.IPAddress -notlike '198.19.*' } |
    Select-Object -First 1
  if ($ip) {
    @{ category = [string]$p.NetworkCategory;
       ip = [string]$ip.IPAddress;
       prefix = [int]$ip.PrefixLength } | ConvertTo-Json -Compress
    exit 0
  }
}
@{ category = 'Unknown' } | ConvertTo-Json -Compress
"""

FIREWALL_SCRIPT = r"""
$ErrorActionPreference = 'SilentlyContinue'
# 全量规则 × 逐条过滤器在普通权限下需要 20 秒以上；先按规则名/端口筛选，
# 再读取候选规则的端口与远端范围。预检面向「本工作台放行」这一目标，
# 其他自定义规则最多触发一次无害的一键放行（新规则作用域更窄）。
$out = @(Get-NetFirewallRule -Enabled True -Direction Inbound -Action Allow |
  Where-Object { $_.DisplayName -match 'FolioForge|8765|8766|Workbench' } |
  ForEach-Object {
    $pf = $_ | Get-NetFirewallPortFilter
    if ($pf.Protocol -ne 'TCP' -and $pf.Protocol -ne '6') { return }
    $af = $_ | Get-NetFirewallAddressFilter
    [pscustomobject]@{
      Profile = [string]$_.Profile
      LocalPort = @($pf.LocalPort)
      Remote = @($af.RemoteAddress)
    }
  })
$out | ConvertTo-Json -Depth 5 -Compress
"""


def _active_network() -> dict[str, Any]:
    if os.name != "nt":
        return {"supported": False, "category": "Unknown", "subnet": ""}
    data = _ps_json(NETWORK_SCRIPT)
    if not isinstance(data, dict):
        return {"supported": True, "category": "Unknown", "subnet": ""}
    category = str(data.get("category") or "Unknown").strip()
    subnet = ""
    ip_text = str(data.get("ip") or "").strip()
    try:
        prefix = int(data.get("prefix"))
        subnet = str(ipaddress.ip_network(
            f"{ip_text}/{prefix}", strict=False))
    except (TypeError, ValueError):
        subnet = ""
    return {"supported": True, "category": category, "subnet": subnet}


def _port_values(raw: Any, any_all: bool = False) -> set[int]:
    values: set[int] = set()
    for item in raw if isinstance(raw, list) else [raw]:
        text = str(item or "").strip()
        if not text:
            continue
        if text.lower() in ("any", "*"):
            if any_all:
                values.update({WEB_PORT, GATEWAY_PORT})
            continue
        if "-" in text:
            left, _, right = text.partition("-")
            try:
                values.update(range(int(left), int(right) + 1))
            except ValueError:
                continue
        else:
            try:
                values.add(int(text))
            except ValueError:
                continue
    return values


def _network_covers_network(text: str, target: Any) -> bool:
    try:
        network = ipaddress.ip_network(text, strict=False)
    except ValueError:
        return False
    return (network.version == target.version
            and network.supernet_of(target))


def _range_covers_range(text: str, target: Any) -> bool:
    if "/" in text:
        return False
    left, sep, right = text.partition("-")
    if not sep:
        return False
    try:
        start = int(ipaddress.IPv4Address(left.strip()))
        end = int(ipaddress.IPv4Address(right.strip()))
    except ValueError:
        return False
    return (start <= int(target.network_address)
            and end >= int(target.broadcast_address))


def _remote_covers(raw: Any, category: str, subnet: str,
                   tailscale: bool) -> bool:
    values = raw if isinstance(raw, list) else [raw]
    try:
        target = ipaddress.ip_network(
            TAILSCALE_CIDR if tailscale else subnet, strict=False) \
            if (subnet or tailscale) else None
    except ValueError:
        target = None
    for item in values:
        text = str(item or "").strip()
        lower = text.casefold()
        if lower in ("any", "*"):
            return True
        if lower == "localsubnet":
            if not tailscale:
                return True
            continue
        if target is None:
            continue
        if _network_covers_network(text, target):
            return True
        if _range_covers_range(text, target):
            return True
    return False


def _rule_profile_matches(raw: Any, category: str) -> bool:
    text = str(raw or "").casefold()
    category = category.casefold()
    if "any" in text:
        return True
    if category and category in text:
        return True
    return False


def _firewall_state(category: str, subnet: str) -> dict[str, Any]:
    if os.name != "nt":
        return {"supported": False, "covered": {str(WEB_PORT): False,
                                                str(GATEWAY_PORT): False}}
    rules = _ps_json(FIREWALL_SCRIPT)
    rows = rules if isinstance(rules, list) else ([rules] if isinstance(rules, dict) else [])
    covered = {str(WEB_PORT): False, str(GATEWAY_PORT): False}
    for row in rows:
        if not isinstance(row, dict):
            continue
        if not _rule_profile_matches(row.get("Profile"), category):
            continue
        ports = _port_values(row.get("LocalPort"), any_all=True)
        for port in (WEB_PORT, GATEWAY_PORT):
            if port not in ports:
                continue
            subnet_ok = _remote_covers(row.get("Remote"), category, subnet, False)
            tail_ok = _remote_covers(row.get("Remote"), category, subnet, True)
            if subnet_ok and tail_ok:
                covered[str(port)] = True
    return {"supported": True, "covered": covered}


def _web_bind(data_dir: Path) -> dict[str, Any]:
    path = Path(data_dir) / WEB_STATE
    try:
        payload = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return {"state": "unknown", "lan_binding": False, "port": WEB_PORT}
    host = str(payload.get("host") or "").strip()
    try:
        port = int(payload.get("port") or WEB_PORT)
    except (TypeError, ValueError):
        port = WEB_PORT
    lan_binding = bool(payload.get("lan")) or not is_local_host(host)
    return {"state": "running", "lan_binding": lan_binding, "port": port}


def collect_preflight(data_dir: str | Path, gateway_host: str,
                      gateway_port: int = GATEWAY_PORT) -> dict[str, Any]:
    root = Path(data_dir).expanduser().resolve()
    web = _web_bind(root)
    network = _active_network()
    firewall = _firewall_state(str(network.get("category") or "Unknown"),
                               str(network.get("subnet") or ""))
    covered = firewall.get("covered") or {}
    web_ok = bool(web.get("lan_binding"))
    firewall_ok = bool(covered.get(str(WEB_PORT))) and bool(
        covered.get(str(GATEWAY_PORT)))
    needs_lan = not web_ok
    needs_firewall = firewall.get("supported") and not firewall_ok
    return {
        "ok": True,
        "platform": "windows" if os.name == "nt" else os.name,
        "web": {
            "port": int(web.get("port") or WEB_PORT),
            "state": web.get("state") or "unknown",
            "lan_binding": web_ok,
        },
        "gateway": {
            "port": int(gateway_port),
            "loopback_only": is_local_host(gateway_host),
        },
        "network": {
            "category": str(network.get("category") or "Unknown"),
        },
        "firewall": {
            "supported": bool(firewall.get("supported")),
            "ports": covered,
            "covered": firewall_ok,
        },
        "needs_fix": bool(needs_lan or needs_firewall),
        "needs_lan_start": bool(needs_lan),
        "needs_firewall": bool(needs_firewall),
        "can_fix": os.name == "nt",
    }


def fix_firewall() -> dict[str, Any]:
    """以精确作用域创建/刷新入站规则；Windows 下会触发 UAC。"""
    if os.name != "nt":
        return {"ok": False, "supported": False,
                "message": "仅 Windows 支持一键放行，请手动放行 TCP 8765/8766。"}
    inner = (
        "$ErrorActionPreference='Stop';"
        "Remove-NetFirewallRule -DisplayName '%s' -ErrorAction SilentlyContinue;"
        "New-NetFirewallRule -DisplayName '%s' -Direction Inbound "
        "-Action Allow -Protocol TCP -LocalPort 8765,8766 "
        "-RemoteAddress LocalSubnet,%s -Profile Any "
        "-Description 'FolioForge local device bridge (LAN/Tailscale only)' "
        "| Out-Null" % (RULE_NAME, RULE_NAME, TAILSCALE_CIDR))
    encoded_inner = base64.b64encode(inner.encode("utf-16-le")).decode("ascii")
    launcher = (
        "$p = Start-Process powershell.exe -Verb RunAs -Wait -PassThru "
        "-ArgumentList '-NoProfile','-ExecutionPolicy','Bypass',"
        "'-EncodedCommand','%s'; exit $p.ExitCode" % encoded_inner)
    encoded_launcher = base64.b64encode(
        launcher.encode("utf-16-le")).decode("ascii")
    try:
        completed = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive",
             "-EncodedCommand", encoded_launcher],
            capture_output=True, text=True, timeout=120,
            encoding="utf-8", errors="replace",
            **silent_subprocess_kwargs())
    except (OSError, subprocess.SubprocessError) as exc:
        return {"ok": False, "supported": True,
                "message": f"无法请求管理员权限：{exc}"}
    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout or "").strip()[:240]
        return {"ok": False, "supported": True,
                "message": "防火墙规则未更新（可能取消了管理员授权）。"
                           + (f" {detail}" if detail else "")}
    return {"ok": True, "supported": True, "applied": True,
            "message": "已放行当前局域网子网与 Tailscale 网段访问 8765/8766。"}
