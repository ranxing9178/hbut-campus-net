"""首次引导与设置窗口（tkinter + ttk）。"""
from __future__ import annotations

import csv
import io
import queue
import subprocess
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk
from typing import Callable

from .. import APP_TITLE, __version__
from ..autostart import is_autostart_enabled, set_autostart
from ..ncsi import is_portal_popup_suppressed, set_portal_popup_suppressed
from ..netinfo import extract_ip_from_choice, list_local_ipv4_adapters
from ..portal import SERVICE_OPTIONS, Portal, decode_bytes, do_login, login_mutex, probe
from ..storage import load_config, load_credentials, log, save_config, save_credentials
from ..wifi import list_saved_wifi_profiles

_WIFI_NONE_LABEL = "不启用（有线网或由系统管理）"
_BIND_NONE_LABEL = "不绑定（自动选择）"


_DISABLED_TASK_STATES = {"disabled", "已禁用", "禁用"}


def _is_schtasks_csv_active(csv_output: str) -> bool:
    """解析 `schtasks /Query /FO CSV /NH` 输出，仅当任务存在非禁用状态时返回 True。"""
    rows = [r for r in csv.reader(io.StringIO(csv_output)) if len(r) >= 3]
    if not rows:
        return False
    for row in rows:
        status = row[2].strip().lower()
        if status and status not in _DISABLED_TASK_STATES:
            return True
    return False


