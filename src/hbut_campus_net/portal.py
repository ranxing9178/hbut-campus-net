"""锐捷 ePortal 校园网核心协议：禁代理 HTTP、三态探活、302 发现、getServices、登录与跨进程锁。"""
from __future__ import annotations

import contextlib
import ctypes
import ctypes.wintypes as wt
import functools
import http.client
import json
import re
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
from http.cookiejar import CookieJar

from .rsa_encrypt import encrypt_operator_password, encrypt_password
from .storage import (
    atomic_write_text,
    clear_last_session,
    get_portal_cache_path,
    load_last_session,
    log,
    save_config,
    save_last_session,
)

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36 Edg/131.0.0.0"
)

PORTAL_MARKERS = ("eportal", "wlanuserip", "InterFace.do")

# 明确属于账号/密码/锁定/验证码类硬错误，遇到后必须立即停手，绝不换其它 service 重试。
AUTH_ERROR_HINTS = (
    "密码错误",
    "密码不正确",
    "认证失败",
    "用户不存在",
    "账号不存在",
    "锁定",
    "黑名单",
    "验证码",
)

# 网关在选择“非默认服务”但账号没绑该运营商时会回这类错。
# 仅在不含硬认证错误且命中未绑定提示时，才安全换下一个 service 重试。
SERVICE_BIND_HINTS = ("未绑定", "没有绑定", "未开通", "无此服务")


def is_service_bind_error(msg: str) -> bool:
    """判断网关报错是否仅因该运营商 service 未绑定（可安全换下一个候选）。"""
    if not msg:
        return False
    if any(h in msg for h in AUTH_ERROR_HINTS):
        return False
    return any(h in msg for h in SERVICE_BIND_HINTS)

SERVICE_OPTIONS: list[tuple[str, str]] = [
    ("", "自动探测（推荐）"),
    ("default", "校园网（默认）"),
    ("DX", "电信 (DX)"),
    ("LT", "联通 (LT)"),
    ("YD", "移动 (YD)"),
]

# ---------------------------------------------------------------- 跨进程互斥锁
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_kernel32.CreateMutexW.argtypes = [wt.LPVOID, wt.BOOL, wt.LPCWSTR]
_kernel32.CreateMutexW.restype = wt.HANDLE
_kernel32.WaitForSingleObject.argtypes = [wt.HANDLE, wt.DWORD]
_kernel32.WaitForSingleObject.restype = wt.DWORD
_kernel32.ReleaseMutex.argtypes = [wt.HANDLE]
_kernel32.ReleaseMutex.restype = wt.BOOL
_kernel32.CloseHandle.argtypes = [wt.HANDLE]
_kernel32.CloseHandle.restype = wt.BOOL

# 与原版脚本共用同一互斥锁名，确保新旧程序不会并发提交登录
_LOGIN_MUTEX_NAME = "Local\\CampusNetLoginMutex"
_WAIT_OBJECT_0 = 0x00000000
_WAIT_ABANDONED = 0x00000080


@contextlib.contextmanager
def login_mutex(timeout_ms: int = 15000):
    """跨进程登录互斥锁，防止手动登录与后台保活同时提交认证。"""
    handle = _kernel32.CreateMutexW(None, False, _LOGIN_MUTEX_NAME)
    if not handle:
        yield True
        return
    acquired = False
    try:
        res = _kernel32.WaitForSingleObject(handle, timeout_ms)
        acquired = res in (_WAIT_OBJECT_0, _WAIT_ABANDONED)
        yield acquired
    finally:
        if acquired:
            _kernel32.ReleaseMutex(handle)
        _kernel32.CloseHandle(handle)


# ---------------------------------------------------------------- HTTP 会话
class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """禁止自动跟随重定向，让 3xx 原样暴露出来（探针靠 Location 发现门户）。"""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class _BindHTTPHandler(urllib.request.HTTPHandler):
    """把 HTTP 的 TCP 源地址绑定到指定网卡 IP（解决双网卡/双默认路由问题）。"""

    def __init__(self, source_ip: str):
        super().__init__()
        self.source_ip = source_ip

    def http_open(self, req):
        factory = functools.partial(
            http.client.HTTPConnection, source_address=(self.source_ip, 0)
        )
        return self.do_open(factory, req)


