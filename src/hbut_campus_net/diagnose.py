"""只读链路诊断与脱敏诊断报告导出。"""
from __future__ import annotations

import platform
import re
from datetime import datetime
from pathlib import Path

from . import APP_NAME, __version__
from .autostart import is_autostart_enabled
from .portal import (
    Portal,
    decode_bytes,
    enc,
    mask_secret,
    parse_json,
    probe,
    split_query,
)
from .storage import (
    get_config_path,
    get_cred_path,
    get_data_dir,
    get_log_path,
    load_credentials,
)


def _redact_query(raw_query: str) -> str:
    """对 queryString 中的 IP / MAC（含 wlanparameter）等字段脱敏。"""
    text = re.sub(r"(wlanuserip=)[^&]*", r"\1***.***.***.***", raw_query, flags=re.I)
    text = re.sub(r"(wlanparameter=)[^&]*", r"\1***", text, flags=re.I)
    text = re.sub(r"(mac=)[^&]*", r"\1**", text, flags=re.I)
    return text


def _redact_log_line(line: str, username: str | None = None) -> str:
    out = line
    if username:
        out = out.replace(username, mask_secret(username))
    out = re.sub(r"(wlanuserip=)[^&\s]*", r"\1***.***.***.***", out, flags=re.I)
    out = re.sub(r"(wlanparameter=)[^&\s]*", r"\1***", out, flags=re.I)
    out = re.sub(r"(mac=)[^&\s]*", r"\1**", out, flags=re.I)
    out = re.sub(r"([A-Za-z]:\\Users\\)[^\\/\s]+", r"\1<USER>", out, flags=re.I)
    return out


def generate_diagnose_report(cfg: dict, redact: bool = False) -> tuple[int, str]:
    """执行只读链路诊断，返回 (退出码, 诊断报告文本)。"""
    lines: list[str] = []
    lines.append("=" * 66)
    lines.append(f"{APP_NAME} v{__version__} 诊断报告（只读，不会提交登录）")
    lines.append(f"生成时间     : {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    lines.append(f"系统环境     : {platform.platform()} / Python {platform.python_version()}")
    lines.append(f"开机自启     : {'已开启' if is_autostart_enabled() else '未开启'}")
    lines.append("=" * 66)

    cfg_path = get_config_path()
    cred_path = get_cred_path()
    shown_data_dir = f"<LOCALAPPDATA>\\{APP_NAME}" if redact else str(get_data_dir())
    lines.append(f"数据目录     : {shown_data_dir}")
    lines.append(f"配置文件     : 存在={cfg_path.exists()}")
    lines.append(f"凭据文件     : 存在={cred_path.exists()}")

    cred = load_credentials()
    username = cred["username"] if cred else ""
    if cred:
        shown_user = mask_secret(username) if redact else username
        lines.append(f"账号         : {shown_user}   (密码已 DPAPI 加密存储)")
        op_user = cred.get("operatorUserId") or ""
        shown_op = mask_secret(op_user) if (redact and op_user) else (op_user or "(无)")
        lines.append(f"运营商账号   : {shown_op}")
    else:
        lines.append("账号         : (未录入)")

    lines.append(f"service      : {cfg.get('service')!r}   ('' = 自动探测)")
    lines.append(f"wifi_ssid    : {cfg.get('wifi_ssid')!r}   ('' = 不自动连 Wi-Fi)")
    lines.append(f"bind_ip      : {cfg.get('bind_ip')!r}   ('' = 不绑定网卡)")
    lines.append(f"check_interval: {cfg.get('check_interval')} 秒")
    lines.append("")

    portal = Portal(cfg)
    rc = 0
    try:
        state, url = probe(portal, cfg)
    except Exception as e:
        lines.append(f"探针异常     : {type(e).__name__}: {e}")
        rc = 1
        state, url = "unreachable", None

    state_label = {"online": "在线", "portal": "未认证", "unreachable": "网络不可达"}.get(state, state)
    lines.append(f"探针结果     : {state_label}")
    shown_url = _redact_query(url) if (redact and url) else (url or "(未发现)")
    lines.append(f"门户 URL     : {shown_url}")

    if state == "online":
        lines.append("\n当前已在线，无需登录。")
    elif not url:
        lines.append("\n[问题] 探针既未判定在线，也未发现门户地址，请检查网线/Wi-Fi 连接。")
        rc = 1
    else:
        base, raw_query = split_query(url)
        lines.append(f"门户基地址   : {base}")
        q_show = _redact_query(raw_query) if redact else raw_query
        lines.append(f"queryString  : {q_show[:140]}{'...' if len(q_show) > 140 else ''}")
        if not raw_query:
            lines.append("[问题] 门户 URL 没有 queryString，登录参数无法拼接。")
            rc = 1
        else:
            index_url = f"{base}/eportal/index.jsp?{raw_query}"
            try:
                st, _, _ = portal.request(index_url, referer=index_url)
                lines.append(f"打开登录页   : HTTP {st}")
            except Exception as e:
                lines.append(f"打开登录页失败: {type(e).__name__}: {e}")
                rc = 1

            if rc == 0:
                try:
                    body = f"queryString={enc(raw_query)}".encode()
                    st, _, raw = portal.request(
                        f"{base}/eportal/InterFace.do?method=pageInfo",
                        data=body,
                        referer=index_url,
                    )
                    info = parse_json(raw)
                    if not info:
                        lines.append(f"[问题] pageInfo 无法解析: HTTP {st} {decode_bytes(raw)[:200]!r}")
                        rc = 1
                    else:
                        lines.append("pageInfo     : OK")
                        lines.append(f"  密码加密   : passwordEncrypt={info.get('passwordEncrypt')!r}")
                        mod = info.get("publicKeyModulus") or ""
                        lines.append(f"  公钥长度   : {len(mod)} hex ({len(mod) * 4} bit)")
                        vcu = (info.get("validCodeUrl") or "").strip()
                        if vcu:
                            lines.append(f"  验证码     : 开启 ({vcu}) —— 不支持自动登录")
                        else:
                            lines.append("  验证码     : 关闭 [OK]")
                        svc = info.get("service") or {}
                        if svc:
                            names = [f"{k}={v.get('serviceShowName')}" for k, v in svc.items()]
                            lines.append(f"  可选服务   : {', '.join(names)}")
                except Exception as e:
                    lines.append(f"pageInfo 请求失败: {type(e).__name__}: {e}")
                    rc = 1

    if redact:
        log_path = get_log_path()
        lines.append("\n" + "-" * 66)
        lines.append("最近日志（已脱敏，最多 40 行）")
        lines.append("-" * 66)
        if log_path.exists():
            try:
                recent = log_path.read_text(encoding="utf-8", errors="replace").splitlines()[-40:]
                for ln in recent:
                    lines.append(_redact_log_line(ln, username))
            except Exception as e:
                lines.append(f"(读取日志失败: {e})")
        else:
            lines.append("(暂无日志文件)")

    return rc, "\n".join(lines) + "\n"


def export_redacted_diagnose(cfg: dict, target_path: Path | None = None) -> Path:
    """导出脱敏诊断报告到文件，返回保存路径。"""
    _, report = generate_diagnose_report(cfg, redact=True)
    if target_path is None:
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        target_path = get_data_dir() / f"diagnose_{stamp}.txt"
    target_path.write_text(report, encoding="utf-8")
    return target_path
