"""v1.1.3 回归测试：掉线时间点高频检测、多账号保存与切换、最小化到托盘。"""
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

from app import daemon, schedule, storage, tray  # noqa: E402
from app import web_app as web_app_mod  # noqa: E402
from app.web_app import Api, WebApp  # noqa: E402


def _ts(h, m, s=0):
    return datetime(2026, 1, 1, h, m, s).timestamp()


def test_schedule_points_and_windows():
    assert schedule.parse_time_points("8:00 05:00, 25:00 23:59：00 bad 23:59") == ["05:00", "08:00", "23:59"]
    assert schedule.points_text(schedule.DEFAULT_DROP_POINTS) == "00:00, 05:00, 08:00, 11:50, 14:00, 17:30, 18:30, 23:59"
    cfg = {"drop_points": "00:00, 05:00, 08:00, 11:50, 14:00, 17:30, 18:30, 23:59",
           "drop_window_minutes": 10, "drop_fast_seconds": 15}

    in_win, until_end, next_start = schedule.window_state(cfg, _ts(7, 55))
    assert in_win is True and 899 <= until_end <= 901 and next_start == 0.0, (in_win, until_end, next_start)
    # 08:00 点窗口 07:50–08:10；08:11 已离开，下一个窗口 11:40 开始
    in_win, until_end, next_start = schedule.window_state(cfg, _ts(8, 11))
    assert in_win is False and until_end == 0.0 and 12539 <= next_start <= 12541, (in_win, until_end, next_start)
    # 跨午夜：23:55 与 00:05 都处于 23:59 / 00:00 点的窗口内
    assert schedule.window_state(cfg, _ts(23, 55))[0] is True
    assert schedule.window_state(cfg, _ts(0, 5))[0] is True
    assert schedule.window_state(cfg, _ts(0, 11))[0] is False
    # 窗口为 0 或时间点为空 → 关闭高频检测
    assert schedule.window_state({**cfg, "drop_window_minutes": 0}, _ts(8, 0))[0] is False
    assert schedule.window_state({**cfg, "drop_points": ""}, _ts(8, 0))[0] is False
    # next_delay：窗口内取 min(常规, 高频)；窗口外提前在窗口开始前唤醒
    assert schedule.next_delay(cfg, 300, _ts(8, 0)) == (15.0, True)
    delay, fast = schedule.next_delay(cfg, 20000, _ts(8, 11))
    assert fast is False and 12539 <= delay <= 12541, (delay, fast)
    assert schedule.next_delay(cfg, 60, _ts(8, 11)) == (60.0, False)
    print("[PASS] 掉线时间点解析、±窗口（含跨午夜）、窗口内高频与窗口前提前唤醒")


def test_daemon_compute_delay():
    cfg = {"drop_points": "00:00, 05:00, 08:00, 11:50, 14:00, 17:30, 18:30, 23:59",
           "drop_window_minutes": 10, "drop_fast_seconds": 15, "daemon_probe_interval": 60}
    # 在线：常规 60s；08:00 窗口内 15s 且标记高频；07:49 距 07:50 窗口开始 60s，仍 60s；07:49:30 提前 30s 唤醒
    assert daemon.compute_delay(cfg, True, 0, False, 0, _ts(12, 0)) == (60.0, False)
    assert daemon.compute_delay(cfg, True, 0, False, 0, _ts(8, 0)) == (15.0, True)
    assert daemon.compute_delay(cfg, True, 0, False, 0, _ts(7, 49)) == (60.0, False)
    assert daemon.compute_delay(cfg, True, 0, False, 0, _ts(7, 49, 30)) == (30.0, False)
    # 离线：常规退避 5 → 30 → 120 → 600；窗口内退避上限压到高频间隔 15s
    assert daemon.compute_delay(cfg, False, 1, False, 0, _ts(12, 0))[0] == 5.0
    assert daemon.compute_delay(cfg, False, 4, False, 0, _ts(12, 0))[0] in range(540, 661)
    assert daemon.compute_delay(cfg, False, 4, False, 0, _ts(8, 0)) == (15.0, True)
    # 验证码优先级最高：30 分钟 / 连续 3 次 60 分钟暂停，不受高频窗口影响
    assert daemon.compute_delay(cfg, False, 1, True, 1, _ts(8, 0)) == (1800.0, False)
    assert daemon.compute_delay(cfg, False, 1, True, 3, _ts(8, 0)) == (3600.0, False)
    print("[PASS] 守护调度：在线/离线在高频窗口内切换高频，验证码暂停优先级正确")


