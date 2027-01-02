"""v1.2.0 断线重连与掉线高频检测加固回归测试。

覆盖：离线退避不跳过高频窗口起点、WiFi 失败排除列表轮换、登录后状态复核异常不误判失败、
GUI 验证码暂停与凭据变更后重新排期、监控线程唤醒事件清除与守护停止后自动接管。
"""
import os
import shutil
import sys
import tempfile
import threading
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import daemon, storage  # noqa: E402
from app import web_app as web_app_mod  # noqa: E402
from app.automation import check_and_recover  # noqa: E402
from app.web_app import Api, WebApp  # noqa: E402
from vendor.ysu_net_login.ruijie_client import RuijieClient  # noqa: E402


def _ts(h, m, s=0):
    return datetime(2026, 1, 1, h, m, s).timestamp()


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


def test_offline_backoff_wakes_before_fast_window():
    cfg = {"drop_points": "08:00, 14:00", "drop_window_minutes": 5, "drop_fast_seconds": 15,
           "daemon_probe_interval": 60}
    # 13:50 离线已失败 4 次（退避约 10 分钟），距 13:55 高频窗口开始仅 300 秒 → 应提前到窗口开始前
    delay, fast = daemon.compute_delay(cfg, False, 4, False, 0, _ts(13, 50), failure_kind="network")
    assert delay == 300.0 and fast is False, (delay, fast)
    # 距窗口开始超过退避上限时不强行缩短：仍按 540–660 秒抖动的退避
    d2, fast2 = daemon.compute_delay(cfg, False, 4, False, 0, _ts(7, 30), failure_kind="network")
    assert 540 <= d2 <= 660 and fast2 is False, (d2, fast2)
    # 进入窗口后压到高频间隔
    assert daemon.compute_delay(cfg, False, 4, False, 0, _ts(7, 57), failure_kind="network") == (15.0, True)
    # 距窗口开始不足 1 秒 → 至少等待 1 秒，随后进入窗口
    d3, fast3 = daemon.compute_delay(cfg, False, 4, False, 0, _ts(13, 54, 59) + 0.5, failure_kind="network")
    assert d3 == 1.0 and fast3 is False, (d3, fast3)
    # 验证码 / 凭据被拒 / 无凭据仍不参与高频加速
    assert daemon.compute_delay(cfg, False, 4, False, 0, _ts(13, 50), failure_kind="auth_rejected")[1] is False
    assert daemon.compute_delay(cfg, False, 4, True, 1, _ts(13, 52)) == (1800.0, False)
    assert daemon.compute_delay(cfg, False, 4, False, 0, _ts(13, 52), failure_kind="no_credentials") == (600.0, False)
    print("[PASS] 守护离线退避会在下一个高频窗口开始前提前唤醒，不跳过短窗口")


def test_wifi_failure_exclusion_rotates_profiles():
    assert daemon._wifi_exclude_list(["CampusWiFi", "BackupWiFi"], ["CampusWiFi", "BackupWiFi"]) == ["BackupWiFi"]
    assert daemon._wifi_exclude_list(["CampusWiFi", "BackupWiFi", "third"], ["CampusWiFi", "BackupWiFi", "third"]) == ["BackupWiFi", "third"]
    assert daemon._wifi_exclude_list(["CampusWiFi"], ["CampusWiFi", "BackupWiFi"]) == ["CampusWiFi"]
    assert daemon._wifi_exclude_list([], ["CampusWiFi"]) == []

    base = Path(tempfile.mkdtemp(prefix="ysu_v125_wifi_"))
    svc = base / "svc"
    try:
        with _with_env(YSUNET_SERVICE_DIR=str(svc), YSUNET_USER_DIR=str(base / "user")):
            store = storage.ConfigStore(svc, machine_credentials=True)
            cfg = store.load()
            cfg.update({"username": "u1", "password": "pw", "save_password": True,
                        "service": "校园网", "wifi_last_ssid": "A", "auto_wifi": True})
            assert store.save(cfg)
            no_link = {"state": "no_link", "link": {"link_ok": False, "interfaces": [], "egress": "none"},
                       "probes": [], "detail": "无链路"}
            tried, excludes = [], []
            orig = (storage.wifi_profiles, storage.wifi_current_ssid, storage._wifi_visible_saved,
                    storage.choose_wifi_target, storage.auto_wifi_connect,
                    daemon.network.probe_state, daemon.check_and_recover, daemon.storage.wifi_current_ssid)
            real_choose = storage.choose_wifi_target

            def fake_auto(preferred="", last="", wait_seconds=12.0, exclude=None):
                excludes.append(list(exclude or []))
                picked = real_choose(preferred, ["A", "B"], "", last, exclude=exclude)
                tried.append(picked)
                return False, f"已发送连接请求，但未能确认连接到 {picked}"

            try:
                storage.wifi_profiles = lambda: ["A", "B"]
                storage.wifi_current_ssid = lambda: ""
                storage._wifi_visible_saved = lambda profiles: []
                storage.auto_wifi_connect = fake_auto
                daemon.network.probe_state = lambda: dict(no_link)
                def _no_login(**kw):
                    raise AssertionError("无链路时不应调用登录")
                daemon.check_and_recover = _no_login
                failed = []
                for i in range(5):
                    summary = daemon._run_cycle(store, i, failed)
                    assert summary["online"] is False and summary["action"] == "wifi_connect", summary
                # 无修复时第 3 轮起排除列表覆盖全部 SSID，会一直重试 last=A；修复后应在 A/B 间轮换
                assert tried == ["A", "B", "A", "B", "A"], tried
                assert excludes[0] == [] and excludes[1] == ["A"] and excludes[2] == ["B"], excludes
            finally:
                (storage.wifi_profiles, storage.wifi_current_ssid, storage._wifi_visible_saved,
                 storage.choose_wifi_target, storage.auto_wifi_connect,
                 daemon.network.probe_state, daemon.check_and_recover, daemon.storage.wifi_current_ssid) = orig
        print("[PASS] WiFi 失败排除列表覆盖全部已保存热点时会丢弃最早失败项并轮换，不再卡死在同一 SSID")
    finally:
        shutil.rmtree(base, ignore_errors=True)


