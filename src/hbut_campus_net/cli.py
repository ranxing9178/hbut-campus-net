"""命令行模式（保留 --login / --watch / --status / --diagnose / --setup 等）。"""
from __future__ import annotations

import argparse
import ctypes
import ctypes.wintypes as wt
import getpass
import os
import time

from . import APP_TITLE, __version__
from .diagnose import generate_diagnose_report
from .portal import (
    Portal,
    do_login,
    do_logout,
    login_mutex,
    mask_secret,
    probe,
)
from .storage import (
    get_cred_path,
    get_watch_lock_path,
    load_config,
    load_credentials,
    log,
    save_config,
    save_credentials,
    setup_logging,
)
from .uninstall import perform_uninstall

SERVICE_CHOICES = {
    "1": ("default", "校园网（默认）"),
    "2": ("DX", "电信"),
    "3": ("LT", "联通"),
    "4": ("YD", "移动"),
    "5": ("", "自动探测（推荐）"),
}


_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_kernel32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
_kernel32.OpenProcess.restype = wt.HANDLE
_kernel32.GetExitCodeProcess.argtypes = [wt.HANDLE, ctypes.POINTER(wt.DWORD)]
_kernel32.GetExitCodeProcess.restype = wt.BOOL
_kernel32.CloseHandle.argtypes = [wt.HANDLE]
_kernel32.CloseHandle.restype = wt.BOOL


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    h = _kernel32.OpenProcess(0x1000, False, pid)
    if not h:
        return False
    try:
        code = wt.DWORD()
        if not _kernel32.GetExitCodeProcess(h, ctypes.byref(code)):
            return False
        return code.value == 259  # STILL_ACTIVE
    finally:
        _kernel32.CloseHandle(h)


def cmd_setup(cfg: dict) -> int:
    print("=" * 60)
    print(f"{APP_TITLE} — 命令行账号录入")
    print("  凭据使用 Windows DPAPI 加密，仅本机当前用户可解开")
    print("=" * 60)

    while True:
        username = input("学号/账号: ").strip()
        if not username:
            print("账号不能为空")
            return 2
        print(f"\n  >>> 你输入的账号是: 【 {username} 】  长度 {len(username)}")
        ans = input("  >>> 核对无误吗？(回车=是 / n=重输): ").strip().lower()
        if ans in ("n", "no", "否", "重输"):
            print()
            continue
        break

    print("\n选择接入服务（运营商）：")
    for k, (_, name) in SERVICE_CHOICES.items():
        print(f"  {k}) {name}")
    pick = (input("请选择 [1-5]，默认 5(自动探测): ").strip() or "5")
    if pick not in SERVICE_CHOICES:
        print("选项无效")
        return 2
    service, service_name = SERVICE_CHOICES[pick]

    password = getpass.getpass("密码（输入不显示）: ")
    if not password:
        print("密码不能为空")
        return 2
    if any(ord(c) > 0xFF for c in password):
        print("密码含中文或 U+00FF 以上字符，当前 RSA 实现不支持")
        return 2
    again = getpass.getpass("再输一次确认: ")
    if password != again:
        print("两次输入不一致")
        return 2

    print("\n运营商额外账号（仅当登录页额外要求时填写，通常直接回车跳过）：")
    operator_user = input("运营商账号（可空）: ").strip()
    operator_pwd = ""
    if operator_user:
        operator_pwd = getpass.getpass("运营商密码（可空）: ")
        if operator_pwd and any(ord(c) > 0xFF for c in operator_pwd):
            print("运营商密码含不支持字符")
            return 2

    save_credentials(
        {
            "username": username,
            "password": password,
            "operatorUserId": operator_user,
            "operatorPwd": operator_pwd,
        }
    )
    cfg["service"] = service
    save_config(cfg)

    print(f"\n[OK] 凭据已加密保存: {get_cred_path()}")
    print(f"[OK] 接入服务: {service_name} (service={service or '<自动探测>'})")
    print(f"     账号: {username} | 密码掩码: {mask_secret(password)}")
    return 0


