"""一键彻底卸载：清除开机自启、恢复 NCSI、删除本地数据目录及（打包态）自删 .exe 本体。"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from .autostart import set_autostart
from .ncsi import is_portal_popup_suppressed, set_portal_popup_suppressed
from .storage import get_data_dir, log

_PROTECTED_EXECUTABLES = {"python.exe", "pythonw.exe", "py.exe"}


def get_self_exe_to_delete() -> Path | None:
    """仅在 PyInstaller 打包后的 .exe 运行时返回自身路径；源码模式返回 None 防误删。"""
    if not getattr(sys, "frozen", False):
        return None
    exe = Path(sys.executable).resolve()
    if exe.suffix.lower() != ".exe":
        return None
    if exe.name.lower() in _PROTECTED_EXECUTABLES:
        return None
    return exe


def close_log_handlers() -> None:
    """释放日志文件句柄，避免 Windows 占用导致数据目录无法删除。"""
    for handler in list(log.handlers):
        try:
            handler.flush()
            handler.close()
        except Exception:
            pass
        try:
            log.removeHandler(handler)
        except Exception:
            pass


def _ps_single_quote(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def build_cleanup_script(data_dir: Path | None, exe_path: Path | None) -> str:
    """生成用于程序退出后延迟清理残余数据目录和 .exe 本体的 PowerShell 脚本。"""
    lines = [
        "$ErrorActionPreference = 'SilentlyContinue'",
        "Start-Sleep -Milliseconds 1200",
        "$exePath = " + (_ps_single_quote(str(exe_path)) if exe_path else "$null"),
        "$dataDir = " + (_ps_single_quote(str(data_dir)) if data_dir else "$null"),
        "for ($i = 0; $i -lt 24; $i++) {",
        "    $done = $true",
        "    if ($exePath -and (Test-Path -LiteralPath $exePath)) {",
        "        Remove-Item -LiteralPath $exePath -Force -ErrorAction SilentlyContinue",
        "        if (Test-Path -LiteralPath $exePath) { $done = $false }",
        "    }",
        "    if ($dataDir -and (Test-Path -LiteralPath $dataDir)) {",
        "        Remove-Item -LiteralPath $dataDir -Recurse -Force -ErrorAction SilentlyContinue",
        "        if (Test-Path -LiteralPath $dataDir) { $done = $false }",
        "    }",
        "    if ($done) { break }",
        "    Start-Sleep -Milliseconds 500",
        "}",
        "if ($PSCommandPath -and (Test-Path -LiteralPath $PSCommandPath)) {",
        "    Remove-Item -LiteralPath $PSCommandPath -Force -ErrorAction SilentlyContinue",
        "}",
    ]
    return "\r\n".join(lines) + "\r\n"


def _spawn_delayed_cleanup(data_dir: Path | None, exe_path: Path | None) -> Path | None:
    """在系统临时目录写入一次性 UTF-8 BOM PowerShell 脚本并隐藏拉起执行。"""
    if not data_dir and not exe_path:
        return None
    script_path = Path(tempfile.gettempdir()) / f"hbut_campus_net_uninstall_{os.getpid()}.ps1"
    script_text = build_cleanup_script(data_dir, exe_path)
    # Windows PowerShell 5.1 读取含中文路径的 .ps1 时需要 UTF-8 BOM
    script_path.write_text(script_text, encoding="utf-8-sig")

    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "DETACHED_PROCESS", 0)
    subprocess.Popen(
        [
            "powershell.exe",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-WindowStyle",
            "Hidden",
            "-File",
            str(script_path),
        ],
        creationflags=flags,
        close_fds=True,
    )
    return script_path


def perform_uninstall(
    restore_ncsi: bool = True,
    delete_self_exe: bool = True,
) -> tuple[bool, list[str]]:
    """执行彻底卸载步骤，返回 (是否成功发起完整清理, 执行记录列表)。"""
    notes: list[str] = []

    # 1) 清除开机自启注册表项
    try:
        set_autostart(False)
        notes.append("已清除开机自启项")
    except Exception as e:
        notes.append(f"清除开机自启失败（可忽略）：{e}")

    # 2) 若曾修改过系统 NCSI 防弹窗开关，按用户选择恢复默认
    if restore_ncsi and is_portal_popup_suppressed():
        ok, msg = set_portal_popup_suppressed(False)
        if ok:
            notes.append("已恢复 Windows 默认网络探测设置（重启生效）")
        else:
            notes.append(f"系统防弹窗设置未恢复：{msg}")

    # 3) 释放日志文件锁并尝试直接清理数据目录
    data_dir = get_data_dir()
    close_log_handlers()
    shutil.rmtree(data_dir, ignore_errors=True)
    remaining_data = data_dir if data_dir.exists() else None
    if remaining_data is None:
        notes.append("已删除本地配置、加密凭据与日志目录")
    else:
        notes.append("退出后将自动删除本地配置、加密凭据与日志目录")

    # 4) 打包态自删 .exe 本体（以及兜底清理仍被占用的数据目录）
    exe_path = get_self_exe_to_delete() if delete_self_exe else None
    if exe_path:
        notes.append(f"退出后将自动删除程序文件：{exe_path.name}")
    elif delete_self_exe:
        notes.append("当前为源码运行模式，未删除源代码文件")

    if remaining_data or exe_path:
        try:
            _spawn_delayed_cleanup(remaining_data, exe_path)
        except Exception as e:
            notes.append(f"启动延迟清理失败，请手动删除残余文件：{e}")
            return False, notes

    return True, notes