def _detect_legacy_tasks() -> list[str]:
    """只读检测仍处于启用状态的旧版计划任务 CampusNet-Login / CampusNet-Watch。"""
    found: list[str] = []
    for name in ("CampusNet-Login", "CampusNet-Watch"):
        try:
            res = subprocess.run(
                ["schtasks", "/Query", "/TN", name, "/FO", "CSV", "/NH"],
                capture_output=True,
                timeout=3,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if res.returncode == 0:
                text = decode_bytes(res.stdout or b"")
                if _is_schtasks_csv_active(text):
                    found.append(name)
        except Exception:
            pass
    return found


class SettingsDialog:
    """简洁的账号与高级配置窗口，支持一键“测试登录并保存”。"""

    def __init__(
        self,
        parent: tk.Tk,
        first_run: bool = False,
        on_saved: Callable[[bool], None] | None = None,
        post_ui: Callable[[Callable[[], None]], None] | None = None,
    ):
        self.parent = parent
        self.first_run = first_run
        self.on_saved = on_saved
        self._testing = False
        self._adv_visible = False

        self.win = tk.Toplevel(parent)
        if post_ui is not None:
            self._post_ui = post_ui
        else:
            self._local_queue: queue.Queue[Callable[[], None]] = queue.Queue()
            self._post_ui = self._local_queue.put
            self.win.after(60, self._drain_local_queue)
        self.win.title(f"{APP_TITLE} v{__version__} - {'首次配置' if first_run else '设置'}")
        self.win.resizable(False, False)
        self.win.protocol("WM_DELETE_WINDOW", self._on_close)
        self._apply_window_icon()

        self._cfg = load_config()
        self._cred = load_credentials() or {}

        self._build_ui()
        self._center_window()
        self.win.lift()
        self.win.focus_force()

    def _drain_local_queue(self) -> None:
        if not self.win.winfo_exists():
            return
        while True:
            try:
                fn = self._local_queue.get_nowait()
            except queue.Empty:
                break
            try:
                fn()
            except Exception as e:
                log.error("设置窗口 UI 回调异常: %s", e)
        if self.win.winfo_exists():
            self.win.after(60, self._drain_local_queue)

    def _build_ui(self) -> None:
        pad = {"padx": 12, "pady": 6}
        main = ttk.Frame(self.win, padding=16)
        main.pack(fill="both", expand=True)

        # 标题提示
        header = ttk.Label(
            main,
            text="欢迎使用湖工大校园网助手" if self.first_run else "校园网账号与运行设置",
            font=("Microsoft YaHei UI", 12, "bold"),
        )
        header.grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 4))

        sub = ttk.Label(
            main,
            text="密码使用 Windows DPAPI 本地加密存储，绝不保存明文。",
            foreground="#555555",
        )
        sub.grid(row=1, column=0, columnspan=2, sticky="w", pady=(0, 12))

        # 学号
        ttk.Label(main, text="学号 / 账号：").grid(row=2, column=0, sticky="w", pady=5)
        self.var_user = tk.StringVar(value=self._cred.get("username", ""))
        self.ent_user = ttk.Entry(main, textvariable=self.var_user, width=30)
        self.ent_user.grid(row=2, column=1, sticky="ew", pady=5)

        # 密码
        ttk.Label(main, text="校园网密码：").grid(row=3, column=0, sticky="w", pady=5)
        pwd_frame = ttk.Frame(main)
        pwd_frame.grid(row=3, column=1, sticky="ew", pady=5)
        self.var_pwd = tk.StringVar(value=self._cred.get("password", ""))
        self.ent_pwd = ttk.Entry(pwd_frame, textvariable=self.var_pwd, show="•", width=23)
        self.ent_pwd.pack(side="left", fill="x", expand=True)
        self.var_show_pwd = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            pwd_frame,
            text="显示",
            variable=self.var_show_pwd,
            command=self._toggle_pwd,
        ).pack(side="left", padx=(6, 0))

        # 运营商
        ttk.Label(main, text="接入运营商：").grid(row=4, column=0, sticky="w", pady=5)
        self._svc_labels = [label for _, label in SERVICE_OPTIONS]
        self._svc_codes = [code for code, _ in SERVICE_OPTIONS]
        cur_svc = (self._cfg.get("service") or "").strip()
        cur_idx = self._svc_codes.index(cur_svc) if cur_svc in self._svc_codes else 0
        self.var_svc = tk.StringVar(value=self._svc_labels[cur_idx])
        self.cmb_svc = ttk.Combobox(
            main,
            textvariable=self.var_svc,
            values=self._svc_labels,
            state="readonly",
            width=28,
        )
        self.cmb_svc.grid(row=4, column=1, sticky="ew", pady=5)

        # 自动连校园 Wi-Fi（可选，默认关闭）
        ttk.Label(main, text="自动连校园 Wi-Fi：").grid(row=5, column=0, sticky="w", pady=5)
        cur_wifi = (self._cfg.get("wifi_ssid") or "").strip()
        self.var_wifi = tk.StringVar(value=cur_wifi if cur_wifi else _WIFI_NONE_LABEL)
        self.cmb_wifi = ttk.Combobox(
            main,
            textvariable=self.var_wifi,
            values=[_WIFI_NONE_LABEL] + ([cur_wifi] if cur_wifi else []),
            width=28,
        )
        self.cmb_wifi.grid(row=5, column=1, sticky="ew", pady=5)

        # 开机自启（首次配置默认勾选，非首次读取当前真实状态）
        default_autostart = True if self.first_run else is_autostart_enabled()
        self.var_autostart = tk.BooleanVar(value=default_autostart)
        ttk.Checkbutton(
            main,
            text="开机自动启动（后台静默驻留系统托盘，断网自动重连）",
            variable=self.var_autostart,
        ).grid(row=6, column=0, columnspan=2, sticky="w", pady=(8, 4))

        # 异步检测旧版计划任务、已保存 Wi-Fi 与本机物理网卡
        self.var_legacy_tip = tk.StringVar(value="")
        self.lbl_legacy = ttk.Label(
            main, textvariable=self.var_legacy_tip, foreground="#b45309", wraplength=390
        )
        self.lbl_legacy.grid(row=11, column=0, columnspan=2, sticky="w", pady=(6, 0))
        threading.Thread(target=self._load_system_choices_async, daemon=True).start()

        # 可折叠高级项按钮
        self.btn_adv = ttk.Button(
            main, text="▸ 高级设置（额外账号 / 检测间隔 / 网卡绑定 / 防自动弹网页）", command=self._toggle_adv
        )
        self.btn_adv.grid(row=7, column=0, columnspan=2, sticky="ew", pady=(6, 4))

        # 高级项容器（默认隐藏）
        self.adv_frame = ttk.LabelFrame(main, text="高级设置（一般无需修改）", padding=10)
        ttk.Label(self.adv_frame, text="运营商额外账号：").grid(row=0, column=0, sticky="w", pady=4)
        self.var_op_user = tk.StringVar(value=self._cred.get("operatorUserId", ""))
        ttk.Entry(self.adv_frame, textvariable=self.var_op_user, width=26).grid(
            row=0, column=1, sticky="ew", pady=4
        )

        ttk.Label(self.adv_frame, text="运营商额外密码：").grid(row=1, column=0, sticky="w", pady=4)
        self.var_op_pwd = tk.StringVar(value=self._cred.get("operatorPwd", ""))
        ttk.Entry(self.adv_frame, textvariable=self.var_op_pwd, show="•", width=26).grid(
            row=1, column=1, sticky="ew", pady=4
        )

        ttk.Label(self.adv_frame, text="保活间隔（秒）：").grid(row=2, column=0, sticky="w", pady=4)
        self.var_interval = tk.StringVar(value=str(self._cfg.get("check_interval", 180)))
        ttk.Entry(self.adv_frame, textvariable=self.var_interval, width=26).grid(
            row=2, column=1, sticky="ew", pady=4
        )

        ttk.Label(self.adv_frame, text="绑定物理网卡：").grid(row=3, column=0, sticky="w", pady=4)
        cur_bind = (self._cfg.get("bind_ip") or "").strip()
        self.var_bind_ip = tk.StringVar(value=cur_bind if cur_bind else _BIND_NONE_LABEL)
        self.cmb_bind_ip = ttk.Combobox(
            self.adv_frame,
            textvariable=self.var_bind_ip,
            values=[_BIND_NONE_LABEL] + ([cur_bind] if cur_bind else []),
            width=26,
        )
        self.cmb_bind_ip.grid(row=3, column=1, sticky="ew", pady=4)

        ttk.Label(self.adv_frame, text="连网防弹网页：").grid(row=4, column=0, sticky="w", pady=4)
        ncsi_frame = ttk.Frame(self.adv_frame)
        ncsi_frame.grid(row=4, column=1, sticky="ew", pady=4)
        self.var_ncsi_state = tk.StringVar(value="")
        ttk.Label(ncsi_frame, textvariable=self.var_ncsi_state, foreground="#555555").pack(
            side="left", padx=(0, 8)
        )
        self.btn_ncsi = ttk.Button(ncsi_frame, text="", command=self._on_toggle_ncsi_popup)
        self.btn_ncsi.pack(side="left")
        self._refresh_ncsi_ui()

        self.adv_frame.columnconfigure(1, weight=1)

        # 状态提示条
        self.var_status = tk.StringVar(value="")
        self.lbl_status = ttk.Label(main, textvariable=self.var_status, foreground="#2563eb", wraplength=390)
        self.lbl_status.grid(row=9, column=0, columnspan=2, sticky="w", pady=(8, 4))

        # 底部按钮
        btn_bar = ttk.Frame(main)
        btn_bar.grid(row=10, column=0, columnspan=2, sticky="e", pady=(10, 0))

        self.btn_test = ttk.Button(btn_bar, text="测试登录并保存", command=self._on_test_and_save)
        self.btn_test.pack(side="left", padx=(0, 8))

        self.btn_save = ttk.Button(btn_bar, text="仅保存", command=self._on_save_only)
        self.btn_save.pack(side="left", padx=(0, 8))

        ttk.Button(btn_bar, text="取消", command=self._on_close).pack(side="left")

        main.columnconfigure(1, weight=1)
        self.ent_user.focus_set()

    def _apply_window_icon(self) -> None:
        try:
            if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
                ico = Path(sys._MEIPASS) / "assets" / "app.ico"
            else:
                ico = Path(__file__).resolve().parents[3] / "assets" / "app.ico"
            if ico.exists():
                self.win.iconbitmap(default=str(ico))
        except Exception:
            pass

    def _center_window(self) -> None:
        self.win.update_idletasks()
        w = self.win.winfo_width()
        h = self.win.winfo_height()
        sw = self.win.winfo_screenwidth()
        sh = self.win.winfo_screenheight()
        x = max(0, (sw - w) // 2)
        y = max(0, (sh - h) // 2)
        self.win.geometry(f"+{x}+{y}")

    def _toggle_pwd(self) -> None:
        self.ent_pwd.config(show="" if self.var_show_pwd.get() else "•")

    def _toggle_adv(self) -> None:
        self._adv_visible = not self._adv_visible
        if self._adv_visible:
            self.adv_frame.grid(row=8, column=0, columnspan=2, sticky="ew", pady=(4, 4))
            self.btn_adv.config(text="▾ 收起高级设置")
        else:
            self.adv_frame.grid_forget()
            self.btn_adv.config(text="▸ 高级设置（额外账号 / 检测间隔 / 网卡绑定 / 防自动弹网页）")
        self.win.update_idletasks()

    def _refresh_ncsi_ui(self) -> None:
        suppressed = is_portal_popup_suppressed()
        if suppressed:
            self.var_ncsi_state.set("已关闭自动弹窗")
            self.btn_ncsi.config(text="恢复系统默认...")
        else:
            self.var_ncsi_state.set("系统默认（会弹）")
            self.btn_ncsi.config(text="关闭自动弹窗...")

    def _on_toggle_ncsi_popup(self) -> None:
        currently_suppressed = is_portal_popup_suppressed()
        target = not currently_suppressed
        if target:
            tip = (
                "将关闭 Windows 网络主动探测（EnableActiveProbing = 0），"
                "阻止连上校园网时自动弹出浏览器登录页，重启电脑后生效。\n\n"
                "说明：\n"
                "• 接下来会弹出一次 Windows 管理员权限（UAC）提示，请点击「是」；\n"
                "• 不影响本助手自动登录，也不影响右键「打开校园网门户」；\n"
                "• 副作用：任务栏右下角网络图标有时可能显示“无 Internet（小地球）”，"
                "微软商店/系统更新偶尔误判离线（浏览器、QQ、微信、游戏不受影响）。\n"
                "• 随时可回到这里一键恢复系统默认。\n\n"
                "确定要关闭连网自动弹登录页吗？"
            )
        else:
            tip = (
                "将恢复 Windows 默认网络主动探测（EnableActiveProbing = 1），重启电脑后生效。\n\n"
                "接下来会弹出一次 Windows 管理员权限（UAC）提示，请点击「是」。\n\n"
                "确定要恢复系统默认吗？"
            )
        if not messagebox.askyesno("连网防自动弹网页", tip, parent=self.win):
            return

        self.btn_ncsi.config(state="disabled")

        def worker():
            ok, msg = set_portal_popup_suppressed(target)

            def done():
                if not self.win.winfo_exists():
                    return
                self.btn_ncsi.config(state="normal")
                self._refresh_ncsi_ui()
                if ok:
                    messagebox.showinfo("设置成功", msg, parent=self.win)
                else:
                    messagebox.showwarning("未生效", msg, parent=self.win)

            self._post_ui(done)

        threading.Thread(target=worker, daemon=True).start()

    def _collect_and_validate(self) -> tuple[dict, dict] | None:
        username = self.var_user.get().strip()
        password = self.var_pwd.get()
        if not username:
            messagebox.showwarning("提示", "请输入学号/账号。", parent=self.win)
            return None
        if not password:
            messagebox.showwarning("提示", "请输入校园网密码。", parent=self.win)
            return None
        if any(ord(c) > 0xFF for c in password):
            messagebox.showerror("密码不支持", "密码包含中文等非 ASCII 字符，当前版本暂不支持。", parent=self.win)
            return None

        op_user = self.var_op_user.get().strip()
        op_pwd = self.var_op_pwd.get()
        if op_pwd and any(ord(c) > 0xFF for c in op_pwd):
            messagebox.showerror("密码不支持", "运营商密码包含不支持的字符。", parent=self.win)
            return None

        try:
            interval = max(30, int(self.var_interval.get().strip() or "180"))
        except ValueError:
            messagebox.showwarning("提示", "保活间隔请输入不小于 30 的整数（秒）。", parent=self.win)
            return None

        svc_label = self.var_svc.get()
        svc_code = (
            self._svc_codes[self._svc_labels.index(svc_label)]
            if svc_label in self._svc_labels
            else ""
        )

        wifi_val = self.var_wifi.get().strip()
        wifi_ssid = "" if (not wifi_val or wifi_val == _WIFI_NONE_LABEL) else wifi_val

        bind_ip = extract_ip_from_choice(self.var_bind_ip.get())

        cfg = dict(self._cfg)
        cfg["service"] = svc_code
        cfg["wifi_ssid"] = wifi_ssid
        cfg["check_interval"] = interval
        cfg["bind_ip"] = bind_ip

        cred = {
            "username": username,
            "password": password,
            "operatorUserId": op_user,
            "operatorPwd": op_pwd,
        }
        return cfg, cred

    def _persist(self, cfg: dict, cred: dict) -> None:
        save_credentials(cred)
        save_config(cfg)
        try:
            set_autostart(self.var_autostart.get())
        except Exception as e:
            log.warning("设置开机自启失败: %s", e)

    def _load_system_choices_async(self) -> None:
        tasks = _detect_legacy_tasks()
        wifis = list_saved_wifi_profiles()
        adapters = list_local_ipv4_adapters()

        def _update():
            if not self.win.winfo_exists():
                return
            if tasks:
                self.var_legacy_tip.set(
                    f"提示：检测到旧版计划任务（{', '.join(tasks)}）仍处于启用状态，正式长期使用时建议先停用旧任务，避免双开重复登录。"
                )
            cur_wifi = self.var_wifi.get().strip()
            wifi_values = [_WIFI_NONE_LABEL] + wifis
            if cur_wifi and cur_wifi not in wifi_values:
                wifi_values.append(cur_wifi)
            self.cmb_wifi.configure(values=wifi_values)

            cur_bind = extract_ip_from_choice(self.var_bind_ip.get())
            bind_values = [_BIND_NONE_LABEL] + [label for _, label in adapters]
            if cur_bind:
                matched = next((label for ip, label in adapters if ip == cur_bind), None)
                if matched:
                    self.var_bind_ip.set(matched)
                elif cur_bind not in bind_values:
                    bind_values.append(cur_bind)
            self.cmb_bind_ip.configure(values=bind_values)

        self._post_ui(_update)

    def _on_save_only(self) -> None:
        data = self._collect_and_validate()
        if not data:
            return
        cfg, cred = data
        self._persist(cfg, cred)
        messagebox.showinfo("已保存", "配置与加密凭据已保存，程序将在系统托盘后台运行。", parent=self.win)
        if self.on_saved:
            self.on_saved(False)
        self.win.destroy()

    def _on_test_and_save(self) -> None:
        if self._testing:
            return
        data = self._collect_and_validate()
        if not data:
            return
        cfg, cred = data
        self._testing = True
        self.btn_test.config(state="disabled")
        self.btn_save.config(state="disabled")
        self.lbl_status.config(foreground="#2563eb")
        self.var_status.set("正在检测网络并测试登录（最多约 10 秒），请稍候...")

        def worker():
            try:
                with login_mutex(timeout_ms=10000) as acquired:
                    if not acquired:
                        self._finish_test(False, "另一项登录正在进行中，请稍后再试。", cfg, cred)
                        return
                    portal = Portal(cfg)
                    state, url = probe(portal, cfg)
                    if state == "online":
                        self._finish_test(True, "当前网络已在线，配置已保存！", cfg, cred)
                        return
                    if state == "unreachable":
                        self._finish_test(False, "当前网络不可达，请确认已插好网线或连上校园网 Wi-Fi。", cfg, cred)
                        return
                    rc, msg = do_login(portal, cfg, cred, portal_url=url)
                    if rc == 0:
                        self._finish_test(True, f"测试成功：{msg}", cfg, cred)
                    elif rc == 6:
                        self._finish_test(
                            False,
                            f"未真正联网：{msg}。请先通过托盘「打开校园网门户」检查账号状态，或点击「仅保存」。",
                            cfg,
                            cred,
                        )
                    else:
                        self._finish_test(False, f"登录失败：{msg}", cfg, cred)
            except Exception as e:
                self._finish_test(False, f"测试异常：{e}", cfg, cred)

        threading.Thread(target=worker, daemon=True).start()

    def _finish_test(self, ok: bool, msg: str, cfg: dict, cred: dict) -> None:
        def ui_update():
            self._testing = False
            if not self.win.winfo_exists():
                return
            self.btn_test.config(state="normal")
            self.btn_save.config(state="normal")
            if ok:
                self._persist(cfg, cred)
                self.lbl_status.config(foreground="#16a34a")
                self.var_status.set(msg)
                messagebox.showinfo("成功", f"{msg}\n\n配置已保存，程序将常驻右下角托盘。", parent=self.win)
                if self.on_saved:
                    self.on_saved(True)
                self.win.destroy()
            else:
                self.lbl_status.config(foreground="#dc2626")
                self.var_status.set(msg)

        self._post_ui(ui_update)

    def _on_close(self) -> None:
        if not self._testing:
            self.win.destroy()