class _BindHTTPSHandler(urllib.request.HTTPSHandler):
    """把 HTTPS 的 TCP 源地址绑定到指定网卡 IP。"""

    def __init__(self, source_ip: str):
        super().__init__()
        self.source_ip = source_ip

    def https_open(self, req):
        factory = functools.partial(
            http.client.HTTPSConnection, source_address=(self.source_ip, 0)
        )
        return self.do_open(factory, req, context=self._context)


class Portal:
    """一次登录会话：保持 Cookie，强制禁用系统代理。"""

    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.timeout = int(cfg.get("timeout", 10))
        bind_ip = (cfg.get("bind_ip") or "").strip()

        def build(follow: bool):
            handlers: list = [
                urllib.request.ProxyHandler({}),  # 强制绕过系统代理（兼容 Clash/Steam++）
                urllib.request.HTTPCookieProcessor(CookieJar()),
            ]
            if not follow:
                handlers.append(_NoRedirectHandler)
            if bind_ip:
                handlers.append(_BindHTTPHandler(bind_ip))
                handlers.append(_BindHTTPSHandler(bind_ip))
            return urllib.request.build_opener(*handlers)

        self.opener = build(follow=True)
        self.probe_opener = build(follow=False)
        if bind_ip:
            log.debug("源地址绑定: %s", bind_ip)

    def request(
        self,
        url: str,
        data: bytes | None = None,
        referer: str | None = None,
        follow_redirect: bool = True,
        extra_headers: dict | None = None,
    ) -> tuple[int, dict, bytes]:
        headers = {
            "User-Agent": UA,
            "Accept": "*/*",
            "Accept-Language": "zh-CN,zh;q=0.9",
        }
        if referer:
            headers["Referer"] = referer
        if data is not None:
            headers["Content-Type"] = "application/x-www-form-urlencoded; charset=UTF-8"
            headers["X-Requested-With"] = "XMLHttpRequest"
        if extra_headers:
            headers.update(extra_headers)

        req = urllib.request.Request(
            url, data=data, headers=headers, method="POST" if data is not None else "GET"
        )
        opener = self.opener if follow_redirect else self.probe_opener

        try:
            with opener.open(req, timeout=self.timeout) as resp:
                return resp.status, dict(resp.headers), resp.read()
        except urllib.error.HTTPError as e:
            return e.code, dict(e.headers or {}), e.read() if e.fp else b""


