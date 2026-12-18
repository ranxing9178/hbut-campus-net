"""统一入口：无参数启动系统托盘 GUI，带参数走命令行模式。"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import sys

from . import APP_TITLE
from .storage import log, setup_logging

_TRAY_MUTEX_NAME = "Local\\HBUTCampusNetTrayMutex"
_ERROR_ALREADY_EXISTS = 183
_ATTACH_PARENT_PROCESS = 0xFFFFFFFF

_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_kernel32.AttachConsole.argtypes = [wt.DWORD]
_kernel32.AttachConsole.restype = wt.BOOL
_kernel32.CreateMutexW.argtypes = [wt.LPVOID, wt.BOOL, wt.LPCWSTR]
_kernel32.CreateMutexW.restype = wt.HANDLE
_kernel32.CloseHandle.argtypes = [wt.HANDLE]
_kernel32.CloseHandle.restype = wt.BOOL

_user32 = ctypes.WinDLL("user32", use_last_error=True)
_user32.MessageBoxW.argtypes = [wt.HWND, wt.LPCWSTR, wt.LPCWSTR, wt.UINT]
_user32.MessageBoxW.restype = ctypes.c_int


def _enable_dpi_awareness() -> None:
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            _user32.SetProcessDPIAware()
        except Exception:
            pass


def _attach_parent_console_if_needed() -> None:
    """当 --noconsole 打包的 exe 以 CLI 参数运行时，尝试附加父终端以便打印输出。"""
    if sys.stdout is not None:
        return
    try:
        if _kernel32.AttachConsole(_ATTACH_PARENT_PROCESS):
            sys.stdout = open("CONOUT$", "w", encoding="utf-8", errors="replace")
            sys.stderr = open("CONOUT$", "w", encoding="utf-8", errors="replace")
            sys.stdin = open("CONIN$", "r", encoding="utf-8", errors="replace")
    except Exception:
        pass


def _acquire_single_instance_mutex():
    ctypes.set_last_error(0)
    handle = _kernel32.CreateMutexW(None, False, _TRAY_MUTEX_NAME)
    err = ctypes.get_last_error()
    if handle and err == _ERROR_ALREADY_EXISTS:
        _kernel32.CloseHandle(handle)
        return None
    return handle


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if args:
        _attach_parent_console_if_needed()
        from .cli import run_cli

        return run_cli(args)

    # 无参数 -> 图形托盘模式
    _enable_dpi_awareness()
    setup_logging(verbose=False)

    mutex_handle = _acquire_single_instance_mutex()
    if mutex_handle is None:
        _user32.MessageBoxW(
            None,
            f"{APP_TITLE} 已在右下角系统托盘运行中，无需重复打开。",
            APP_TITLE,
            0x40,  # MB_ICONINFORMATION
        )
        return 0

    try:
        log.info("启动图形托盘模式")
        from .gui.tray import TrayApp

        return TrayApp().run()
    finally:
        if mutex_handle:
            _kernel32.CloseHandle(mutex_handle)


if __name__ == "__main__":
    sys.exit(main())
