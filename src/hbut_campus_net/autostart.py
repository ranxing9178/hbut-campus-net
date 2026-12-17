"""Windows 开机自启管理（HKCU\\...\\Run，无需管理员权限），支持移动 EXE 后自动修复路径。"""
from __future__ import annotations

import sys
import winreg
from pathlib import Path

from . import APP_NAME
from .storage import log

RUN_KEY_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"


def get_autostart_command() -> str:
    """生成当前运行形态对应的开机自启命令。"""
    if getattr(sys, "frozen", False):
        return f'"{Path(sys.executable).resolve()}"'
    py_exe = Path(sys.executable).resolve()
    pyw = py_exe.with_name("pythonw.exe")
    runner = pyw if pyw.exists() else py_exe
    return f'"{runner}" -m hbut_campus_net'


def get_registered_autostart_command() -> str | None:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY_PATH, 0, winreg.KEY_READ) as key:
            val, _ = winreg.QueryValueEx(key, APP_NAME)
            return str(val) if val else None
    except FileNotFoundError:
        return None
    except OSError:
        return None


def is_autostart_enabled() -> bool:
    return bool(get_registered_autostart_command())


def set_autostart(enabled: bool) -> None:
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY_PATH, 0, winreg.KEY_SET_VALUE) as key:
        if enabled:
            winreg.SetValueEx(key, APP_NAME, 0, winreg.REG_SZ, get_autostart_command())
        else:
            try:
                winreg.DeleteValue(key, APP_NAME)
            except FileNotFoundError:
                pass


def refresh_autostart_if_moved() -> bool:
    """若已开启开机自启但用户移动了 EXE 位置，自动刷新注册表路径。返回是否更新。"""
    current = get_registered_autostart_command()
    if not current:
        return False
    expected = get_autostart_command()
    if current.strip().lower() == expected.strip().lower():
        return False
    try:
        set_autostart(True)
        log.info("检测到程序路径变更，已自动更新开机自启命令: %s -> %s", current, expected)
        return True
    except Exception as e:
        log.warning("自动更新开机自启路径失败: %s", e)
        return False
