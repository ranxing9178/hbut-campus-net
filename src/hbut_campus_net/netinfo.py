"""本机物理网卡 IPv4 枚举辅助（供高级设置「绑定网卡 IP」下拉选择，自动过滤虚拟代理网卡）。"""
from __future__ import annotations

import json
import re
import subprocess

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

# 过滤常见代理 TUN / 虚拟机 / 容器虚拟网卡
_VIRTUAL_KEYWORDS = (
    "clash",
    "mihomo",
    "wintun",
    "sing-box",
    "clash meta",
    "metacubex",
    "vmware",
    "virtualbox",
    "vethernet",
    "hyper-v",
    "wsl",
    "tailscale",
    "zerotier",
    "wireguard",
    "tap-windows",
    "openvpn",
    "loopback",
    "teredo",
    "bluetooth",
    "蓝牙",
)


def is_virtual_adapter(name: str, desc: str = "") -> bool:
    combined = f"{name} {desc}".lower()
    return any(k in combined for k in _VIRTUAL_KEYWORDS)


def extract_ip_from_choice(text: str) -> str:
    """从下拉框文本（如 '以太网 (198.51.100.10)' 或纯 '198.51.100.10'）提取 IPv4。"""
    s = (text or "").strip()
    if not s or s.startswith("不绑定"):
        return ""
    m = re.search(r"\b(?:\d{1,3}\.){3}\d{1,3}\b", s)
    return m.group(0) if m else s


def list_local_ipv4_adapters() -> list[tuple[str, str]]:
    """返回 [(ip, '网卡名 (ip)'), ...]，过滤回环、APIPA 和虚拟网卡。"""
    ps_cmd = (
        "Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue | "
        "Where-Object { $_.IPAddress -notlike '127.*' -and $_.IPAddress -notlike '169.254.*' } | "
        "ForEach-Object { "
        "$ad = Get-NetAdapter -InterfaceIndex $_.InterfaceIndex -ErrorAction SilentlyContinue; "
        "[PSCustomObject]@{ Alias=$_.InterfaceAlias; IP=$_.IPAddress; Desc=($ad.InterfaceDescription) } "
        "} | ConvertTo-Json -Compress"
    )
    try:
        res = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps_cmd],
            capture_output=True,
            timeout=5,
            creationflags=_NO_WINDOW,
        )
        raw = res.stdout or b""
        text = ""
        for enc in ("utf-8", "gbk", "mbcs"):
            try:
                text = raw.decode(enc).strip()
                break
            except (UnicodeDecodeError, LookupError):
                continue
        if not text:
            return []
        data = json.loads(text)
        if isinstance(data, dict):
            data = [data]
        out: list[tuple[str, str]] = []
        seen: set[str] = set()
        for item in data:
            if not isinstance(item, dict):
                continue
            ip = str(item.get("IP") or "").strip()
            alias = str(item.get("Alias") or "").strip()
            desc = str(item.get("Desc") or "").strip()
            if not ip or ip in seen:
                continue
            if is_virtual_adapter(alias, desc):
                continue
            seen.add(ip)
            label = f"{alias} ({ip})" if alias else ip
            out.append((ip, label))
        return out
    except Exception:
        return []
