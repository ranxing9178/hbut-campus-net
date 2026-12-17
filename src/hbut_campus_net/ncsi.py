"""Windows NCSI 主动探测开关管理（可选关闭连网自动弹出校园网登录页）。"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import winreg

from .storage import log

_NCSI_SUBKEY = r"SYSTEM\CurrentControlSet\Services\NlaSvc\Parameters\Internet"
_NCSI_VALUE = "EnableActiveProbing"

_SEE_MASK_NOCLOSEPROCESS = 0x00000040
_SW_HIDE = 0
_WAIT_OBJECT_0 = 0x00000000
_ERROR_CANCELLED = 1223


class _SHELLEXECUTEINFOW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wt.DWORD),
        ("fMask", wt.ULONG),
        ("hwnd", wt.HWND),
        ("lpVerb", wt.LPCWSTR),
        ("lpFile", wt.LPCWSTR),
        ("lpParameters", wt.LPCWSTR),
        ("lpDirectory", wt.LPCWSTR),
        ("nShow", ctypes.c_int),
        ("hInstApp", wt.HINSTANCE),
        ("lpIDList", wt.LPVOID),
        ("lpClass", wt.LPCWSTR),
        ("hkeyClass", wt.HKEY),
        ("dwHotKey", wt.DWORD),
        ("hIconOrMonitor", wt.HANDLE),
        ("hProcess", wt.HANDLE),
    ]


def is_portal_popup_suppressed() -> bool:
    """只读检查是否已关闭 Windows 连网自动弹出门户页（无需管理员权限）。

    返回 True 表示 EnableActiveProbing == 0（已关闭自动弹窗）；
    返回 False 表示 EnableActiveProbing != 0 或键不存在（Windows 默认行为）。
    """
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, _NCSI_SUBKEY, 0, winreg.KEY_READ) as key:
            val, _ = winreg.QueryValueEx(key, _NCSI_VALUE)
            return int(val) == 0
    except FileNotFoundError:
        return False
    except OSError:
        return False


def _write_ncsi_direct(value: int) -> bool:
    """尝试直接写 HKLM 注册表（当前进程已提权时免弹 UAC）。"""
    try:
        with winreg.CreateKeyEx(
            winreg.HKEY_LOCAL_MACHINE, _NCSI_SUBKEY, 0, winreg.KEY_SET_VALUE
        ) as key:
            winreg.SetValueEx(key, _NCSI_VALUE, 0, winreg.REG_DWORD, int(value))
        return True
    except PermissionError:
        return False


def _run_elevated_reg_set(value: int) -> tuple[bool, str]:
    """通过原生 ShellExecuteExW (runas) 提权调用 reg.exe 写入 HKLM 注册表。"""
    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    shell32.ShellExecuteExW.argtypes = [ctypes.POINTER(_SHELLEXECUTEINFOW)]
    shell32.ShellExecuteExW.restype = wt.BOOL
    kernel32.WaitForSingleObject.argtypes = [wt.HANDLE, wt.DWORD]
    kernel32.WaitForSingleObject.restype = wt.DWORD
    kernel32.GetExitCodeProcess.argtypes = [wt.HANDLE, ctypes.POINTER(wt.DWORD)]
    kernel32.GetExitCodeProcess.restype = wt.BOOL
    kernel32.CloseHandle.argtypes = [wt.HANDLE]
    kernel32.CloseHandle.restype = wt.BOOL

    params = f'add "HKLM\\{_NCSI_SUBKEY}" /v {_NCSI_VALUE} /t REG_DWORD /d {int(value)} /f'
    sei = _SHELLEXECUTEINFOW()
    sei.cbSize = ctypes.sizeof(_SHELLEXECUTEINFOW)
    sei.fMask = _SEE_MASK_NOCLOSEPROCESS
    sei.lpVerb = "runas"
    sei.lpFile = "reg.exe"
    sei.lpParameters = params
    sei.nShow = _SW_HIDE

    if not shell32.ShellExecuteExW(ctypes.byref(sei)):
        err = ctypes.get_last_error()
        if err == _ERROR_CANCELLED:
            return False, "已取消管理员授权，未修改系统设置。"
        return False, f"请求管理员权限失败（错误码 {err}）。"

    hproc = sei.hProcess
    if not hproc:
        return False, "未能跟踪注册表修改进程，请重试。"
    try:
        wait_res = kernel32.WaitForSingleObject(hproc, 30000)
        if wait_res != _WAIT_OBJECT_0:
            return False, "等待注册表修改完成超时。"
        exit_code = wt.DWORD(1)
        if not kernel32.GetExitCodeProcess(hproc, ctypes.byref(exit_code)):
            return False, "读取注册表修改结果失败。"
        if exit_code.value != 0:
            return False, f"reg.exe 返回错误码 {exit_code.value}。"
        return True, ""
    finally:
        kernel32.CloseHandle(hproc)


def set_portal_popup_suppressed(suppress: bool) -> tuple[bool, str]:
    """切换 Windows NCSI 主动探测开关（True=关闭自动弹登录页，False=恢复系统默认）。"""
    target_val = 0 if suppress else 1
    try:
        if not _write_ncsi_direct(target_val):
            ok, err_msg = _run_elevated_reg_set(target_val)
            if not ok:
                return False, err_msg
    except Exception as e:
        log.warning("修改 NCSI 主动探测开关失败: %s", e)
        return False, f"修改系统设置失败：{e}"

    if is_portal_popup_suppressed() != suppress:
        return False, "注册表值校验未生效，请检查安全软件是否拦截了注册表修改。"

    if suppress:
        log.info("已关闭 Windows 连网自动弹出校园网登录页（EnableActiveProbing=0）")
        return True, "已关闭连网自动弹出校园网登录页（重启电脑后生效）。"
    log.info("已恢复 Windows 默认网络探测设置（EnableActiveProbing=1）")
    return True, "已恢复 Windows 默认设置（重启电脑后生效）。"
