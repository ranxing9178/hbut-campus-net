"""系统托盘常驻与后台保活控制器。"""
from __future__ import annotations

import os
import queue
import threading
import time
import tkinter as tk
import webbrowser
from datetime import datetime
from tkinter import filedialog, messagebox
from typing import Callable

import pystray
from PIL import Image, ImageDraw

from .. import APP_TITLE, __version__
from ..autostart import is_autostart_enabled, refresh_autostart_if_moved, set_autostart
from ..diagnose import export_redacted_diagnose
from ..ncsi import is_portal_popup_suppressed
from ..netwatch import NetworkChangeWatcher
from ..portal import (
    Portal,
    do_login,
    do_logout,
    do_logout_all,
    login_mutex,
    probe,
    resolve_portal_home_url,
)
from ..storage import get_data_dir, load_config, load_credentials, log
from ..uninstall import get_self_exe_to_delete, perform_uninstall
from ..wifi import connect_wifi_profile, get_wifi_interface_state
from .settings import SettingsDialog

# 状态颜色定义
STATUS_COLORS = {
    "online": "#22c55e",       # 绿色：在线
    "portal": "#f59e0b",       # 黄色：未认证 / 登录中
    "unreachable": "#ef4444",  # 红色：断网 / 异常
    "paused": "#ef4444",       # 红色：需人工介入（密码错/验证码）
    "init": "#6b7280",         # 灰色：初始化中
}


def _make_tray_icon(color_hex: str) -> Image.Image:
    """绘制 64x64 抗锯齿圆形状态托盘图标。"""
    size = 64
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    # 外圈白边 + 内部状态色圆
    draw.ellipse((4, 4, size - 4, size - 4), fill="#ffffff")
    draw.ellipse((9, 9, size - 9, size - 9), fill=color_hex)
    # 中心小高光点
    draw.ellipse((20, 18, 30, 28), fill=(255, 255, 255, 140))
    return img


