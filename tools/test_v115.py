"""v1.1.5 回归测试：守护凭据解析与同步、凭据被拒退避、无弹窗提权、网络导入、DHCP 单次续租、SID 传递。"""
import json
import os
import shutil
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import daemon, network, storage  # noqa: E402
from app import web_app as web_app_mod  # noqa: E402
from app.web_app import Api, WebApp  # noqa: E402


def _with_env(**env):
    old = {k: os.environ.get(k) for k in env}
    os.environ.update({k: v for k, v in env.items()})

    class Ctx:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            for k, v in old.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
    return Ctx()


def _ts(h, m, s=0):
    return datetime(2026, 1, 1, h, m, s).timestamp()


def test_credentials_resolution_and_sync():
    base = Path(tempfile.mkdtemp(prefix="ysu_v115_cred_"))
    user = base / "user"
    svc = base / "svc"
    try:
        with _with_env(YSUNET_USER_DIR=str(user), YSUNET_SERVICE_DIR=str(svc)):
            ustore = storage.ConfigStore()
            assert ustore.upsert_account("u1", "pw1", "校园网")
            assert ustore.upsert_account("u2", "pw2", "中国电信")
            cfg = ustore.load()
            cfg.update({"username": "u1", "save_password": False, "password": "", "service": "校园网"})
            assert ustore.save(cfg)
            # 1) 未勾选记住密码，但账号列表有 u1 → 同步解析出有效口令写入服务目录
            assert storage.sync_service_store(ustore.load(), ustore)
            sstore = storage.ConfigStore(svc, machine_credentials=True)
            scfg = sstore.load()
            assert scfg["username"] == "u1" and sstore.resolved_account(scfg, "monitor")[:2] == ("u1", "pw1")
            with mock.patch.object(daemon, "_task_exists", return_value=True), \
                 mock.patch.object(daemon, "_mutex_held", return_value=False):
                st = daemon.service_status()
            assert st["config_ok"] is True, st

            # 2) 守护周期：服务配置活动口令为空但 accounts 有可用账号 → 使用该账号并带上运营商
            svc2 = base / "svc2"
            s2 = storage.ConfigStore(svc2, machine_credentials=True)
            assert s2.upsert_account("u4", "pw4", "中国移动")
            c2 = s2.load()
            c2.update({"username": "u4", "save_password": False, "password": "", "service": "校园网"})
            assert s2.save(c2)
            captured = {}
            link = {"link_ok": True, "wired_ok": False, "egress": "wifi", "iface_kind": "wifi",
                    "is_wifi": True, "ip": "10.0.0.2", "gateway": "10.0.0.1",
                    "interfaces": [{"index": 1}], "default_route": {"if_index": 1}}
            seq = iter([
                {"state": "unauthenticated", "link": link, "probes": [], "detail": "未认证"},
                {"state": "authenticated", "link": link, "probes": [], "detail": "通过"},
            ])
            orig = (daemon.network.probe_state, daemon.storage.wifi_current_ssid, daemon.check_and_recover)
            try:
                daemon.network.probe_state = lambda: next(seq)
                daemon.storage.wifi_current_ssid = lambda: "CampusWiFi"
                daemon.check_and_recover = lambda **kw: (
                    captured.update(kw) or {"action": "login", "online_after": True, "online_before": False,
                                            "message": "自动登录成功", "login_error": ""})
                with _with_env(YSUNET_SERVICE_DIR=str(svc2)):
                    summary = daemon._run_cycle(s2, 0, [])
            finally:
                daemon.network.probe_state, daemon.storage.wifi_current_ssid, daemon.check_and_recover = orig
            assert summary["online"] is True and summary["account"] == "u***", summary
            assert captured["cfg"]["username"] == "u4" and captured["cfg"]["service"] == "中国移动"
            assert captured["creds"]["password"] == "pw4", captured["creds"]

            # 3) 清除全部已保存账号：服务目录口令随之清空，config_ok 变为 False
            app = WebApp()
            app.service_sync_enabled = True
            app.store = ustore
            app.cfg = ustore.load()
            app._daemon_active = lambda: False
            installed = {"installed": True, "running": True, "config_ok": True, "orphan_running": False,
                         "task_installed": True}
            with mock.patch.object(web_app_mod, "_daemon_info", lambda: dict(installed)):
                r = Api(app).clear_saved()
            assert r["ok"] and not ustore.list_accounts()
            scfg = sstore.load()
            assert not sstore.resolved_account(scfg, "monitor")[1], "清空账号后服务目录不应残留有效口令"
            with mock.patch.object(daemon, "_task_exists", return_value=True), \
                 mock.patch.object(daemon, "_mutex_held", return_value=False):
                st = daemon.service_status()
            assert st["config_ok"] is False, st
            app.shutdown()
        print("[PASS] 守护凭据：accounts 回退解析、同步不再清空有效口令、清空账号后 config_ok 准确为 False")
    finally:
        shutil.rmtree(base, ignore_errors=True)


