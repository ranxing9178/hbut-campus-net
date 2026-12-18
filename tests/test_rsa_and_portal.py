"""核心模块单元测试（不依赖外网与真实账号）。"""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from hbut_campus_net.diagnose import _redact_query
from hbut_campus_net.portal import extract_query_param, mask_secret, service_candidates
from hbut_campus_net.rsa_encrypt import (
    _bi_high_index_from_hex,
    encrypt_operator_password,
    encrypt_password,
    rsa_encrypt_raw,
)
from hbut_campus_net.storage import (
    atomic_write_text,
    dpapi_protect,
    dpapi_unprotect,
    get_data_dir,
    load_credentials,
    save_config,
    save_credentials,
)


class IsolatedTestCase(unittest.TestCase):
    """为每个测试分配独立的临时数据目录，绝不污染宿主机 %LOCALAPPDATA%\\HBUT-Campus-Net。"""

    def setUp(self) -> None:
        super().setUp()
        self._old_dir = os.environ.get("HBUT_CAMPUS_NET_DIR")
        self._tmp_dir = tempfile.TemporaryDirectory()
        os.environ["HBUT_CAMPUS_NET_DIR"] = self._tmp_dir.name

    def tearDown(self) -> None:
        try:
            if self._old_dir is None:
                os.environ.pop("HBUT_CAMPUS_NET_DIR", None)
            else:
                os.environ["HBUT_CAMPUS_NET_DIR"] = self._old_dir
        finally:
            self._tmp_dir.cleanup()
        super().tearDown()


class TestRSAEncrypt(IsolatedTestCase):
    # 使用固定合成模数测试分块与十六进制输出格式
    MODULUS = "a" * 256  # 1024-bit

    def test_high_index(self):
        self.assertEqual(_bi_high_index_from_hex(self.MODULUS), 63)

    def test_encrypt_password_deterministic(self):
        c1 = encrypt_password("TestPass123", self.MODULUS, "10001", mac="111111111")
        c2 = encrypt_password("TestPass123", self.MODULUS, "10001", mac="111111111")
        self.assertEqual(c1, c2)
        self.assertTrue(len(c1) > 0)
        self.assertTrue(all(ch in "0123456789abcdef " for ch in c1))

    def test_reject_non_latin1_password(self):
        with self.assertRaises(NotImplementedError):
            rsa_encrypt_raw("中文密码", self.MODULUS, "10001")

    def test_operator_password_does_not_append_mac(self):
        op_cipher = encrypt_operator_password("OpSecret99", self.MODULUS, "10001")
        expected = rsa_encrypt_raw("OpSecret99"[::-1], self.MODULUS, "10001")
        main_cipher = encrypt_password("OpSecret99", self.MODULUS, "10001")
        self.assertEqual(op_cipher, expected)
        self.assertNotEqual(op_cipher, main_cipher)


class TestPortalHelpers(IsolatedTestCase):
    def test_service_candidates_order(self):
        cfg = {"service": "DX"}
        svc_list = [{"serviceName": "default"}, {"serviceName": "LT"}, {"serviceName": "YD"}]
        self.assertEqual(
            service_candidates(cfg, "default", svc_list),
            ["DX", "default", "LT", "YD", ""],
        )

    def test_service_candidates_auto(self):
        cfg = {"service": ""}
        svc_list = [{"serviceName": "DX"}, {"serviceName": "LT"}]
        self.assertEqual(
            service_candidates(cfg, "default", svc_list),
            ["default", "DX", "LT", ""],
        )

    def test_mask_secret(self):
        self.assertEqual(mask_secret(""), "(空)")
        self.assertEqual(mask_secret("ab"), "a*")
        self.assertEqual(mask_secret("2023101234"), "2********4")

    def test_redact_query(self):
        from hbut_campus_net.diagnose import _redact_log_line

        q = "wlanuserip=198.51.100.25&wlanacname=HBUT&wlanparameter=aa-bb-cc-dd-ee-ff&mac=11-22-33"
        r = _redact_query(q)
        self.assertNotIn("198.51.100.25", r)
        self.assertNotIn("aa-bb-cc-dd-ee-ff", r)
        self.assertNotIn("11-22-33", r)
        self.assertIn("wlanacname=HBUT", r)

        line = r"2026-12-17 [INFO] 保存: C:\Users\alice\AppData\Local\HBUT-Campus-Net\config.json wlanparameter=aa-bb-cc-dd-ee-ff"
        redacted = _redact_log_line(line)
        self.assertNotIn("alice", redacted)
        self.assertNotIn("aa-bb-cc-dd-ee-ff", redacted)
        self.assertIn(r"C:\Users\<USER>", redacted)


