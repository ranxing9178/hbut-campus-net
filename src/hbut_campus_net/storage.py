"""本地数据目录管理、Windows DPAPI 凭据加密、配置读写与安全轮转日志。"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import json
import logging
import logging.handlers
import os
import sys
import tempfile
from pathlib import Path

from . import APP_NAME

log = logging.getLogger("campus")

DEFAULT_CONFIG: dict = {
    "_说明": "portal_host 留空则自动从网关重定向里发现；service 可选 default(校园网)/DX(电信)/LT(联通)/YD(移动)，留空自动探测；wifi_ssid 为空则不自动连 Wi-Fi",
    "portal_host": "172.16.54.18",
    "service": "",
    "wifi_ssid": "",
    "probe_url": "http://connect.rom.miui.com/generate_204",
    "fallback_probe_url": "http://www.msftconnecttest.com/connecttest.txt",
    "check_interval": 180,
    "bind_ip": "",
    "timeout": 10,
}


def get_data_dir() -> Path:
    """返回用户数据目录，默认 %LOCALAPPDATA%\\HBUT-Campus-Net。"""
    override = (os.environ.get("HBUT_CAMPUS_NET_DIR") or "").strip()
    if override:
        data_dir = Path(override)
    else:
        local_app_data = os.environ.get("LOCALAPPDATA")
        if local_app_data:
            data_dir = Path(local_app_data) / APP_NAME
        else:
            data_dir = Path.home() / f".{APP_NAME.lower()}"
    data_dir.mkdir(parents=True, exist_ok=True)
    return data_dir


def get_config_path() -> Path:
    return get_data_dir() / "config.json"


def get_cred_path() -> Path:
    return get_data_dir() / "credential.bin"


def get_log_path() -> Path:
    return get_data_dir() / "campus_login.log"


def get_portal_cache_path() -> Path:
    return get_data_dir() / "last_portal.txt"


def get_watch_lock_path() -> Path:
    return get_data_dir() / "watch.lock"


def get_session_path() -> Path:
    return get_data_dir() / "last_session.json"


def atomic_write_bytes(path: Path, data: bytes) -> None:
    """同目录临时文件 + os.replace 原子落盘，防止断电/强退导致配置或凭据半截损坏。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            dir=str(path.parent),
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as fp:
            tmp_path = fp.name
            fp.write(data)
            fp.flush()
        os.replace(tmp_path, path)
        tmp_path = None
    finally:
        if tmp_path:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass


def atomic_write_text(path: Path, text: str, encoding: str = "utf-8") -> None:
    atomic_write_bytes(path, text.encode(encoding))


def save_last_session(base: str, user_index: str) -> None:
    if not base or not user_index:
        return
    try:
        atomic_write_text(
            get_session_path(),
            json.dumps({"base": base, "userIndex": user_index}, ensure_ascii=False),
        )
    except Exception as e:
        log.debug("保存会话信息失败: %s", e)


def load_last_session() -> dict | None:
    p = get_session_path()
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return None


def clear_last_session() -> None:
    p = get_session_path()
    try:
        if p.exists():
            p.unlink()
    except Exception as e:
        log.debug("清理会话信息失败: %s", e)


# ---------------------------------------------------------------- 日志
class _SafeRotatingFileHandler(logging.handlers.RotatingFileHandler):
    """Windows 下多进程共享日志时，轮转可能遇到 PermissionError，捕获后跳过本次切分。"""

    def doRollover(self) -> None:
        try:
            super().doRollover()
        except (PermissionError, OSError):
            pass


def setup_logging(verbose: bool = False) -> None:
    if log.handlers:
        if verbose:
            for h in log.handlers:
                h.setLevel(logging.DEBUG)
        return
    log.setLevel(logging.DEBUG)
    fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s", "%Y-%m-%d %H:%M:%S")

    fh = _SafeRotatingFileHandler(
        get_log_path(), maxBytes=512 * 1024, backupCount=3, encoding="utf-8"
    )
    fh.setFormatter(fmt)
    fh.setLevel(logging.DEBUG if verbose else logging.INFO)
    log.addHandler(fh)

    # --noconsole / pythonw.exe 下 sys.stdout 为 None，不能加 StreamHandler
    if sys.stdout is not None:
        sh = logging.StreamHandler(sys.stdout)
        sh.setFormatter(fmt)
        sh.setLevel(logging.DEBUG if verbose else logging.INFO)
        log.addHandler(sh)