def test_failure_classification_and_backoff():
    cfg = {"drop_points": "08:00, 18:30", "drop_window_minutes": 10, "drop_fast_seconds": 15,
           "daemon_probe_interval": 60}
    # 凭据被拒：10 / 30 / 60 分钟退避，且在掉线高频窗口内也不加速
    assert daemon.compute_delay(cfg, False, 1, False, 0, _ts(8, 0), failure_kind="auth_rejected") == (600.0, False)
    assert daemon.compute_delay(cfg, False, 2, False, 0, _ts(8, 0), failure_kind="auth_rejected") == (1800.0, False)
    assert daemon.compute_delay(cfg, False, 9, False, 0, _ts(8, 0), failure_kind="auth_rejected") == (3600.0, False)
    # 链路/门户不可达仍享受高频窗口（首次 5s，多次失败后封顶到高频间隔 15s）
    assert daemon.compute_delay(cfg, False, 1, False, 0, _ts(8, 0), failure_kind="network") == (5.0, True)
    assert daemon.compute_delay(cfg, False, 4, False, 0, _ts(8, 0), failure_kind="network") == (15.0, True)
    # 无可用凭据 10 分钟后再试，不受高频加速
    assert daemon.compute_delay(cfg, False, 1, False, 0, _ts(8, 0), failure_kind="no_credentials") == (600.0, False)
    # 验证码暂停优先级最高
    assert daemon.compute_delay(cfg, False, 1, True, 1, _ts(8, 0), failure_kind="auth_rejected") == (1800.0, False)
    for text in ("Authentication failed: 密码错误", "Login failed: 用户名或密码错误", "CAS-SSO login failed, final URL: x"):
        assert daemon.is_auth_rejected(text), text
    assert not daemon.is_auth_rejected("Portal access failed. You may not be connected to the campus network.")

    # 守护周期把认证失败归类为 auth_rejected
    base = Path(tempfile.mkdtemp(prefix="ysu_v115_auth_"))
    try:
        svc = base / "svc"
        with _with_env(YSUNET_SERVICE_DIR=str(svc), YSUNET_USER_DIR=str(base / "user")):
            store = storage.ConfigStore(svc, machine_credentials=True)
            cfg2 = store.load()
            cfg2.update({"username": "u1", "password": "bad", "save_password": True, "service": "校园网"})
            assert store.save(cfg2)
            link = {"link_ok": True, "wired_ok": False, "egress": "wifi", "is_wifi": True,
                    "interfaces": [{"index": 1}], "default_route": {"if_index": 1}}
            seq = iter([
                {"state": "unauthenticated", "link": link, "probes": [], "detail": "未认证"},
                {"state": "unauthenticated", "link": link, "probes": [], "detail": "未认证"},
            ])
            orig = (daemon.network.probe_state, daemon.storage.wifi_current_ssid, daemon.check_and_recover)
            try:
                daemon.network.probe_state = lambda: next(seq)
                daemon.storage.wifi_current_ssid = lambda: "CampusWiFi"
                daemon.check_and_recover = lambda **kw: {
                    "action": "login", "online_before": False, "online_after": False,
                    "message": "自动登录失败：Authentication failed: 密码错误",
                    "login_error": "Authentication failed: 密码错误"}
                summary = daemon._run_cycle(store, 1, [])
            finally:
                daemon.network.probe_state, daemon.storage.wifi_current_ssid, daemon.check_and_recover = orig
            assert summary["online"] is False and summary["failure_kind"] == "auth_rejected", summary
        print("[PASS] 失败分级：凭据被拒 10/30/60 分钟退避且不参与高频加速；网络故障仍高频恢复")
    finally:
        shutil.rmtree(base, ignore_errors=True)


