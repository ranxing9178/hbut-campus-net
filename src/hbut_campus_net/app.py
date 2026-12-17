"""统一入口：无参数启动系统托盘 GUI，带参数走命令行模式。"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import sys

from . import APP_TITLE
from .storage import log, setup_logging

_TRAY_MUTEX_NAME = "Local\\HBUTCampusNetTrayMutex"
_ERROR_ALREADY_EXISTS = 183


def _enable_dpi_awareness() -> None:
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def _attach_parent_console_if_needed() -> None:
    """当 --noconsole 打包的 exe 以 CLI 参数运行时，尝试附加父终端以便打印输出。"""
    if sys.stdout is not None:
        return
    try:
        kernel32 = ctypes.windll.kernel32
        if kernel32.AttachConsole(-1):  # ATTACH_PARENT_PROCESS
            sys.stdout = open("CONOUT$", "w", encoding="utf-8", errors="replace")
            sys.stderr = open("CONOUT$", "w", encoding="utf-8", errors="replace")
            sys.stdin = open("CONIN$", "r", encoding="utf-8", errors="replace")
    except Exception:
        pass


def _acquire_single_instance_mutex():
    kernel32 = ctypes.windll.kernel32
    kernel32.CreateMutexW.argtypes = [wt.LPVOID, wt.BOOL, wt.LPCWSTR]
    kernel32.CreateMutexW.restype = wt.HANDLE
    handle = kernel32.CreateMutexW(None, False, _TRAY_MUTEX_NAME)
    if handle and kernel32.GetLastError() == _ERROR_ALREADY_EXISTS:
        kernel32.CloseHandle(handle)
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
        ctypes.windll.user32.MessageBoxW(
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
        ctypes.windll.kernel32.CloseHandle(mutex_handle)


if __name__ == "__main__":
    sys.exit(main())