def test_login_verify_error_not_false_failure():
    # 1) 门户状态复核返回 error 时应视为“未知”，回退到登录结果 True
    class FakeClient:
        def __init__(self, proxies=None):
            pass

        def get_status(self):
            return {"online": False, "data": {}, "error": "portal status unavailable"}

        def login(self, username, password, service="校园网", captcha=None):
            return True

    calls = []
    res = check_and_recover(
        cfg={"username": "u1", "service": "校园网", "auto_reconnect_use_saved_account": True},
        creds={"username": "u1", "password": "pw", "reconnect_password": ""},
        reason="monitor",
        client_factory=lambda proxies=None: (calls.append(1) or FakeClient(proxies)),
    )
    assert res["action"] == "login" and res["online_before"] is False and res["online_after"] is True, res
    assert "成功" in res["message"] and not res["login_error"], res
    assert len(calls) >= 2

    # 2) RuijieClient.get_status：内部异常应带 error 字段，未登录重定向不带 error
    client = object.__new__(RuijieClient)
    client.check_login_status = lambda: (False, None)
    r = client.get_status()
    assert r["online"] is False and r.get("error"), r
    client.check_login_status = lambda: (False, "https://auth1.ysu.edu.cn/eportal/redirect.jsp")
    r2 = client.get_status()
    assert r2["online"] is False and not r2.get("error"), r2
    print("[PASS] 登录成功后的状态复核查询异常不再误报失败；get_status 能区分查询异常与未登录")


def test_gui_captcha_backoff_and_credential_rearm():
    base = Path(tempfile.mkdtemp(prefix="ysu_v125_gui_"))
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
                "message": "自动登录失败：Login failed: 验证码错误",
                "login_error": "Login failed: 验证码错误"}
            try:
                app._auto_check_worker("monitor")
                assert app._captcha_streak == 1 and app._auth_reject_streak == 0
                assert time.time() + 1700 < app._next_check <= time.time() + 1810, app._next_check - time.time()
                app._auto_check_worker("monitor")
                app._auto_check_worker("monitor")
                assert app._captcha_streak == 3
                assert app._next_check > time.time() + 3500, "连续 3 次需要验证码后应暂停 60 分钟"
                # 保存账号后解除暂停/退避，并在约 1 秒后重试（而不是继续等待 60 分钟）
                r = Api(app).save_account("u9", "pw9", "校园网")
                assert r["ok"], r
                assert app._captcha_streak == 0 and app._auth_reject_streak == 0
                assert app._next_check <= time.time() + 2.0, app._next_check - time.time()
            finally:
                web_app_mod.check_and_recover = orig
            app.shutdown()
        print("[PASS] GUI 本地监控同样对验证码执行 30/60 分钟暂停；保存凭据后解除退避并提前重试")
    finally:
        shutil.rmtree(base, ignore_errors=True)


def test_gui_monitor_wake_clear_and_daemon_failover():
    base = Path(tempfile.mkdtemp(prefix="ysu_v125_loop_"))
    try:
        with _with_env(YSUNET_USER_DIR=str(base)):
            app = WebApp()
            app.service_sync_enabled = False
            app.store = storage.ConfigStore(base)
            app.cfg = app.store.load()
            app.cfg.update({"auto_reconnect_enabled": True, "auto_reconnect_interval": 5,
                            "drop_window_minutes": 0})
            state = {"daemon": True}
            app._daemon_active = lambda: state["daemon"]
            app._poll_status = lambda *a, **k: {"online": True}
            app._start_auto_check = lambda reason: True
            app._last_poll = time.time()
            app._next_check = 0.0
            app._wake.set()  # 模拟保存设置后遗留的唤醒事件
            t = threading.Thread(target=app._monitor_loop, daemon=True)
            t.start()
            try:
                deadline = time.time() + 2
                while time.time() < deadline and app._wake.is_set():
                    time.sleep(0.02)
                assert not app._wake.is_set(), "监控线程未清除唤醒事件，会持续忙等空转"
                assert app._next_check == 0.0, "守护运行时应由守护托管，GUI 不重复排期"
                # 守护停止：超过探测节流后 GUI 应自动排期接管
                state["daemon"] = False
                app._daemon_watch_at = time.time() - 31
                app._wake.set()
                deadline = time.time() + 3
                while time.time() < deadline and app._next_check <= 0:
                    time.sleep(0.02)
                assert app._next_check > time.time(), "守护停止后 GUI 未自动恢复定时监控"
            finally:
                app.shutdown()
                t.join(timeout=2)
        print("[PASS] 监控线程清除唤醒事件不再忙等；后台守护停止后 GUI 自动接管定时检测")
    finally:
        shutil.rmtree(base, ignore_errors=True)


if __name__ == "__main__":
    test_offline_backoff_wakes_before_fast_window()
    test_wifi_failure_exclusion_rotates_profiles()
    test_login_verify_error_not_false_failure()
    test_gui_captcha_backoff_and_credential_rearm()
    test_gui_monitor_wake_clear_and_daemon_failover()
    print("ALL V1.1.25 TESTS PASSED")