class TestDPAPIStorage(IsolatedTestCase):
    def test_dpapi_roundtrip_including_empty(self):
        for secret in (b"hello-hbut-campus-net", b""):
            enc = dpapi_protect(secret)
            self.assertEqual(dpapi_unprotect(enc), secret)

    def test_credentials_save_and_load_isolated(self):
        with tempfile.TemporaryDirectory() as tmp:
            old = os.environ.get("HBUT_CAMPUS_NET_DIR")
            os.environ["HBUT_CAMPUS_NET_DIR"] = tmp
            try:
                cred = {
                    "username": "2023000001",
                    "password": "MySecretPassword!",
                    "operatorUserId": "",
                    "operatorPwd": "",
                }
                save_credentials(cred)
                raw = (Path(tmp) / "credential.bin").read_bytes()
                self.assertNotIn(b"MySecretPassword!", raw)
                loaded = load_credentials()
                self.assertEqual(loaded, cred)
            finally:
                if old is None:
                    os.environ.pop("HBUT_CAMPUS_NET_DIR", None)
                else:
                    os.environ["HBUT_CAMPUS_NET_DIR"] = old


    def test_atomic_write_leaves_no_temp_files(self):
        target = get_data_dir() / "atomic_check.txt"
        atomic_write_text(target, "first")
        atomic_write_text(target, "second")
        save_config({"service": "DX", "check_interval": 180})
        self.assertEqual(target.read_text(encoding="utf-8"), "second")
        leftovers = list(get_data_dir().glob("*.tmp"))
        self.assertEqual(leftovers, [])