class TrayApp:
    """主线程运行隐藏 Tk 事件循环，后台线程运行 pystray 托盘与定时保活。"""

    def __init__(self) -> None:
        self.root = tk.Tk()
        self.root.withdraw()

        self._ui_queue: queue.Queue[Callable[[], None]] = queue.Queue()
        self._quitting = False
        self.root.after(60, self._drain_ui_queue)

        self._stop_event = threading.Event()
        self._wake_event = threading.Event()
        self._settings_dialog: SettingsDialog | None = None

        self._state = "init"
        self._status_text = "正在初始化..."
        self._last_check = ""
        self._auth_blocked = False  # 密码错、验证码、手动注销或连续假成功熔断时置 True
        self._pseudo_success_count = 0
        self._wifi_fail_count = 0
        self._wifi_next_try_at = 0.0
        self._started_at = time.monotonic()
        self._fast_retry_until = self._started_at + 45.0
        self._fast_retry_count = 0
        self._manual_logout_until = 0.0
        self._next_wait_override: int | None = None
        self._net_watcher = NetworkChangeWatcher(self._on_network_changed)

        self._icons = {k: _make_tray_icon(v) for k, v in STATUS_COLORS.items()}
        self.icon = pystray.Icon(
            name="HBUT-Campus-Net",
            icon=self._icons["init"],
            title=f"{APP_TITLE} - 初始化中",
            menu=self._build_menu(),
        )

    def _build_menu(self) -> pystray.Menu:
        return pystray.Menu(
            pystray.MenuItem(
                lambda item: f"状态：{self._status_text}",
                None,
                enabled=False,
            ),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("立即检测 / 登录", self._on_trigger_login),
            pystray.MenuItem("打开校园网门户", self._on_open_portal),
            pystray.MenuItem("注销当前登录", self._on_logout),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("修改配置...", self._on_open_settings, default=True),
            pystray.MenuItem(
                "开机自启",
                self._on_toggle_autostart,
                checked=lambda item: is_autostart_enabled(),
            ),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("打开数据与日志目录", self._on_open_log_dir),
            pystray.MenuItem("导出脱敏诊断信息...", self._on_export_diagnose),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("彻底卸载本程序...", self._on_uninstall),
            pystray.MenuItem("退出", self._on_quit),
        )

    def post_ui(self, fn: Callable[[], None]) -> None:
        """线程安全地将 UI 操作投递到 Tk 主线程执行（后台线程严禁直接调 Tcl/Tk）。"""
        self._ui_queue.put(fn)

    def _drain_ui_queue(self) -> None:
        while True:
            try:
                fn = self._ui_queue.get_nowait()
            except queue.Empty:
                break
            try:
                fn()
            except Exception as e:
                log.error("UI 队列执行异常: %s", e)
            if self._quitting:
                return
        if not self._quitting:
            self.root.after(60, self._drain_ui_queue)

    def _set_status(self, state: str, text: str) -> None:
        self._state = state
        self._status_text = text
        self._last_check = datetime.now().strftime("%H:%M:%S")
        self.icon.icon = self._icons.get(state, self._icons["init"])
        self.icon.title = f"{APP_TITLE} v{__version__}\n{text} ({self._last_check})"
        try:
            self.icon.update_menu()
        except Exception:
            pass

    def _notify(self, message: str) -> None:
        try:
            self.icon.notify(message, APP_TITLE)
        except Exception:
            pass

    # ---------------------------------------------------------------- 托盘菜单回调
    def _on_network_changed(self) -> None:
        """网卡/IP 变化事件触发：开启短周期快速复检窗口并立即唤醒探活。

        即使处于暂停/手动注销态，也允许执行只读探活（不自动登录），以便在插拔网线、
        保护期仍在线或切到热点时及时刷新托盘在线状态。
        """
        self._fast_retry_until = time.monotonic() + 30.0
        self._fast_retry_count = 0
        self._next_wait_override = None
        self._wake_event.set()

    def _on_trigger_login(self, icon, item) -> None:
        self._auth_blocked = False
        self._manual_logout_until = 0.0
        self._pseudo_success_count = 0
        self._wifi_fail_count = 0
        self._wifi_next_try_at = 0.0
        self._fast_retry_until = time.monotonic() + 30.0
        self._fast_retry_count = 0
        self._next_wait_override = None
        self._set_status("portal", "正在检测并尝试登录...")
        self._wake_event.set()

    def _on_open_portal(self, icon, item) -> None:
        def _worker():
            try:
                url, reason = resolve_portal_home_url(load_config())
                if url:
                    log.info("打开校园网门户: %s", url)
                    webbrowser.open(url)
                else:
                    log.info("打开校园网门户提示: %s", reason.replace("\n", " "))
                    self.post_ui(lambda r=reason: messagebox.showinfo(APP_TITLE, r))
            except Exception as e:
                log.error("打开校园网门户失败: %s", e)

        threading.Thread(target=_worker, daemon=True).start()

    def _on_logout(self, icon, item) -> None:
        def _worker():
            cfg = load_config()
            self._set_status("portal", "正在注销当前登录...")
            rc, msg = do_logout(cfg)
            if rc == 0:
                # 手动注销后暂停自动重连，避免保活线程立刻又登回去
                self._auth_blocked = True
                self._manual_logout_until = time.monotonic() + 10.0
                self._set_status("paused", "已手动注销（点「立即检测/登录」重连）")
                self._notify(f"{msg}。已暂停自动重连，需上网时请点击托盘「立即检测 / 登录」。")
                return

            if rc == 2:
                # 当前在线但本地没有 userIndex（非本助手登录），弹窗二次确认是否全端下线
                cred = load_credentials()
                if not cred:
                    self._set_status("online", "在线（未保存账号，无法下线）")
                    self.post_ui(lambda m=msg: messagebox.showinfo(APP_TITLE, m))
                    return

                def _ask_logout_all():
                    confirmed = messagebox.askyesno(
                        f"{APP_TITLE} - 确认下线",
                        "当前网络并非由本助手登录，本地缺少单机会话编号，无法仅下线当前电脑。\n\n"
                        "是否使用已保存的学号和密码，下线该账号下的【全部在线设备】？\n"
                        "（注意：手机、平板等使用同一校园网账号的设备也会同时下线）",
                    )
                    if not confirmed:
                        self._set_status("online", "在线（已取消注销）")
                        return

                    def _do_all():
                        self._set_status("portal", "正在下线账号全部设备...")
                        rc2, msg2 = do_logout_all(cfg, cred)
                        if rc2 == 0:
                            self._auth_blocked = True
                            self._manual_logout_until = time.monotonic() + 10.0
                            self._set_status("paused", "已手动注销（点「立即检测/登录」重连）")
                            self._notify(f"{msg2}。已暂停自动重连，需上网时请点击托盘「立即检测 / 登录」。")
                        else:
                            self._set_status("online", "在线（注销未成功）")
                            self.post_ui(lambda m=msg2: messagebox.showwarning(APP_TITLE, m))

                    threading.Thread(target=_do_all, daemon=True).start()

                self.post_ui(_ask_logout_all)
                return

            self._set_status("online" if self._state == "online" else "portal", f"注销未完成：{msg}")
            self._notify(msg)

        threading.Thread(target=_worker, daemon=True).start()

    def _open_settings_dialog(self, first_run: bool = False) -> None:
        def _show():
            if self._settings_dialog and self._settings_dialog.win.winfo_exists():
                self._settings_dialog.win.lift()
                self._settings_dialog.win.focus_force()
                return
            self._settings_dialog = SettingsDialog(
                self.root,
                first_run=first_run,
                on_saved=self._on_settings_saved,
                post_ui=self.post_ui,
            )

        self.post_ui(_show)

    def _on_open_settings(self, icon, item) -> None:
        self._open_settings_dialog(first_run=False)

    def _on_settings_saved(self, already_online: bool = False) -> None:
        self._auth_blocked = False
        self._manual_logout_until = 0.0
        self._pseudo_success_count = 0
        self._wifi_fail_count = 0
        self._wifi_next_try_at = 0.0
        self._fast_retry_until = time.monotonic() + 30.0
        self._fast_retry_count = 0
        self._next_wait_override = None
        if already_online:
            self._set_status("online", "在线（测试登录已通过）")
            return
        self._wake_event.set()

    def _on_toggle_autostart(self, icon, item) -> None:
        try:
            target = not is_autostart_enabled()
            set_autostart(target)
            self._notify("已开启开机自启" if target else "已关闭开机自启")
            self.icon.update_menu()
        except Exception as e:
            err = str(e)
            log.error("切换开机自启失败: %s", err)
            self.post_ui(lambda: messagebox.showerror("错误", f"切换开机自启失败：{err}"))

    def _on_open_log_dir(self, icon, item) -> None:
        try:
            os.startfile(str(get_data_dir()))
        except Exception as e:
            log.error("打开日志目录失败: %s", e)

    def _on_export_diagnose(self, icon, item) -> None:
        def _ask_and_export():
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            path = filedialog.asksaveasfilename(
                parent=self.root,
                title="导出脱敏诊断信息",
                initialfile=f"hbut_diagnose_{stamp}.txt",
                defaultextension=".txt",
                filetypes=[("文本文件", "*.txt"), ("所有文件", "*.*")],
            )
            if not path:
                return
            try:
                from pathlib import Path

                cfg = load_config()
                saved = export_redacted_diagnose(cfg, Path(path))
                messagebox.showinfo(
                    "导出成功",
                    f"已导出脱敏诊断报告：\n{saved}\n\n密码、学号与内网 IP 均已脱敏，可放心用于反馈排查。",
                )
            except Exception as e:
                messagebox.showerror("导出失败", f"导出诊断信息失败：{e}")

        self.post_ui(_ask_and_export)

    def _on_uninstall(self, icon, item) -> None:
        def _ask_and_uninstall():
            ncsi_suppressed = is_portal_popup_suppressed()
            exe_path = get_self_exe_to_delete()

            items = [
                "1. 清除本程序的开机自启项",
                f"2. 删除本机所有配置、加密账号密码与日志（{get_data_dir()}）",
            ]
            if ncsi_suppressed:
                items.append("3. 恢复 Windows 连网自动弹网页默认设置（需点一次管理员确认）")
            if exe_path:
                items.append(f"{len(items) + 1}. 退出后自动删除本程序文件（{exe_path.name}）")

            prompt = (
                "确定要彻底卸载「湖工大校园网助手」吗？\n\n"
                "将执行以下清理操作：\n"
                + "\n".join(items)
                + "\n\n卸载后若需再次使用，重新下载运行即可。"
            )
            if not messagebox.askyesno(f"{APP_TITLE} - 彻底卸载", prompt, parent=self.root):
                return

            # 先停保活线程与网卡监听，避免卸载期间重新写入日志或配置
            self._stop_event.set()
            self._wake_event.set()
            try:
                self._net_watcher.stop()
            except Exception:
                pass
            if self._settings_dialog and self._settings_dialog.win.winfo_exists():
                try:
                    self._settings_dialog.win.destroy()
                except Exception:
                    pass

            ok, notes = perform_uninstall(restore_ncsi=ncsi_suppressed, delete_self_exe=True)
            summary = "\n".join(f"• {n}" for n in notes)
            if ok:
                messagebox.showinfo(
                    "卸载完成",
                    f"已完成卸载清理：\n\n{summary}\n\n点击确定后程序将自动退出。",
                    parent=self.root,
                )
            else:
                messagebox.showwarning(
                    "卸载部分完成",
                    f"清理结果：\n\n{summary}\n\n点击确定后程序将退出。",
                    parent=self.root,
                )
            self._on_quit()

        self.post_ui(_ask_and_uninstall)

    def _on_quit(self, icon=None, item=None) -> None:
        self._stop_event.set()
        self._wake_event.set()
        try:
            self._net_watcher.stop()
        except Exception:
            pass
        try:
            self.icon.stop()
        except Exception:
            pass

        def _quit_tk() -> None:
            self._quitting = True
            try:
                self.root.quit()
            except Exception:
                pass

        if threading.current_thread() is threading.main_thread():
            _quit_tk()
        else:
            self.post_ui(_quit_tk)

    def _handle_login_result(self, rc: int, msg: str, interval: int) -> None:
        """统一处理登录结果，包含假成功退避与连续 3 次熔断。"""
        if rc == 0:
            self._pseudo_success_count = 0
            self._next_wait_override = None
            self._set_status("online", "在线（已自动登录）")
            self._notify("校园网已自动登录成功")
        elif rc in (1, 3):
            # 密码错或验证码：立即停手防锁号
            self._auth_blocked = True
            self._set_status("paused", f"已暂停自动登录：{msg}")
            self._notify(f"已暂停自动重试：{msg}")
        elif rc == 6:
            # 假成功（网关说成功但探针仍被拦截）：指数退避，连续 3 次熔断防顶死会话
            self._pseudo_success_count += 1
            if self._pseudo_success_count >= 3:
                self._auth_blocked = True
                self._next_wait_override = None
                self._set_status("paused", "连续假成功已暂停，请用浏览器检查门户")
                self._notify("连续 3 次登录未实际联网，已暂停自动重试防卡死会话，请打开浏览器门户检查。")
            else:
                backoff = max(interval, 60 if self._pseudo_success_count == 1 else 180)
                self._next_wait_override = backoff
                self._set_status(
                    "portal",
                    f"网关放行但外网未通（第{self._pseudo_success_count}次），{backoff}秒后重试",
                )
        else:
            self._set_status("portal", f"登录未成功：{msg}")

    def _maybe_connect_campus_wifi(self, cfg: dict) -> bool:
        """在彻底断网时按礼让策略自动连接配置的校园 Wi-Fi，返回是否已安排短等待。"""
        target_ssid = (cfg.get("wifi_ssid") or "").strip()
        if not target_ssid:
            return False

        now = time.monotonic()
        # 开机礼让 Windows 6 秒，避免抢跑于手机热点等系统默认自动连接
        if now - self._started_at < 6.0:
            self._next_wait_override = 3
            self._set_status("unreachable", "等待系统自动连网...")
            return True

        if now < self._wifi_next_try_at:
            return False

        wifi_state, cur_ssid = get_wifi_interface_state()
        if wifi_state == "connecting":
            self._next_wait_override = 4
            self._set_status("unreachable", "系统正在连接 Wi-Fi，稍候检测...")
            return True
        if wifi_state == "connected":
            # 已连上某个 Wi-Fi（可能是热点或其它网络），绝不强行切走
            log.debug("无线网卡已连上 %r，不抢占切换", cur_ssid)
            return False
        if wifi_state != "disconnected":
            return False

        self._set_status("portal", f"正在自动连接校园 Wi-Fi「{target_ssid}」...")
        ok, msg = connect_wifi_profile(target_ssid)
        if ok:
            self._wifi_fail_count = 0
            # 给 Wi-Fi 关联和 DHCP 留出 5 秒，期间若 IP 变化 NotifyAddrChange 也会立刻唤醒
            self._wifi_next_try_at = now + 20.0
            self._next_wait_override = 5
            return True

        self._wifi_fail_count += 1
        backoff = 60 if self._wifi_fail_count == 1 else (180 if self._wifi_fail_count == 2 else 600)
        self._wifi_next_try_at = now + backoff
        self._set_status("unreachable", f"未搜到校园 Wi-Fi「{target_ssid}」（{msg}）")
        return False

    # ---------------------------------------------------------------- 后台保活循环
    def _check_once(self) -> None:
        cfg = load_config()
        cred = load_credentials()
        if not cred:
            self._set_status("init", "未配置账号（请点击修改配置）")
            return

        portal = Portal(cfg)
        try:
            state, url = probe(portal, cfg)
        except Exception as e:
            log.warning("探活异常: %s", e)
            if not self._auth_blocked:
                self._set_status("unreachable", "网络检测异常")
            return

        now = time.monotonic()
        if state == "online":
            # 刚点完手动注销后的 10 秒冷却期内，等待网关完成下线收敛，不立即判回在线
            if self._auth_blocked and now < self._manual_logout_until:
                self._next_wait_override = 5
                return
            self._auth_blocked = False
            self._manual_logout_until = 0.0
            self._pseudo_success_count = 0
            self._fast_retry_count = 0
            self._wifi_fail_count = 0
            self._wifi_next_try_at = 0.0
            self._next_wait_override = None
            self._set_status("online", "在线（校园网已连通）")
            return

        # 处于手动注销 / 密码错 / 验证码 / 连续假成功暂停态：仅做上面只读探活，绝不自动连 Wi-Fi 或登录
        if self._auth_blocked:
            return

        if state == "unreachable":
            if self._maybe_connect_campus_wifi(cfg):
                return
            # 启动初期（45s）及每次插拔网线/切网后（30s），若网卡尚未完成 DHCP/路由/保护期恢复，
            # 采用 3s -> 5s -> 10s 短间隔快速复检，避免卡在“断网中”干等一整个保活周期。
            fast_delays = (3, 5, 10)
            if now < self._fast_retry_until and self._fast_retry_count < len(fast_delays):
                delay = fast_delays[self._fast_retry_count]
                self._fast_retry_count += 1
                self._next_wait_override = delay
                self._set_status("unreachable", f"等待网卡就绪，{delay}秒后复检...")
            else:
                self._set_status("unreachable", "断网中（网络不可达）")
            return

        # state == "portal": 需要认证
        self._set_status("portal", "未认证，正在自动登录...")
        t0 = time.monotonic()
        with login_mutex(timeout_ms=15000) as acquired:
            if not acquired:
                log.warning("等待登录互斥锁超时，跳过本轮登录")
                return
            # 若等锁耗了时间，复查一次避免与其它进程重复提交
            if time.monotonic() - t0 > 0.5:
                state2, url2 = probe(portal, cfg)
                if state2 == "online":
                    log.info("其它进程已完成登录，本轮跳过")
                    self._pseudo_success_count = 0
                    self._set_status("online", "在线（校园网已连通）")
                    return
                if state2 == "portal" and url2:
                    url = url2
            interval = max(30, int(cfg.get("check_interval", 180)))
            rc, msg = do_login(portal, cfg, cred, portal_url=url)
            self._handle_login_result(rc, msg, interval)

    def _watch_loop(self) -> None:
        log.info("托盘后台保活线程启动")
        while not self._stop_event.is_set():
            try:
                self._check_once()
            except Exception as e:
                log.warning("保活轮询异常: %s", e)
            cfg = load_config()
            interval = max(30, int(cfg.get("check_interval", 180)))
            wait_sec = self._next_wait_override if self._next_wait_override is not None else interval
            self._next_wait_override = None
            self._wake_event.wait(timeout=wait_sec)
            self._wake_event.clear()

    def run(self) -> int:
        refresh_autostart_if_moved()
        self.icon.run_detached()
        self._net_watcher.start()
        threading.Thread(target=self._watch_loop, daemon=True).start()

        # 首次运行未配置凭据时，自动弹出设置向导
        if not load_credentials():
            self._open_settings_dialog(first_run=True)

        try:
            self.root.mainloop()
        except KeyboardInterrupt:
            self._on_quit()
        return 0