def cmd_show_cred(cfg: dict) -> int:
    cred = load_credentials()
    if not cred:
        print("尚未保存凭据，请先运行 --setup 或直接双击打开图形界面配置。")
        return 2
    pw = cred["password"]
    print("=" * 46)
    print("已保存的凭据（密码脱敏）")
    print("=" * 46)
    print(f"账号           : {cred['username']!r}")
    print(f"密码长度       : {len(pw)}")
    print(f"密码掩码       : {mask_secret(pw)}")
    print(f"运营商账号     : {cred.get('operatorUserId') or '(空)'}")
    print(f"运营商密码     : {'(已设置)' if cred.get('operatorPwd') else '(空)'}")
    print(f"config service : {cfg.get('service')!r}")
    return 0


def cmd_status(cfg: dict) -> int:
    portal = Portal(cfg)
    state, url = probe(portal, cfg)
    if state == "online":
        print("在线：可以正常上网")
        return 0
    if state == "portal":
        print(f"未认证：需要校园网登录。门户: {url or '(未发现)'}")
        return 1
    print("网络不可达：未连网或无法访问探针地址")
    return 1


def cmd_login(cfg: dict, attempts: int = 6, delay: float = 10.0, force: bool = False) -> int:
    cred = load_credentials()
    if not cred:
        log.error("还没有凭据，请先配置账号密码")
        return 2

    for i in range(1, attempts + 1):
        try:
            with login_mutex() as acquired:
                if not acquired:
                    log.warning("等待登录互斥锁超时，跳过本次尝试 (%s/%s)", i, attempts)
                else:
                    portal = Portal(cfg)
                    state, url = probe(portal, cfg)
                    if state == "online" and not force:
                        log.info("当前已在线，无需登录")
                        return 0
                    if state == "unreachable" and not force:
                        log.warning("第 %s/%s 次检查网络不可达，等待重试", i, attempts)
                    else:
                        if state == "online" and force:
                            log.info("--force 生效：强制尝试登录以验证参数")
                        rc, _ = do_login(portal, cfg, cred, portal_url=url)
                        if rc == 0:
                            return 0
                        if rc != 5:
                            return rc
                        log.warning("第 %s/%s 次尝试未得到网关答复，准备重试", i, attempts)
        except Exception as e:
            log.warning("第 %s/%s 次尝试异常: %s: %s", i, attempts, type(e).__name__, e)

        if i < attempts:
            time.sleep(delay)

    log.error("登录最终失败，已尝试 %s 次", attempts)
    return 1


def cmd_diagnose(cfg: dict) -> int:
    rc, report = generate_diagnose_report(cfg, redact=False)
    print(report, end="")
    return rc