def decode_bytes(raw: bytes) -> str:
    for enc in ("utf-8", "gbk", "gb18030"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def parse_json(raw: bytes):
    text = decode_bytes(raw).strip()
    if not text:
        return None
    try:
        return json.loads(text)
    except Exception:
        i = text.find("{")
        if i >= 0:
            try:
                return json.loads(text[i:])
            except Exception:
                return None
    return None


def enc(s: str) -> str:
    """等价于 JS encodeURIComponent。"""
    return urllib.parse.quote(str(s), safe="-_.!~*'()")


def mask_secret(s: str) -> str:
    if not s:
        return "(空)"
    if len(s) <= 2:
        return s[0] + "*" * (len(s) - 1)
    return s[0] + "*" * (len(s) - 2) + s[-1]


# ---------------------------------------------------------------- 探活与门户发现
def probe(portal: Portal, cfg: dict) -> tuple[str, str | None]:
    """三态探活，返回 (状态, 未认证时发现的门户 URL)。

    状态取值：
      - "online"      : 外网探针返回 200/204，确认在线
      - "portal"      : 被校园网网关重定向或页面命中门户特征，需要认证
      - "unreachable" : 所有探针均异常或无法判断（物理断网、切网中、DNS 不可用等）
    """
    for key in ("probe_url", "fallback_probe_url"):
        url = cfg.get(key) or ""
        if not url:
            continue
        try:
            status, headers, body = portal.request(url, follow_redirect=False)
        except Exception as e:
            log.debug("探针 %s 异常: %s", url, e)
            continue

        loc = headers.get("Location") or headers.get("location") or ""
        text = decode_bytes(body)[:4000].lower()

        if status in (301, 302, 303, 307, 308) and loc:
            if any(m.lower() in loc.lower() for m in PORTAL_MARKERS):
                log.info("检测到未认证，网关重定向 -> %s", loc)
                return "portal", loc
            log.debug("探针 %s 重定向到非门户地址: %s", url, loc)
            continue

        if any(m.lower() in text for m in PORTAL_MARKERS):
            log.info("检测到未认证（页面内容命中门户特征）: %s", url)
            return "portal", _extract_portal_url(text) or None

        if status in (200, 204):
            log.debug("探针 %s -> %s，判定在线", url, status)
            return "online", None

    log.debug("所有探针均无法判断网络状态")
    return "unreachable", None


def _extract_portal_url(text: str) -> str | None:
    m = re.search(r"https?://[\d.]+[:\d]*/eportal/[^\s\"'<>]+", text)
    return m.group(0) if m else None


def _local_ip(host: str) -> str | None:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect((host, 80))
            return s.getsockname()[0]
        finally:
            s.close()
    except Exception:
        return None


def _save_portal_url(url: str) -> None:
    try:
        atomic_write_text(get_portal_cache_path(), url)
    except Exception as e:
        log.debug("缓存门户地址失败: %s", e)


def _load_cached_portal_url(host: str) -> str | None:
    cache_path = get_portal_cache_path()
    if not cache_path.exists():
        return None
    try:
        url = cache_path.read_text(encoding="utf-8").strip()
    except Exception:
        return None
    if "eportal" not in url:
        return None
    ip = _local_ip(host)
    if ip:
        url = re.sub(r"(wlanuserip=)[^&]*", lambda m: m.group(1) + ip, url)
    return url or None


def discover_portal_url(portal: Portal, cfg: dict, known_url: str | None = None) -> str:
    if known_url:
        _save_portal_url(known_url)
        return known_url

    state, url = probe(portal, cfg)
    if url:
        _save_portal_url(url)
        return url

    host = (cfg.get("portal_host") or "").strip()
    if host:
        cached = _load_cached_portal_url(host)
        if cached:
            log.warning("当前无重定向（状态=%s），用缓存的门户地址重建 queryString", state)
            return cached
        log.warning("未从重定向发现门户地址，退回配置的 portal_host=%s", host)
        return f"http://{host}/eportal/index.jsp"
    raise RuntimeError("无法发现门户地址：探针没有重定向，且未配置 portal_host")


def split_query(portal_url: str) -> tuple[str, str]:
    p = urllib.parse.urlsplit(portal_url)
    base = f"{p.scheme}://{p.netloc}"
    return base, p.query


def extract_query_param(raw_query: str, name: str) -> str:
    """复刻网关前端 getQueryStringByName(name)：不区分大小写取原始参数值。"""
    if not raw_query or not name:
        return ""
    m = re.search(rf"(?:^|[?&]){re.escape(name)}=([^&]+)", raw_query, flags=re.I)
    return m.group(1) if m else ""


# ---------------------------------------------------------------- 接入服务探测
def fetch_service_config(portal: Portal, base: str, raw_query: str, index_url: str):
    """调 getServices，拿到默认 service 值和完整服务列表。"""
    url = f"{base}/eportal/InterFace.do?method=getServices&queryString={enc(raw_query)}"
    try:
        status, _, raw = portal.request(url, data=b"", referer=index_url)
    except Exception as e:
        log.debug("getServices 请求异常: %s", e)
        return None, []

    obj = parse_json(raw)
    if not obj:
        log.debug("getServices 无有效 JSON: HTTP %s %r", status, decode_bytes(raw)[:120])
        return None, []

    html = obj.get("defaultService") or ""
    default_value = None
    m = re.search(r"""id=['"]net_access_type['"][^>]*?value=['"]([^'"]*)['"]""", html)
    if m:
        default_value = m.group(1)

    svc_list: list = []
    sj = obj.get("serviceJson")
    if sj:
        try:
            svc_list = json.loads(sj) if isinstance(sj, str) else sj
        except Exception:
            svc_list = []

    log.debug(
        "getServices: 默认 service=%r, 可选=%s",
        default_value,
        [s.get("serviceName") for s in svc_list if isinstance(s, dict)],
    )
    return default_value, svc_list


def service_candidates(cfg: dict, discovered: str | None, svc_list: list) -> list[str]:
    """候选 service 顺序：用户配置 → 网关默认值 → 服务列表 → 空串。"""
    order: list[str] = []

    def add(v):
        if v is None:
            return
        v = str(v)
        if v not in order:
            order.append(v)

    configured = (cfg.get("service") or "").strip()
    if configured:
        add(configured)
    add(discovered)
    for item in svc_list:
        if isinstance(item, dict):
            add(item.get("serviceName"))
    add("")
    return order


# ---------------------------------------------------------------- 登录与注销
def wait_online(
    portal: Portal, cfg: dict, attempts: int = 3, delay: float = 2.0
) -> tuple[bool, str | None]:
    for i in range(attempts):
        if i:
            time.sleep(delay)
        state, _ = probe(portal, cfg)
        if state == "online":
            return True, None
    return False, None


def _remember_service(cfg: dict, service: str) -> None:
    if (cfg.get("service") or "") == service:
        return
    try:
        cfg["service"] = service
        save_config(cfg)
        log.info("已把可用 service=%r 写回 config.json", service)
    except Exception as e:
        log.debug("回写 config 失败（不影响本次登录）: %s", e)


def do_login(
    portal: Portal, cfg: dict, cred: dict, portal_url: str | None = None
) -> tuple[int, str]:
    """执行一次校园网登录，返回 (退出码, 可读提示)。

    退出码约定：
      0: 成功并已确认联网（或本就在线）
      1: 认证被拒（密码错误等，禁止重试）
      2: 配置或加密参数错误
      3: 网关开启了图形验证码（不支持，禁止重试）
      4: 所有候选运营商服务均提示未绑定
      5: 网络/门户临时异常（可重试）
      6: 网关返回成功但连通性探针仍被拦截（假成功，需退避或人工检查）
    """
    username = cred["username"]
    password = cred["password"]
    operator_user = cred.get("operatorUserId", "")
    operator_pwd = cred.get("operatorPwd", "")

    try:
        portal_url = discover_portal_url(portal, cfg, known_url=portal_url)
    except Exception as e:
        log.error("发现门户地址失败: %s", e)
        return 5, str(e)

    base, raw_query = split_query(portal_url)
    if not raw_query:
        msg = f"门户 URL 里没有 queryString，无法登录: {portal_url}"
        log.error(msg)
        return 5, msg
    log.info("门户地址: %s", portal_url)

    index_url = f"{base}/eportal/index.jsp?{raw_query}"

    # 1) 获取 JSESSIONID
    status, _, _ = portal.request(index_url, referer=index_url)
    if status != 200:
        msg = f"打开登录页失败: HTTP {status}"
        log.error(msg)
        return 5, msg

    # 2) pageInfo 取网关配置（验证码开关 / RSA 公钥）
    pageinfo_body = f"queryString={enc(raw_query)}".encode()
    status, _, raw = portal.request(
        f"{base}/eportal/InterFace.do?method=pageInfo",
        data=pageinfo_body,
        referer=index_url,
    )
    info = parse_json(raw)
    if not info:
        msg = f"pageInfo 返回无法解析: HTTP {status}"
        log.error("%s %r", msg, decode_bytes(raw)[:200])
        return 5, msg

    valid_code_url = (info.get("validCodeUrl") or "").strip()
    if valid_code_url:
        msg = "网关开启了图形验证码，已立即停止尝试以防锁号，请在浏览器手动登录。"
        log.error("%s (validCodeUrl=%s)", msg, valid_code_url)
        return 3, msg

    encrypt_on = str(info.get("passwordEncrypt", "false")).lower() == "true"
    modulus = info.get("publicKeyModulus") or ""
    exponent = info.get("publicKeyExponent") or "10001"
    log.info("网关配置: passwordEncrypt=%s, 验证码=%s", encrypt_on, bool(valid_code_url))

    # 3) 密码加密（主密码按网关 pc_login_bch.js 规则拼接 '>mac'，缺失兜底 '111111111'）
    query_mac = extract_query_param(raw_query, "mac") or None
    if encrypt_on:
        if not modulus:
            msg = "网关要求加密密码但未返回公钥"
            log.error(msg)
            return 2, msg
        try:
            pwd_field = encrypt_password(password, modulus, exponent, mac=query_mac)
        except NotImplementedError as e:
            log.error("%s", e)
            return 2, str(e)
        pwd_encrypt_flag = "true"
        log.info("密码已 RSA 加密（%d hex 字符）", len(pwd_field))
    else:
        pwd_field = password
        pwd_encrypt_flag = "false"
        log.info("网关未启用密码加密，按明文提交")

    # 4) 运营商额外密码（网关前端直接 encryptedPassword(operatorPwd)，不拼 '>mac'）
    op_pwd_field = ""
    if operator_pwd:
        if encrypt_on:
            try:
                op_pwd_field = encrypt_operator_password(operator_pwd, modulus, exponent)
            except NotImplementedError as e:
                log.error("运营商密码无法加密: %s", e)
                return 2, str(e)
        else:
            op_pwd_field = operator_pwd

    # 5) 探测接入服务
    discovered, svc_list = fetch_service_config(portal, base, raw_query, index_url)
    candidates = service_candidates(cfg, discovered, svc_list)
    log.info("接入服务候选顺序: %s", candidates)

    last_msg = ""
    got_response = False
    for idx, service in enumerate(candidates, 1):
        content = "&".join(
            [
                f"userId={enc(enc(username))}",
                f"password={enc(enc(pwd_field))}",
                f"service={enc(enc(service))}",
                f"queryString={enc(enc(raw_query))}",
                f"operatorPwd={enc(enc(op_pwd_field))}",
                f"operatorUserId={enc(enc(operator_user))}",
                "validcode=",
                f"passwordEncrypt={enc(enc(pwd_encrypt_flag))}",
            ]
        )

        try:
            status, _, raw = portal.request(
                f"{base}/eportal/InterFace.do?method=login",
                data=content.encode("utf-8"),
                referer=index_url,
            )
        except Exception as e:
            log.warning("service=%r 提交异常: %s: %s", service, type(e).__name__, e)
            continue

        got_response = True
        result = parse_json(raw)
        text = decode_bytes(raw).strip()
        if not result:
            msg = f"登录响应无法解析: HTTP {status}"
            log.error("%s %r", msg, text[:300])
            return 5, msg

        r = str(result.get("result", "")).lower()
        msg = result.get("message") or result.get("msg") or ""
        last_msg = msg
        log.info(
            "[%d/%d] service=%r -> result=%s message=%s",
            idx,
            len(candidates),
            service,
            r or "(空)",
            msg,
        )

        if r == "success":
            user_index = str(result.get("userIndex") or "")
            if user_index:
                save_last_session(base, user_index)
            ok, _ = wait_online(portal, cfg, attempts=5, delay=2.0)
            if ok:
                _remember_service(cfg, service)
                log.info("登录成功，连通性确认通过")
                return 0, "登录成功，已联网"

            # 假成功诊断：记录网关响应关键字段及 getOnlineUserInfo（不记录密码）
            extra_keys = {
                k: v
                for k, v in result.items()
                if k in ("result", "message", "msg", "keepaliveInterval", "forwordurl", "validCodeUrl")
            }
            log.warning(
                "网关返回 success 但连续 5 次探活仍未连通，响应摘要=%s has_userIndex=%s",
                extra_keys,
                bool(user_index),
            )
            if user_index:
                _log_online_user_info(portal, base, user_index, index_url)
            return (
                6,
                "网关返回成功，但外网仍被拦截（可能存在旧会话卡死、设备数超限或运营商侧异常）",
            )

        low = msg.lower()
        if "已在线" in msg or "already" in low or r == "online":
            _remember_service(cfg, service)
            log.info("当前已处于在线状态")
            return 0, "当前已在线"

        if is_service_bind_error(msg):
            log.warning("该 service 未绑定运营商，换下一个候选")
            continue

        fail_msg = msg or text[:200] or "登录被网关拒绝"
        if "欠费" in fail_msg:
            fail_msg += "（提示：湖工大校园网提示「欠费」往往不是真欠费，而是运营商选错，请切换电信/联通/移动/默认校园网后重试）"
        log.error("登录失败（不再尝试其它 service）: %s", fail_msg)
        return 1, fail_msg

    if not got_response:
        msg = "所有候选 service 均无响应（可能网络尚未就绪）"
        log.error(msg)
        return 5, msg

    msg = f"所有候选运营商均提示未绑定（最后提示：{last_msg}），请检查运营商选择或填写运营商额外账号。"
    log.error(msg)
    return 4, msg


def _log_online_user_info(portal: Portal, base: str, user_index: str, referer: str) -> None:
    """假成功时辅助查询 getOnlineUserInfo，帮助判断网关侧会话状态（脱敏记录）。"""
    try:
        body = f"userIndex={enc(user_index)}".encode("utf-8")
        status, _, raw = portal.request(
            f"{base}/eportal/InterFace.do?method=getOnlineUserInfo",
            data=body,
            referer=referer,
        )
        info = parse_json(raw)
        if not info:
            log.warning("getOnlineUserInfo 无法解析: HTTP %s", status)
            return
        summary = {
            k: info.get(k)
            for k in ("result", "message", "service", "userIp", "onlineTime", "accountFee", "maxFlow")
            if k in info
        }
        log.warning("getOnlineUserInfo 诊断摘要: %s", summary)
    except Exception as e:
        log.debug("getOnlineUserInfo 查询异常: %s", e)


def resolve_portal_home_url(
    cfg: dict, portal: Portal | None = None
) -> tuple[str | None, str]:
    """解析适合学生在浏览器打开的校园网门户地址，返回 (url, 无法打开时的可读说明)。

    绝不打开 /eportal/ 管理员后台，也绝不在“已在线且无会话记录”时打开 msftconnecttest
    （否则会被微软重定向到 MSN 浏览器首页）。
    """
    fast_cfg = dict(cfg)
    fast_cfg["timeout"] = min(int(cfg.get("timeout", 10)), 4)
    p = portal or Portal(fast_cfg)
    try:
        state, url = probe(p, fast_cfg)
    except Exception as e:
        log.debug("打开门户前探活异常: %s", e)
        state, url = "unreachable", None

    if state == "portal" and url:
        _save_portal_url(url)
        return url, ""

    host = (cfg.get("portal_host") or "").strip() or "172.16.54.18"
    cached = _load_cached_portal_url(host)

    if state == "online":
        sess = load_last_session()
        if sess and sess.get("base") and sess.get("userIndex"):
            base = str(sess["base"]).rstrip("/")
            user_index = enc(str(sess["userIndex"]))
            return f"{base}/eportal/success.jsp?userIndex={user_index}", ""
        if cached and "index.jsp" in cached:
            return cached, ""
        return (
            None,
            "当前网络已在线，且本次并非由本助手登录，暂无学生门户状态页链接。\n\n"
            "如需重新进入校园网登录页，请先点击托盘「注销当前登录」下线后再打开。",
        )

    if cached and "index.jsp" in cached:
        return cached, ""

    return "http://www.msftconnecttest.com/redirect", ""


def get_portal_home_url(cfg: dict, portal: Portal | None = None) -> str | None:
    """兼容包装：仅返回解析到的学生门户 URL（若当前已在线且无会话/缓存则返回 None）。"""
    url, _ = resolve_portal_home_url(cfg, portal=portal)
    return url


def _portal_base_url(cfg: dict) -> str:
    sess = load_last_session()
    if sess and sess.get("base"):
        return str(sess["base"]).rstrip("/")
    host = (cfg.get("portal_host") or "").strip() or "172.16.54.18"
    if host.startswith(("http://", "https://")):
        return host.rstrip("/")
    return f"http://{host}"


def do_logout(cfg: dict) -> tuple[int, str]:
    """注销当前校园网会话（优先使用已记录的 userIndex，兼容在线注销）。

    返回码：
      0: 注销成功
      1: 注销失败或异常
      2: 当前已在线，但本地未记录本次会话的 userIndex（可由调用方二次确认后改用全端下线）
    """
    portal = Portal(cfg)
    sess = load_last_session()
    if sess and sess.get("base") and sess.get("userIndex"):
        base = sess["base"].rstrip("/")
        user_index = sess["userIndex"]
        try:
            body = f"userIndex={enc(user_index)}".encode("utf-8")
            status, _, raw = portal.request(
                f"{base}/eportal/InterFace.do?method=logout",
                data=body,
                referer=f"{base}/eportal/success.jsp",
            )
            obj = parse_json(raw)
            if obj and str(obj.get("result", "")).lower() == "success":
                clear_last_session()
                msg = obj.get("message") or "注销成功"
                log.info("单设备注销成功: %s", msg)
                return 0, msg
            msg = (obj.get("message") if isinstance(obj, dict) else None) or decode_bytes(raw)[:200]
            log.warning("单设备注销返回失败 (HTTP %s): %s", status, msg)
            return 1, f"注销返回 (HTTP {status}): {msg}"
        except Exception as e:
            log.warning("单设备注销请求异常: %s", e)
            return 1, f"注销请求异常: {e}"

    state, url = probe(portal, cfg)
    if state == "online":
        log.info("注销跳过：当前在线但本地无 userIndex（非本助手登录）")
        return 2, "当前网络并非由本助手登录，本地未记录会话编号，无法单独下线本机。"
    if not url:
        log.warning("注销失败：未发现门户 URL")
        return 1, "未发现门户 URL（可能已处于离线状态）"
    base, raw_query = split_query(url)
    index_url = f"{base}/eportal/index.jsp?{raw_query}"
    portal.request(index_url, referer=index_url)
    body = f"queryString={enc(raw_query)}".encode()
    status, _, raw = portal.request(
        f"{base}/eportal/InterFace.do?method=logout", data=body, referer=index_url
    )
    log.info("未认证态注销响应: HTTP %s", status)
    return 0, f"注销响应: HTTP {status} {decode_bytes(raw)[:300]}"


def do_logout_all(cfg: dict, cred: dict) -> tuple[int, str]:
    """调用锐捷原生 logoutByUserIdAndPass，使用账号密码下线该账号的全部在线设备。"""
    username = (cred.get("username") or "").strip()
    password = cred.get("password") or ""
    if not username or not password:
        return 1, "尚未保存学号和密码，无法执行账号全端下线。"

    base = _portal_base_url(cfg)
    portal = Portal(cfg)
    body = f"userId={enc(username)}&pass={enc(password)}".encode("utf-8")
    try:
        status, _, raw = portal.request(
            f"{base}/eportal/InterFace.do?method=logoutByUserIdAndPass",
            data=body,
            referer=f"{base}/eportal/index.jsp",
        )
    except Exception as e:
        log.warning("全端下线请求异常: %s", e)
        return 1, f"全端下线请求异常: {e}"

    obj = parse_json(raw)
    if obj and str(obj.get("result", "")).lower() == "success":
        clear_last_session()
        msg = obj.get("message") or "已下线该账号的全部在线设备"
        log.info("全端下线成功: %s", msg)
        return 0, msg
    msg = (obj.get("message") if isinstance(obj, dict) else None) or decode_bytes(raw)[:200]
    log.warning("全端下线返回失败 (HTTP %s): %s", status, msg)
    return 1, f"全端下线失败 (HTTP {status}): {msg}"