def test_multi_account_store():
    tmp = Path(tempfile.mkdtemp(prefix="ysu_v113_store_"))
    try:
        store = storage.ConfigStore(tmp)
        cfg = store.load()
        cfg.update({"username": "111111", "password": "p1", "save_password": True, "service": "校园网"})
        assert store.save(cfg)
        # 旧版单一保存自动迁移到多账号列表（ConfigStore.load 时触发）
        store.load()
        accs = store.list_accounts()
        assert any(a["username"] == "111111" and a["has_password"] for a in accs), accs
        raw = (tmp / "gui_config.json").read_text(encoding="utf-8")
        assert "p1" not in raw and "p2" not in raw, "gui_config.json 不得包含明文密码"
        # 多账号：不同运营商、更新、去重、删除
        assert store.upsert_account("222222", "p2", "中国联通")
        assert store.upsert_account("333333", "p3", "中国移动")
        assert store.upsert_account("222222", "p2-new", "中国电信")
        accs = {a["username"]: a for a in store.list_accounts()}
        assert set(accs) == {"111111", "222222", "333333"}, accs
        assert accs["222222"]["service"] == "中国电信" and store.get_account_password("222222") == "p2-new"
        assert store.delete_account("333333") and not store.get_account("333333")
        # 普通配置保存不会丢失已保存账号
        c2 = store.load(); c2["appearance"] = "light"; c2["save_password"] = False; c2["password"] = ""
        assert store.save(c2)
        assert set(a["username"] for a in store.list_accounts()) == {"111111", "222222"}
        assert store.clear_accounts()
        assert store.list_accounts() == []
        print("[PASS] 多账号凭据：DPAPI 加密保存、旧单一账号迁移、增改删不丢账号、配置文件不含明文")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_api_accounts_and_schedule_and_tray():
    base = Path(tempfile.mkdtemp(prefix="ysu_v113_api_"))
    calls = []

    class FakeClient:
        def __init__(self, proxies=None, timeout=None):
            pass

        def login(self, username, password, service, captcha=None):
            calls.append(("login", username, password, service))
            return {"success": True}

        def get_status(self):
            return {"online": True, "data": {"ip": "10.0.0.9"}}

    orig_user_dir = os.environ.get("YSUNET_USER_DIR")
    os.environ["YSUNET_USER_DIR"] = str(base / "user")
    try:
        app = WebApp()
        app.service_sync_enabled = False
        app.store = storage.ConfigStore(base / "user")
        app.cfg = app.store.load()
        app._daemon_active = lambda: False
        api = Api(app)
        boot = api.bootstrap()
        assert boot["version"] == "1.2.0" and "saved_accounts" in boot

        with mock.patch.object(web_app_mod, "RuijieClient", FakeClient):
            # 1) 新账号登录 + 记住密码 → 自动保存到多账号列表
            r = api.login("23330001", "pw-a", "校园网", True, False)
            assert r["ok"] and [a["username"] for a in r["saved_accounts"]] == ["23330001"], r
            # 2) 第二个账号（不同运营商）
            r = api.login("23330002", "pw-b", "中国电信", True, False)
            assert r["ok"] and {a["username"] for a in r["saved_accounts"]} == {"23330001", "23330002"}
            # 3) 切换到已保存账号：不输入密码，后端从加密账号列表回退读取密码
            calls.clear()
            r = api.login("23330001", "", "校园网", False, False)
            assert r["ok"] and calls[0] == ("login", "23330001", "pw-a", "校园网"), (r, calls)
            assert len(api.list_saved_accounts()["accounts"]) == 2
            # 4) 删除一个保存账号
            d = api.delete_saved_account("23330002")
            assert d["ok"] and [a["username"] for a in d["accounts"]] == ["23330001"], d
            # 5) 清除全部保存
            c = api.clear_saved()
            assert c["ok"] and c["accounts"] == [] and api.list_saved_accounts()["accounts"] == []

        # 6) 掉线时间点高频配置：保存、规范化、监控负载字段
        r = api.save_reconnect({"enabled": True, "interval": 5, "use_saved": True, "username": "",
                                "service": "校园网", "drop_points": "8:00, 23:59 04:55 bad",
                                "drop_window_minutes": 99, "drop_fast_seconds": 1})
        assert r["ok"] and r["config"]["drop_points"] == "04:55, 08:00, 23:59", r["config"]
        assert r["config"]["drop_window_minutes"] == 99 and r["config"]["drop_fast_seconds"] == 5
        m = r["monitor"]
        for key in ("drop_points", "drop_window_minutes", "drop_fast_seconds", "in_fast_window"):
            assert key in m, key
        assert m["next_check_at"] > time.time()
        r2 = api.save_reconnect({"enabled": True, "interval": 5, "use_saved": True, "username": "",
                                 "service": "校园网", "drop_points": "", "drop_window_minutes": 200,
                                 "drop_fast_seconds": 999})
        assert r2["config"]["drop_points"] == "" and r2["config"]["drop_window_minutes"] == 120
        assert r2["config"]["drop_fast_seconds"] == 300

        # 7) 最小化到托盘开关：真实创建 / 停止 native 托盘图标并持久化
        r = api.set_minimize_to_tray(True)
        assert r["ok"] and r["enabled"] and app._tray is not None and app._tray.hwnd, r
        assert json_cfg(base / "user")["minimize_to_tray"] is True
        r = api.set_minimize_to_tray(False)
        assert r["ok"] and not r["enabled"] and app._tray is None
        assert json_cfg(base / "user")["minimize_to_tray"] is False
        app.shutdown()
        print("[PASS] Api：多账号登录/回退密码/删除/清空、掉线高频配置保存与监控负载、托盘开关真实启停")
    finally:
        if orig_user_dir is None:
            os.environ.pop("YSUNET_USER_DIR", None)
        else:
            os.environ["YSUNET_USER_DIR"] = orig_user_dir
        shutil.rmtree(base, ignore_errors=True)