def cmd_watch(cfg: dict) -> int:
    cred = load_credentials()
    if not cred:
        log.error("还没有凭据，请先配置账号密码")
        return 2
    interval = max(30, int(cfg.get("check_interval", 180)))

    lock = get_watch_lock_path()
    try:
        fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.write(fd, str(os.getpid()).encode())
        os.close(fd)
    except FileExistsError:
        try:
            pid = int(lock.read_text().strip())
        except Exception:
            pid = 0
        if pid and _pid_alive(pid):
            log.info("已有保活进程在跑 (pid=%s)，本次退出", pid)
            return 0
        log.warning("发现残留锁文件，接管")
        lock.write_text(str(os.getpid()))

    log.info("保活启动：每 %s 秒探活一次，掉线自动重登", interval)
    pseudo_fail_count = 0
    try:
        while True:
            sleep_for = interval
            try:
                portal = Portal(cfg)
                state, url = probe(portal, cfg)
                if state == "online":
                    log.debug("在线")
                    pseudo_fail_count = 0
                elif state == "unreachable":
                    log.warning("网络不可达，跳过本轮重登")
                else:
                    log.warning("检测到未认证，准备重新登录")
                    t0 = time.monotonic()
                    with login_mutex() as acquired:
                        if not acquired:
                            log.warning("等待登录互斥锁超时，跳过本轮重登")
                        else:
                            skip = False
                            if time.monotonic() - t0 > 0.5:
                                state2, url2 = probe(portal, cfg)
                                if state2 == "online":
                                    log.info("其它进程已完成登录，本轮跳过")
                                    pseudo_fail_count = 0
                                    skip = True
                                elif state2 == "portal" and url2:
                                    url = url2
                            if not skip:
                                rc, _ = do_login(portal, cfg, cred, portal_url=url)
                                log.info("重登结果 rc=%s", rc)
                                if rc == 0:
                                    pseudo_fail_count = 0
                                elif rc == 6:
                                    pseudo_fail_count += 1
                                    backoff = min(600, max(interval, 60 * (2 ** (pseudo_fail_count - 1))))
                                    sleep_for = backoff
                                    log.warning(
                                        "连续第 %d 次假成功（网关放行但探针不通），退避 %d 秒防顶死会话",
                                        pseudo_fail_count,
                                        backoff,
                                    )
            except Exception as e:
                log.warning("本轮检查异常（保活继续）: %s: %s", type(e).__name__, e)
            time.sleep(sleep_for)
    except KeyboardInterrupt:
        log.info("保活被手动中断")
        return 0
    finally:
        try:
            lock.unlink()
        except OSError:
            pass


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="hbut-campus-net",
        description=f"{APP_TITLE} v{__version__}（无参数启动图形托盘，带参数走命令行）",
    )
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--setup", action="store_true", help="命令行录入并加密保存账号密码")
    g.add_argument("--status", action="store_true", help="查看当前网络状态")
    g.add_argument("--login", action="store_true", help="执行一次自动登录")
    g.add_argument("--watch", action="store_true", help="后台常驻保活，掉线自动重连")
    g.add_argument("--diagnose", action="store_true", help="只读诊断链路（不提交登录）")
    g.add_argument("--show-cred", action="store_true", help="脱敏显示已保存的凭据")
    g.add_argument("--logout", action="store_true", help="注销当前会话（调试用）")
    g.add_argument("--uninstall", action="store_true", help="彻底卸载：清除自启项、本地数据并删除程序")
    ap.add_argument("-v", "--verbose", action="store_true", help="输出调试日志")
    ap.add_argument("--service", default=None, help="临时指定接入服务（default/DX/LT/YD）")
    ap.add_argument("--force", action="store_true", help="即使已在线也强制尝试登录")
    ap.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return ap


def run_cli(argv: list[str] | None = None) -> int:
    ap = build_parser()
    args = ap.parse_args(argv)
    setup_logging(args.verbose)
    cfg = load_config()

    if args.service is not None:
        log.info("命令行覆盖 service: %r -> %r", cfg.get("service"), args.service)
        cfg["service"] = args.service

    if args.setup:
        return cmd_setup(cfg)
    if args.status:
        return cmd_status(cfg)
    if args.login:
        return cmd_login(cfg, force=args.force)
    if args.diagnose:
        return cmd_diagnose(cfg)
    if args.show_cred:
        return cmd_show_cred(cfg)
    if args.logout:
        rc, msg = do_logout(cfg)
        print(msg)
        return rc
    if args.uninstall:
        ans = input("确定要彻底卸载（清除自启项、配置、加密凭据及程序本体）吗？[y/N]: ").strip().lower()
        if ans not in ("y", "yes", "是"):
            print("已取消卸载。")
            return 0
        ok, notes = perform_uninstall(restore_ncsi=True, delete_self_exe=True)
        for n in notes:
            print(f"- {n}")
        return 0 if ok else 1
    if args.watch:
        return cmd_watch(cfg)

    ap.print_help()
    return 0