class TestTrayMenuSignatures(IsolatedTestCase):
    def test_tray_menu_builds_without_signature_error(self):
        from hbut_campus_net.gui.tray import TrayApp

        # 不创建真实 Tk 窗口，仅验证 pystray.MenuItem 对所有回调签名的校验
        dummy = object.__new__(TrayApp)
        dummy._status_text = "测试"
        menu = dummy._build_menu()
        self.assertIsNotNone(menu)

    def test_shared_mutex_name_matches_legacy(self):
        from hbut_campus_net import portal

        self.assertEqual(portal._LOGIN_MUTEX_NAME, "Local\\CampusNetLoginMutex")

    def test_pseudo_success_returns_rc_6(self):
        from unittest.mock import patch

        from hbut_campus_net import portal as p

        class FakePortal:
            def request(self, url, data=None, referer=None, follow_redirect=True, extra_headers=None):
                if "index.jsp" in url:
                    return 200, {}, b"<html></html>"
                if "method=pageInfo" in url:
                    return 200, {}, b'{"passwordEncrypt":"false","validCodeUrl":""}'
                if "method=getServices" in url:
                    return 200, {}, b'{"defaultService":"","serviceJson":[]}'
                if "method=login" in url:
                    return 200, {}, b'{"result":"success","message":""}'
                return 200, {}, b"{}"

        cfg = {"service": "DX"}
        cred = {"username": "2023000001", "password": "secret"}
        with patch.object(p, "wait_online", return_value=(False, None)):
            rc, msg = p.do_login(
                FakePortal(),
                cfg,
                cred,
                portal_url="http://172.16.54.18/eportal/index.jsp?wlanuserip=10.0.0.1",
            )
        self.assertEqual(rc, 6)
        self.assertIn("拦截", msg)

    def test_tray_pseudo_success_circuit_breaker(self):
        from hbut_campus_net.gui.tray import TrayApp

        dummy = object.__new__(TrayApp)
        dummy._auth_blocked = False
        dummy._pseudo_success_count = 0
        dummy._next_wait_override = None
        states = []
        notifies = []
        dummy._set_status = lambda s, t: states.append((s, t))
        dummy._notify = lambda m: notifies.append(m)

        dummy._handle_login_result(6, "假成功", 30)
        self.assertFalse(dummy._auth_blocked)
        self.assertEqual(dummy._next_wait_override, 60)

        dummy._handle_login_result(6, "假成功", 30)
        self.assertFalse(dummy._auth_blocked)
        self.assertEqual(dummy._next_wait_override, 180)

        dummy._handle_login_result(6, "假成功", 30)
        self.assertTrue(dummy._auth_blocked)
        self.assertEqual(states[-1][0], "paused")
        self.assertEqual(len(notifies), 1)

    def test_autostart_refresh_if_moved(self):
        from unittest.mock import patch

        from hbut_campus_net import autostart

        with patch.object(autostart, "get_registered_autostart_command", return_value='"C:\\Old\\app.exe"'), \
             patch.object(autostart, "get_autostart_command", return_value='"D:\\New\\app.exe"'), \
             patch.object(autostart, "set_autostart") as mock_set:
            changed = autostart.refresh_autostart_if_moved()
            self.assertTrue(changed)
            mock_set.assert_called_once_with(True)

        with patch.object(autostart, "get_registered_autostart_command", return_value=None), \
             patch.object(autostart, "set_autostart") as mock_set:
            changed = autostart.refresh_autostart_if_moved()
            self.assertFalse(changed)
            mock_set.assert_not_called()

    def test_netwatch_debounce_coalesces_events(self):
        import time

        from hbut_campus_net.netwatch import NetworkChangeWatcher

        hits = []
        w = NetworkChangeWatcher(lambda: hits.append(1), debounce_sec=0.5)
        w._schedule_callback()
        w._schedule_callback()
        w._schedule_callback()
        time.sleep(0.7)
        w.stop()
        self.assertEqual(len(hits), 1)

    def test_portal_home_url_never_returns_admin_page(self):
        from unittest.mock import patch

        from hbut_campus_net import portal as p

        # 1) 未认证时，直接返回 302 发现的学生登录页
        live_url = "http://172.16.54.18/eportal/index.jsp?wlanuserip=10.0.0.1&wlanacname=logic"
        with patch.object(p, "probe", return_value=("portal", live_url)), \
             patch.object(p, "_save_portal_url"):
            self.assertEqual(p.get_portal_home_url({}), live_url)

        # 2) 已在线且有会话记录时，返回学生在线状态/注销页 success.jsp，而非 /eportal/ 管理员页
        with patch.object(p, "probe", return_value=("online", None)), \
             patch.object(p, "load_last_session", return_value={"base": "http://172.16.54.18", "userIndex": "abc123"}):
            self.assertEqual(
                p.get_portal_home_url({}),
                "http://172.16.54.18/eportal/success.jsp?userIndex=abc123",
            )

        # 3) 已在线且既无会话也无缓存（首次运行原本就在线）：返回 None + 提示，绝不打开 msftconnecttest 跳 MSN 首页
        with patch.object(p, "probe", return_value=("online", None)), \
             patch.object(p, "load_last_session", return_value=None), \
             patch.object(p, "_load_cached_portal_url", return_value=None):
            url, reason = p.resolve_portal_home_url({"portal_host": "172.16.54.18"})
            self.assertIsNone(url)
            self.assertIn("已在线", reason)

        # 4) 断网且无缓存时，兜底到 captive portal 重定向页，绝不打开管理员后台
        with patch.object(p, "probe", return_value=("unreachable", None)), \
             patch.object(p, "_load_cached_portal_url", return_value=None):
            self.assertEqual(
                p.get_portal_home_url({"portal_host": "172.16.54.18"}),
                "http://www.msftconnecttest.com/redirect",
            )

    def test_logout_without_session_returns_rc2_and_logout_all_works(self):
        from unittest.mock import patch

        from hbut_campus_net import portal as p

        with patch.object(p, "load_last_session", return_value=None), \
             patch.object(p, "probe", return_value=("online", None)):
            rc, msg = p.do_logout({"portal_host": "172.16.54.18"})
            self.assertEqual(rc, 2)
            self.assertIn("并非由本助手登录", msg)

        called = []

        class FakePortal:
            def __init__(self, cfg):
                pass

            def request(self, url, data=None, referer=None, follow_redirect=True, extra_headers=None):
                called.append((url, data.decode("utf-8")))
                return 200, {}, '{"result":"success","message":"下线成功"}'.encode("utf-8")

        with patch.object(p, "Portal", FakePortal), \
             patch.object(p, "load_last_session", return_value=None), \
             patch.object(p, "clear_last_session"):
            rc, msg = p.do_logout_all(
                {"portal_host": "172.16.54.18"},
                {"username": "2023000001", "password": "secret"},
            )
            self.assertEqual(rc, 0)
            self.assertIn("下线成功", msg)
            self.assertEqual(len(called), 1)
            self.assertIn("method=logoutByUserIdAndPass", called[0][0])
            self.assertIn("userId=2023000001&pass=secret", called[0][1])

    def test_legacy_task_csv_ignores_disabled(self):
        from hbut_campus_net.gui.settings import _is_schtasks_csv_active

        self.assertFalse(_is_schtasks_csv_active('"\\CampusNet-Login","N/A","Disabled"\n'))
        self.assertFalse(_is_schtasks_csv_active('"\\CampusNet-Watch","N/A","已禁用"\n'))
        self.assertTrue(_is_schtasks_csv_active('"\\CampusNet-Login","2026/12/18 08:00:00","Ready"\n'))
        self.assertTrue(_is_schtasks_csv_active('"\\CampusNet-Watch","N/A","Running"\n'))
        self.assertTrue(_is_schtasks_csv_active('"\\CampusNet-Watch","N/A","就绪"\n'))

    def test_operator_password_error_stops_immediately(self):
        from hbut_campus_net import portal as p

        self.assertFalse(p.is_service_bind_error("运营商用户认证失败,失败原因[运营商账号密码错误]"))
        self.assertTrue(p.is_service_bind_error("用户未绑定运营商账号"))

        calls = []

        class FakePortal:
            def request(self, url, data=None, referer=None, follow_redirect=True, extra_headers=None):
                if "index.jsp" in url:
                    return 200, {}, b"<html></html>"
                if "method=pageInfo" in url:
                    return 200, {}, b'{"passwordEncrypt":"false","validCodeUrl":""}'
                if "method=getServices" in url:
                    return 200, {}, b'{"defaultService":"","serviceJson":[{"serviceName":"default"}]}'
                if "method=login" in url:
                    calls.append(data.decode("utf-8"))
                    return 200, {}, '{"result":"fail","message":"运营商用户认证失败,失败原因[运营商账号密码错误]"}'.encode("utf-8")
                return 200, {}, b"{}"

        rc, msg = p.do_login(
            FakePortal(),
            {"service": "DX"},
            {"username": "2023000001", "password": "wrong"},
            portal_url="http://172.16.54.18/eportal/index.jsp?wlanuserip=10.0.0.1",
        )
        self.assertEqual(rc, 1)
        self.assertEqual(len(calls), 1)
        self.assertIn("密码错误", msg)

    def test_tray_paused_recovers_online_and_fast_retries_on_net_change(self):
        import threading
        import time
        from unittest.mock import patch

        from hbut_campus_net.gui import tray as tray_mod
        from hbut_campus_net.gui.tray import TrayApp

        dummy = object.__new__(TrayApp)
        dummy._wake_event = threading.Event()
        dummy._auth_blocked = True
        dummy._manual_logout_until = 0.0
        dummy._pseudo_success_count = 0
        dummy._wifi_fail_count = 0
        dummy._wifi_next_try_at = 0.0
        dummy._started_at = time.monotonic() - 120.0
        dummy._fast_retry_until = 0.0
        dummy._fast_retry_count = 0
        dummy._next_wait_override = None
        states = []
        dummy._set_status = lambda s, t: states.append((s, t))

        # 1) 暂停态遇到 portal（未认证）：绝不自动登录
        with patch.object(tray_mod, "load_config", return_value={"wifi_ssid": ""}), \
             patch.object(tray_mod, "load_credentials", return_value={"username": "u", "password": "p"}), \
             patch.object(tray_mod, "probe", return_value=("portal", "http://172.16.54.18/eportal/index.jsp?a=1")), \
             patch.object(tray_mod, "do_login") as mock_login:
            dummy._check_once()
            mock_login.assert_not_called()
            self.assertTrue(dummy._auth_blocked)

        # 2) 保护期内仍在线（或用户已连上网）：即使处于暂停态也会恢复为绿灯在线
        with patch.object(tray_mod, "load_config", return_value={"wifi_ssid": ""}), \
             patch.object(tray_mod, "load_credentials", return_value={"username": "u", "password": "p"}), \
             patch.object(tray_mod, "probe", return_value=("online", None)):
            dummy._check_once()
            self.assertFalse(dummy._auth_blocked)
            self.assertEqual(states[-1][0], "online")

        # 3) 插拔网线触发 _on_network_changed 后遇到短暂 unreachable：启动 3s -> 5s 快速复检，不傻等 180s
        dummy._on_network_changed()
        with patch.object(tray_mod, "load_config", return_value={"wifi_ssid": ""}), \
             patch.object(tray_mod, "load_credentials", return_value={"username": "u", "password": "p"}), \
             patch.object(tray_mod, "probe", return_value=("unreachable", None)):
            dummy._check_once()
            self.assertEqual(dummy._next_wait_override, 3)
            dummy._check_once()
            self.assertEqual(dummy._next_wait_override, 5)

    def test_wifi_parsers_cn_and_en(self):
        from hbut_campus_net.wifi import parse_interface_state, parse_saved_profiles

        sample_profiles = """
接口 WLAN 上的配置文件:
    所有用户配置文件 : HBUT-WLAN
    所有用户配置文件 : MyPhoneHotspot
    All User Profile     : HBUT-5G
"""
        self.assertEqual(parse_saved_profiles(sample_profiles), ["HBUT-WLAN", "MyPhoneHotspot", "HBUT-5G"])

        self.assertEqual(parse_interface_state("    状态                   : 已连接\n    SSID                   : MyPhone"), ("connected", "MyPhone"))
        self.assertEqual(parse_interface_state("    状态                   : 已断开连接"), ("disconnected", ""))
        self.assertEqual(parse_interface_state("    State                  : associating"), ("connecting", ""))
        self.assertEqual(parse_interface_state("系统上没有无线接口。"), ("unavailable", ""))

    def test_netinfo_virtual_filter_and_ip_extract(self):
        from hbut_campus_net.netinfo import extract_ip_from_choice, is_virtual_adapter

        self.assertTrue(is_virtual_adapter("Clash", "Clash Meta Wintun"))
        self.assertTrue(is_virtual_adapter("MetaCubeX Tunnel", ""))
        self.assertTrue(is_virtual_adapter("VMware Network Adapter VMnet8", ""))
        self.assertFalse(is_virtual_adapter("以太网", "Realtek Gaming 2.5GbE Family Controller"))
        self.assertFalse(is_virtual_adapter("以太网 2", "Broadcom NetXtreme Meta Gigabit Adapter"))
        self.assertEqual(extract_ip_from_choice("以太网 (198.51.100.10)"), "198.51.100.10")
        self.assertEqual(extract_ip_from_choice("不绑定（自动选择）"), "")

    def test_tray_wifi_polite_grace_and_no_steal(self):
        import time
        from unittest.mock import patch

        from hbut_campus_net.gui import tray as tray_mod
        from hbut_campus_net.gui.tray import TrayApp

        dummy = object.__new__(TrayApp)
        dummy._started_at = time.monotonic()  # 刚启动，处于 6 秒礼让期
        dummy._wifi_fail_count = 0
        dummy._wifi_next_try_at = 0.0
        dummy._next_wait_override = None
        dummy._set_status = lambda s, t: None

        # 1) 刚启动 6 秒内，绝不抢连 Wi-Fi
        with patch.object(tray_mod, "connect_wifi_profile") as mock_conn:
            handled = dummy._maybe_connect_campus_wifi({"wifi_ssid": "HBUT-WLAN"})
            self.assertTrue(handled)
            mock_conn.assert_not_called()

        # 2) 过礼让期后，如果已经连上手机热点（connected），绝不抢网
        dummy._started_at = time.monotonic() - 20.0
        with patch.object(tray_mod, "get_wifi_interface_state", return_value=("connected", "MyPhone")), \
             patch.object(tray_mod, "connect_wifi_profile") as mock_conn:
            handled = dummy._maybe_connect_campus_wifi({"wifi_ssid": "HBUT-WLAN"})
            self.assertFalse(handled)
            mock_conn.assert_not_called()

        # 3) 彻底断开（disconnected）时才出手连接
        with patch.object(tray_mod, "get_wifi_interface_state", return_value=("disconnected", "")), \
             patch.object(tray_mod, "connect_wifi_profile", return_value=(True, "ok")) as mock_conn:
            handled = dummy._maybe_connect_campus_wifi({"wifi_ssid": "HBUT-WLAN"})
            self.assertTrue(handled)
            mock_conn.assert_called_once_with("HBUT-WLAN")

    def test_arrears_error_includes_service_hint(self):
        from hbut_campus_net import portal as p

        class FakePortal:
            def request(self, url, data=None, referer=None, follow_redirect=True, extra_headers=None):
                if "index.jsp" in url:
                    return 200, {}, b"<html></html>"
                if "method=pageInfo" in url:
                    return 200, {}, b'{"passwordEncrypt":"false","validCodeUrl":""}'
                if "method=getServices" in url:
                    return 200, {}, b'{"defaultService":"","serviceJson":[]}'
                if "method=login" in url:
                    return 200, {}, '{"result":"fail","message":"您的账户已欠费"}'.encode("utf-8")
                return 200, {}, b"{}"

        rc, msg = p.do_login(
            FakePortal(),
            {"service": "default"},
            {"username": "2023000001", "password": "secret"},
            portal_url="http://172.16.54.18/eportal/index.jsp?wlanuserip=10.0.0.1",
        )
        self.assertEqual(rc, 1)
        self.assertIn("运营商选错", msg)

    def test_ncsi_read_and_toggle_mocked(self):
        from unittest.mock import MagicMock, patch

        from hbut_campus_net import ncsi

        fake_key = MagicMock()
        fake_key.__enter__.return_value = fake_key
        with patch.object(ncsi.winreg, "OpenKey", return_value=fake_key):
            with patch.object(ncsi.winreg, "QueryValueEx", return_value=(0, 4)):
                self.assertTrue(ncsi.is_portal_popup_suppressed())
            with patch.object(ncsi.winreg, "QueryValueEx", return_value=(1, 4)):
                self.assertFalse(ncsi.is_portal_popup_suppressed())
            with patch.object(ncsi.winreg, "QueryValueEx", side_effect=FileNotFoundError):
                self.assertFalse(ncsi.is_portal_popup_suppressed())

        # 用户在 UAC 弹窗点取消时返回失败且不误报生效
        with patch.object(ncsi, "_write_ncsi_direct", return_value=False), \
             patch.object(ncsi, "_run_elevated_reg_set", return_value=(False, "已取消管理员授权")):
            ok, msg = ncsi.set_portal_popup_suppressed(True)
            self.assertFalse(ok)
            self.assertIn("取消", msg)

        # 提权写入成功且校验通过
        with patch.object(ncsi, "_write_ncsi_direct", return_value=False), \
             patch.object(ncsi, "_run_elevated_reg_set", return_value=(True, "")), \
             patch.object(ncsi, "is_portal_popup_suppressed", return_value=True):
            ok, msg = ncsi.set_portal_popup_suppressed(True)
            self.assertTrue(ok)
            self.assertIn("重启电脑后生效", msg)

    def test_uninstall_guards_and_isolated_cleanup(self):
        import sys
        from unittest.mock import patch

        from hbut_campus_net import uninstall

        # 源码模式下绝不返回 python.exe
        self.assertIsNone(uninstall.get_self_exe_to_delete())

        # 打包模式下正确识别自定义 exe，但仍拦截 python.exe
        with patch.object(sys, "frozen", True, create=True), \
             patch.object(sys, "executable", r"D:\AI Agent项目集合\HBUT-Campus-Net.exe"):
            self.assertEqual(
                uninstall.get_self_exe_to_delete(),
                Path(r"D:\AI Agent项目集合\HBUT-Campus-Net.exe").resolve(),
            )
        with patch.object(sys, "frozen", True, create=True), \
             patch.object(sys, "executable", r"C:\Python313\python.exe"):
            self.assertIsNone(uninstall.get_self_exe_to_delete())

        # 清理脚本正确转义含单引号/中文/空格的路径
        script = uninstall.build_cleanup_script(
            Path(r"C:\Users\O'Neil\AppData\Local\HBUT-Campus-Net"),
            Path(r"D:\我的 工具\HBUT-Campus-Net.exe"),
        )
        self.assertIn("O''Neil", script)
        self.assertIn("HBUT-Campus-Net.exe", script)

        # 隔离目录执行 perform_uninstall，验证清理自启与数据目录
        with tempfile.TemporaryDirectory() as tmp:
            fake_dir = Path(tmp) / "HBUT-Campus-Net"
            fake_dir.mkdir()
            (fake_dir / "config.json").write_text("{}", encoding="utf-8")
            with patch.object(uninstall, "get_data_dir", return_value=fake_dir), \
                 patch.object(uninstall, "set_autostart") as mock_auto, \
                 patch.object(uninstall, "is_portal_popup_suppressed", return_value=False), \
                 patch.object(uninstall, "_spawn_delayed_cleanup") as mock_spawn:
                ok, notes = uninstall.perform_uninstall(restore_ncsi=True, delete_self_exe=True)
                self.assertTrue(ok)
                mock_auto.assert_called_once_with(False)
                self.assertFalse(fake_dir.exists())
                mock_spawn.assert_not_called()
                self.assertTrue(any("开机自启" in n for n in notes))

    def test_login_extracts_query_mac_and_separates_operator_pwd_encryption(self):
        import urllib.parse
        from unittest.mock import patch

        from hbut_campus_net import portal as p

        modulus = "a" * 256
        submitted_bodies: list[str] = []

        class FakePortal:
            def request(self, url, data=None, referer=None, follow_redirect=True, extra_headers=None):
                if "index.jsp" in url:
                    return 200, {}, b"<html></html>"
                if "method=pageInfo" in url:
                    body = f'{{"passwordEncrypt":"true","publicKeyModulus":"{modulus}","publicKeyExponent":"10001","validCodeUrl":""}}'
                    return 200, {}, body.encode("utf-8")
                if "method=getServices" in url:
                    return 200, {}, b'{"defaultService":"","serviceJson":[]}'
                if "method=login" in url:
                    submitted_bodies.append(data.decode("utf-8"))
                    return 200, {}, b'{"result":"success","userIndex":"u1"}'
                return 200, {}, b"{}"

        self.assertEqual(extract_query_param("wlanuserip=10.0.0.1&MAC=aabbcc112233&t=1", "mac"), "aabbcc112233")
        self.assertEqual(extract_query_param("wlanuserip=10.0.0.1", "mac"), "")

        with patch.object(p, "wait_online", return_value=(True, None)):
            rc, _ = p.do_login(
                FakePortal(),
                {"service": "LT"},
                {
                    "username": "2023000001",
                    "password": "MainPass!",
                    "operatorUserId": "op_user",
                    "operatorPwd": "OpPass!",
                },
                portal_url="http://172.16.54.18/eportal/index.jsp?wlanuserip=10.0.0.1&mac=aabbcc112233",
            )
        self.assertEqual(rc, 0)
        self.assertEqual(len(submitted_bodies), 1)
        params = dict(item.split("=", 1) for item in submitted_bodies[0].split("&"))
        decoded_pwd = urllib.parse.unquote(urllib.parse.unquote(params["password"]))
        decoded_op = urllib.parse.unquote(urllib.parse.unquote(params["operatorPwd"]))
        self.assertEqual(decoded_pwd, encrypt_password("MainPass!", modulus, "10001", mac="aabbcc112233"))
        self.assertEqual(decoded_op, encrypt_operator_password("OpPass!", modulus, "10001"))

    def test_bind_ip_registers_both_http_and_https_handlers(self):
        from hbut_campus_net.portal import Portal, _BindHTTPHandler, _BindHTTPSHandler

        p = Portal({"bind_ip": "10.0.0.2"})
        for opener in (p.opener, p.probe_opener):
            self.assertTrue(any(isinstance(h, _BindHTTPHandler) for h in opener.handlers))
            self.assertTrue(any(isinstance(h, _BindHTTPSHandler) for h in opener.handlers))

    def test_no_pep701_backslash_inside_fstring_expressions(self):
        import ast

        repo_root = Path(__file__).resolve().parents[1]
        py_files = (
            list((repo_root / "src").rglob("*.py"))
            + list((repo_root / "tests").rglob("*.py"))
            + list((repo_root / "scripts").rglob("*.py"))
            + [repo_root / "run_app.py"]
        )
        offenders: list[str] = []
        for path in py_files:
            if not path.exists():
                continue
            source = path.read_text(encoding="utf-8")
            tree = ast.parse(source, filename=str(path))
            for node in ast.walk(tree):
                if isinstance(node, ast.FormattedValue):
                    seg = ast.get_source_segment(source, node.value) or ""
                    if "\\" in seg:
                        offenders.append(f"{path.name}:{node.lineno}: {seg}")
        self.assertEqual(offenders, [], f"发现不兼容 Python 3.10/3.11 的 f-string 反斜杠表达式: {offenders}")


if __name__ == "__main__":
    unittest.main()