def json_cfg(user_dir: Path) -> dict:
    import json
    return json.loads((Path(user_dir) / "gui_config.json").read_text(encoding="utf-8"))


def test_tray_module():
    import ctypes
    from ctypes import wintypes
    u = ctypes.WinDLL("user32", use_last_error=True)
    u.PostMessageW.argtypes = [ctypes.c_void_p, wintypes.UINT, ctypes.c_size_t, ctypes.c_ssize_t]
    events = []
    t = tray.TrayIcon(icon_path=str(ROOT / "assets" / "icon.ico"), tooltip="测试",
                      on_show=lambda: events.append("show"), on_check=lambda: events.append("check"),
                      on_quit=lambda: events.append("quit"))
    assert t.start() and t.hwnd, t.error
    t.set_tooltip("YSUNetLogin · 已连接 · 左键显示主界面 / 右键菜单")
    t.notify("YSUNetLogin", "已隐藏到系统托盘")
    # 左键单击托盘图标（Shell_NotifyIcon 回调消息 WM_LBUTTONUP）→ 触发显示
    u.PostMessageW(t.hwnd, tray.WM_TRAY_CALLBACK, tray.TRAY_UID, tray.WM_LBUTTONUP)
    time.sleep(0.35)
    assert events == ["show"], events
    t.post_command(tray.CMD_CHECK)
    deadline = time.time() + 2
    while time.time() < deadline and len(events) < 2:
        time.sleep(0.05)
    assert events == ["show", "check"], events
    t.post_command(tray.CMD_QUIT)
    deadline = time.time() + 2
    while time.time() < deadline and "quit" not in events:
        time.sleep(0.05)
    assert "quit" in events
    t.stop()
    assert not t.hwnd
    print("[PASS] 原生托盘模块：图标注册、提示与通知、左键单击恢复/检测/退出命令回调、正常销毁")


if __name__ == "__main__":
    test_schedule_points_and_windows()
    test_daemon_compute_delay()
    test_multi_account_store()
    test_api_accounts_and_schedule_and_tray()
    test_tray_module()
    print("ALL V1.1.3 TESTS PASSED")