# ---------------------------------------------------------------- DPAPI
class _BLOB(ctypes.Structure):
    _fields_ = [("cbData", wt.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]


_crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
CRYPTPROTECT_UI_FORBIDDEN = 0x1

_crypt32.CryptProtectData.argtypes = [
    ctypes.POINTER(_BLOB),
    wt.LPCWSTR,
    ctypes.POINTER(_BLOB),
    wt.LPVOID,
    wt.LPVOID,
    wt.DWORD,
    ctypes.POINTER(_BLOB),
]
_crypt32.CryptProtectData.restype = wt.BOOL

_crypt32.CryptUnprotectData.argtypes = [
    ctypes.POINTER(_BLOB),
    ctypes.POINTER(wt.LPWSTR),
    ctypes.POINTER(_BLOB),
    wt.LPVOID,
    wt.LPVOID,
    wt.DWORD,
    ctypes.POINTER(_BLOB),
]
_crypt32.CryptUnprotectData.restype = wt.BOOL

_kernel32.LocalFree.argtypes = [wt.HLOCAL]
_kernel32.LocalFree.restype = wt.HLOCAL


def _blob_to_bytes(blob: _BLOB) -> bytes:
    if not blob.cbData or not blob.pbData:
        return b""
    return ctypes.string_at(blob.pbData, blob.cbData)


def _bytes_to_blob(data: bytes) -> tuple[_BLOB, ctypes.Array[ctypes.c_char]]:
    buf = ctypes.create_string_buffer(data, max(1, len(data)))
    blob = _BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    return blob, buf


def dpapi_protect(data: bytes) -> bytes:
    """用当前用户的 Windows DPAPI 密钥加密，换机器/换用户无法解开。"""
    blob_in, _keep_alive = _bytes_to_blob(data)
    blob_out = _BLOB()
    ok = _crypt32.CryptProtectData(
        ctypes.byref(blob_in),
        None,
        None,
        None,
        None,
        CRYPTPROTECT_UI_FORBIDDEN,
        ctypes.byref(blob_out),
    )
    if not ok:
        raise OSError(f"CryptProtectData 失败: {ctypes.get_last_error()}")
    try:
        return _blob_to_bytes(blob_out)
    finally:
        if blob_out.pbData:
            _kernel32.LocalFree(ctypes.cast(blob_out.pbData, wt.HLOCAL))


def dpapi_unprotect(data: bytes) -> bytes:
    blob_in, _keep_alive = _bytes_to_blob(data)
    blob_out = _BLOB()
    ok = _crypt32.CryptUnprotectData(
        ctypes.byref(blob_in),
        None,
        None,
        None,
        None,
        CRYPTPROTECT_UI_FORBIDDEN,
        ctypes.byref(blob_out),
    )
    if not ok:
        raise OSError(f"CryptUnprotectData 失败: {ctypes.get_last_error()}")
    try:
        return _blob_to_bytes(blob_out)
    finally:
        if blob_out.pbData:
            _kernel32.LocalFree(ctypes.cast(blob_out.pbData, wt.HLOCAL))


# ---------------------------------------------------------------- 配置与凭据
def load_config() -> dict:
    cfg = dict(DEFAULT_CONFIG)
    cfg_path = get_config_path()
    if cfg_path.exists():
        try:
            cfg.update(json.loads(cfg_path.read_text(encoding="utf-8")))
        except Exception as e:
            log.warning("config.json 解析失败，使用默认值: %s", e)
    else:
        save_config(cfg)
        log.info("已生成默认配置: %s", cfg_path)
    return cfg


def save_config(cfg: dict) -> None:
    cfg_path = get_config_path()
    atomic_write_text(cfg_path, json.dumps(cfg, ensure_ascii=False, indent=2))


def load_credentials() -> dict | None:
    cred_path = get_cred_path()
    if not cred_path.exists():
        return None
    try:
        raw = dpapi_unprotect(cred_path.read_bytes())
        obj = json.loads(raw.decode("utf-8"))
        obj.setdefault("username", "")
        obj.setdefault("password", "")
        obj.setdefault("operatorUserId", "")
        obj.setdefault("operatorPwd", "")
        if not obj["username"]:
            return None
        return obj
    except Exception as e:
        log.error("凭据读取失败（可能换了机器/用户）: %s", e)
        return None


def save_credentials(cred: dict) -> None:
    payload = json.dumps(cred, ensure_ascii=False).encode("utf-8")
    cred_path = get_cred_path()
    atomic_write_bytes(cred_path, dpapi_protect(payload))
    log.info("凭据已加密保存: %s", cred_path)
