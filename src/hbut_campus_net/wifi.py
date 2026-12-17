"""Windows 原生 Wi-Fi 辅助模块（基于 netsh wlan，免管理员权限、零第三方依赖）。"""
from __future__ import annotations

import re
import subprocess

from .storage import log

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _decode_console(raw: bytes) -> str:
    for enc in ("utf-8", "gbk", "gb18030", "mbcs"):
        try:
            return raw.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8", errors="replace")


def _run_netsh(args: list[str], timeout: float = 5.0) -> tuple[int, str]:
    try:
        res = subprocess.run(
            ["netsh", *args],
            capture_output=True,
            timeout=timeout,
            creationflags=_NO_WINDOW,
        )
        out = _decode_console(res.stdout or b"") + "\n" + _decode_console(res.stderr or b"")
        return res.returncode, out.strip()
    except Exception as e:
        return -1, str(e)


def parse_saved_profiles(output: str) -> list[str]:
    """解析 `netsh wlan show profiles` 输出（兼容中/英文 Windows）。"""
    profiles: list[str] = []
    # 中文: "所有用户配置文件 : HBUT-WLAN" / 英文: "All User Profile     : HBUT-WLAN"
    pattern = re.compile(r"^\s*(?:所有用户配置文件|All User Profile)\s*[:：]\s*(.+?)\s*$", re.I)
    for line in output.splitlines():
        m = pattern.match(line)
        if m:
            name = m.group(1).strip()
            if name and name not in profiles:
                profiles.append(name)
    return profiles


def list_saved_wifi_profiles() -> list[str]:
    """返回本机已保存的 Wi-Fi 名称列表。"""
    rc, out = _run_netsh(["wlan", "show", "profiles"])
    if rc != 0:
        return []
    return parse_saved_profiles(out)


def parse_interface_state(output: str) -> tuple[str, str]:
    """解析 `netsh wlan show interfaces` 输出，返回 (状态, 当前SSID)。

    状态取值：
      - "connected"    : 已连上某个 Wi-Fi
      - "connecting"   : 正在连接/认证中（礼让 Windows，不抢跑）
      - "disconnected" : 无线网卡开启但未连接任何 Wi-Fi
      - "unavailable"  : 无无线网卡或无线服务关闭
    """
    if not output.strip():
        return "unavailable", ""

    low = output.lower()
    if (
        "没有无线接口" in output
        or "there is no wireless interface" in low
        or "无线自动配置服务" in output
        and "未运行" in output
    ):
        return "unavailable", ""

    state = "unavailable"
    ssid = ""
    state_pat = re.compile(r"^\s*(?:状态|State)\s*[:：]\s*(.+?)\s*$", re.I)
    ssid_pat = re.compile(r"^\s*SSID\s*[:：]\s*(.+?)\s*$", re.I)

    for line in output.splitlines():
        m_st = state_pat.match(line)
        if m_st:
            val = m_st.group(1).strip().lower()
            if "已断开" in val or "disconnected" in val:
                state = "disconnected"
            elif (
                "正在" in val
                or "associating" in val
                or "authenticating" in val
                or "connecting" in val
                or "discovering" in val
            ):
                state = "connecting"
            elif "已连接" in val or "connected" in val:
                state = "connected"
            continue

        m_ssid = ssid_pat.match(line)
        if m_ssid and not ssid:
            ssid = m_ssid.group(1).strip()

    return state, ssid


def get_wifi_interface_state() -> tuple[str, str]:
    """查询本机当前无线网卡状态与已连 SSID。"""
    rc, out = _run_netsh(["wlan", "show", "interfaces"])
    if rc != 0:
        return "unavailable", ""
    return parse_interface_state(out)


def connect_wifi_profile(ssid: str) -> tuple[bool, str]:
    """连接一个已保存的 Wi-Fi 配置文件（免管理员权限）。"""
    ssid = (ssid or "").strip()
    if not ssid:
        return False, "未指定 Wi-Fi 名称"
    rc, out = _run_netsh(["wlan", "connect", f"name={ssid}"], timeout=8.0)
    if rc == 0:
        log.info("已发起 Wi-Fi 连接请求: %s", ssid)
        return True, f"已请求连接 Wi-Fi「{ssid}」"
    msg = out.splitlines()[0] if out else f"netsh 退出码 {rc}"
    log.warning("发起 Wi-Fi 连接失败 (%s): %s", ssid, msg)
    return False, msg
