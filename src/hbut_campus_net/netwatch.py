"""Windows 网络地址变化事件监听（基于 iphlpapi.NotifyAddrChange，零第三方依赖）。

当插入网线、连接 Wi-Fi 或从休眠唤醒导致本机 IP / 网卡变化时，
在去抖延迟后立即触发回调，实现秒级自动重连，无需干等保活轮询间隔。
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import threading
from typing import Callable

from .storage import log

_iphlpapi = ctypes.WinDLL("iphlpapi", use_last_error=True)
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

_WAIT_OBJECT_0 = 0x00000000
_WAIT_TIMEOUT = 0x00000102
_ERROR_IO_PENDING = 997


class _OVERLAPPED(ctypes.Structure):
    _fields_ = [
        ("Internal", ctypes.c_void_p),
        ("InternalHigh", ctypes.c_void_p),
        ("Offset", wt.DWORD),
        ("OffsetHigh", wt.DWORD),
        ("hEvent", wt.HANDLE),
    ]


_kernel32.CreateEventW.argtypes = [wt.LPVOID, wt.BOOL, wt.BOOL, wt.LPCWSTR]
_kernel32.CreateEventW.restype = wt.HANDLE
_kernel32.ResetEvent.argtypes = [wt.HANDLE]
_kernel32.ResetEvent.restype = wt.BOOL
_kernel32.WaitForSingleObject.argtypes = [wt.HANDLE, wt.DWORD]
_kernel32.WaitForSingleObject.restype = wt.DWORD
_kernel32.CloseHandle.argtypes = [wt.HANDLE]
_kernel32.CloseHandle.restype = wt.BOOL

_iphlpapi.NotifyAddrChange.argtypes = [
    ctypes.POINTER(wt.HANDLE),
    ctypes.POINTER(_OVERLAPPED),
]
_iphlpapi.NotifyAddrChange.restype = wt.DWORD
_iphlpapi.CancelIPChangeNotify.argtypes = [ctypes.POINTER(_OVERLAPPED)]
_iphlpapi.CancelIPChangeNotify.restype = wt.BOOL


class NetworkChangeWatcher:
    """后台监听 Windows IP 地址表变化，并带去抖动回调。"""

    def __init__(self, on_change: Callable[[], None], debounce_sec: float = 2.5):
        self._on_change = on_change
        self._debounce_sec = max(0.5, debounce_sec)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._pending_timer: threading.Timer | None = None
        self._timer_lock = threading.Lock()

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._loop, name="NetworkChangeWatcher", daemon=True
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        with self._timer_lock:
            if self._pending_timer:
                self._pending_timer.cancel()
                self._pending_timer = None

    def _schedule_callback(self) -> None:
        with self._timer_lock:
            if self._pending_timer:
                self._pending_timer.cancel()
            if self._stop.is_set():
                return
            t = threading.Timer(self._debounce_sec, self._fire)
            t.daemon = True
            self._pending_timer = t
            t.start()

    def _fire(self) -> None:
        if self._stop.is_set():
            return
        try:
            log.info("检测到网卡/IP 变化，立即触发一次网络状态检测")
            self._on_change()
        except Exception as e:
            log.debug("网络变化回调异常: %s", e)

    def _loop(self) -> None:
        h_event = _kernel32.CreateEventW(None, True, False, None)
        if not h_event:
            log.warning("创建网络监听事件失败，将仅依赖定时保活")
            return
        log.info("网络变化事件监听已启动（插网/唤醒秒级响应）")
        try:
            while not self._stop.is_set():
                _kernel32.ResetEvent(h_event)
                ov = _OVERLAPPED()
                ov.hEvent = h_event
                handle = wt.HANDLE()
                rc = _iphlpapi.NotifyAddrChange(ctypes.byref(handle), ctypes.byref(ov))
                if rc not in (0, _ERROR_IO_PENDING):
                    log.debug("NotifyAddrChange 返回 %s，30 秒后重试", rc)
                    if self._stop.wait(30):
                        break
                    continue

                io_pending = rc == _ERROR_IO_PENDING
                try:
                    if rc == 0:
                        self._schedule_callback()
                        continue

                    # 用 1 秒超时轮询等待，确保 stop() 能及时退出
                    while not self._stop.is_set():
                        wait_res = _kernel32.WaitForSingleObject(h_event, 1000)
                        if wait_res == _WAIT_OBJECT_0:
                            io_pending = False
                            self._schedule_callback()
                            break
                        if wait_res != _WAIT_TIMEOUT:
                            break
                finally:
                    # 必须在 ov 离开作用域或 h_event 关闭前撤销仍挂起的内核异步请求，防止悬垂指针写坏内存
                    if io_pending:
                        try:
                            _iphlpapi.CancelIPChangeNotify(ctypes.byref(ov))
                        except Exception:
                            pass

                if self._stop.is_set():
                    break
        except Exception as e:
            log.warning("网络变化监听异常退出（保活仍继续）: %s", e)
        finally:
            _kernel32.CloseHandle(h_event)