def test_gui_monitor_auth_backoff():
    base = Path(tempfile.mkdtemp(prefix="ysu_v115_gui_"))
    try:
        with _with_env(YSUNET_USER_DIR=str(base)):
            app = WebApp()
            app.service_sync_enabled = False
            app.store = storage.ConfigStore(base)
            app.cfg = app.store.load()
            app.cfg.update({"auto_reconnect_enabled": True, "auto_reconnect_interval": 5,
                            "drop_points": "00:00, 23:59", "drop_window_minutes": 120,
                            "drop_fast_seconds": 15})
            app._daemon_active = lambda: False
            app._poll_status = lambda *a, **k: {"online": False}
            orig = web_app_mod.check_and_recover
            web_app_mod.check_and_recover = lambda **kw: {
                "action": "login", "online_before": False, "online_after": False,
                "message": "自动登录失败：Authentication failed: 密码错误",
                "login_error": "Authentication failed: 密码错误"}
            try:
                app._auto_check_worker("monitor")
            finally:
                web_app_mod.check_and_recover = orig
            assert app._auth_reject_streak == 1
            assert app._next_check > time.time() + 500, "凭据被拒后 GUI 监控不应在掉线高频窗口 15 秒重试"
            app.shutdown()
        print("[PASS] GUI 自动重连：凭据被拒后同样进入 10 分钟退避，不参与高频窗口加速")
    finally:
        shutil.rmtree(base, ignore_errors=True)


def test_network_import_and_dhcp_scope():
    # _net_connection_profiles 不应因缺少 import os 抛 NameError
    assert isinstance(network._net_connection_profiles(), list)
    assert isinstance(network.wifi_interface_alias([]), str)
    captured = {}

    class R:
        returncode = 0
        stdout = b""
        stderr = b""

    def fake_run(args, **kwargs):
        captured["args"] = args
        captured["timeout"] = kwargs.get("timeout")
        return R()

    with mock.patch.object(storage.subprocess, "run", fake_run):
        ok, _msg = storage.dhcp_renew("WLAN")
    assert ok and captured["args"] == ["ipconfig", "/renew", "WLAN"] and captured["timeout"] == 12.0, captured
    print("[PASS] network 导入修复；DHCP 续租按接口、12 秒超时")


def test_elevation_no_popup_and_sid():
    sid = "S-1-5-21-1-2-3-1001"
    cmd = daemon._acl_command("C:/x", user_sid=sid)
    assert f"*{sid}:(OI)(CI)M" in cmd
    assert daemon._clean_sid("S-1-5-21-1-2-3-1001") == sid and daemon._clean_sid("S-1-x; rm") == ""

    base = Path(tempfile.mkdtemp(prefix="ysu_v115_cli_"))
    try:
        import run_web
        captured = {}

        def fake_install(user_sid=""):
            captured["sid"] = user_sid
            return True, "已安装并运行"

        with _with_env(YSUNET_USER_DIR=str(base / "user")):
            with mock.patch.object(sys, "argv", ["YSUNetLogin", "--install-service", "--job-id", "job9",
                                                 "--user-dir", str(base / "user"), "--user-sid", sid]), \
                 mock.patch.object(daemon, "install_service", fake_install):
                rc = run_web._run_cli_mode()
            res = daemon.read_action_result("job9")
        assert rc == 0 and captured.get("sid") == sid and res and res["ok"] and "已安装" in res["message"], (rc, captured, res)
        assert "install_cli_message" not in Path(run_web.__file__).read_text(encoding="utf-8")
        print("[PASS] 提权子进程：传入调用者 SID、仅写回结果后直接退出（不再弹模态 MessageBox）")
    finally:
        shutil.rmtree(base, ignore_errors=True)


if __name__ == "__main__":
    test_credentials_resolution_and_sync()
    test_failure_classification_and_backoff()
    test_gui_monitor_auth_backoff()
    test_network_import_and_dhcp_scope()
    test_elevation_no_popup_and_sid()
    print("ALL V1.1.5 TESTS PASSED")
