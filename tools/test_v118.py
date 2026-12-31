"""v1.1.8 回归测试：托盘右键菜单显示校园网账号剩余流量（仅校园网显示）、解析与定时刷新。"""
import shutil
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import tray  # noqa: E402
from app import web_app as web_app_mod  # noqa: E402
from app.web_app import WebApp  # noqa: E402


def test_parse_traffic():
    sample = {
        "name": "王小明",
        "accountInfo": [
            {"title": "套餐&余额", "content": "0加油包"},
            {"title": "剩余流量", "content": "7.1GB"},
            {"title": "在线设备", "content": "3台"},
        ],
    }
    assert WebApp._parse_traffic(sample) == "7.1GB"
    assert WebApp._parse_traffic({"remainingTraffic": "1.2GB"}) == "1.2GB"
    assert WebApp._parse_traffic({"accountInfo": [{"title": "套餐&余额", "content": "0加油包"}]}) == ""
    assert WebApp._parse_traffic({"accountInfo": "bad"}) == ""
    assert WebApp._parse_traffic({}) == ""
    assert WebApp._parse_traffic(None) == ""
    assert len(WebApp._parse_traffic({"accountInfo": [{"title": "剩余流量", "content": "x" * 100}]})) == 40
    print("[PASS] 剩余流量解析：读取 accountInfo「剩余流量」条目，字段缺失/异常安全返回空串")


def test_tray_menu_shows_traffic_only_campus():
    base = Path(tempfile.mkdtemp(prefix="ysu_v118_tray_"))
    import os
    old = os.environ.get("YSUNET_USER_DIR")
    os.environ["YSUNET_USER_DIR"] = str(base)
    app = WebApp()
    app.service_sync_enabled = False
    try:
        # 校园网在线：三行抬头（账号/姓名、运营商、剩余流量），右键菜单包含三行信息
        app.online = True
        app.status_data = {"username": "202500000126", "service_name": "校园网"}
        app.cfg.update({"username": "202500000126", "service": "校园网"})
        app.account_names["202500000126"] = "王小明"
        app.account_traffic["202500000126"] = "7.1GB"
        tip, lines = app._tray_info()
        assert lines == ["已连接：王小明（202500000126）", "运营商：校园网", "剩余流量：7.1GB"], lines
        assert "剩余流量 7.1GB" in tip, tip

        t = tray.TrayIcon(icon_path=str(ROOT / "assets" / "icon.ico"))
        t.set_menu_header(lines)
        labels = t.menu_labels()
        assert labels[:4] == [(lines[0], 0), (lines[1], 0), (lines[2], 0), ("", -1)], labels
        assert ("显示主界面", tray.CMD_SHOW) in labels and ("立即检测并重连", tray.CMD_CHECK) in labels
        assert ("退出 YSUNetLogin", tray.CMD_QUIT) in labels
        # 顶部最多保留 3 行
        t.set_menu_header(lines + ["第四行不应出现"])
        assert len(t._header) == 3

        # 非校园网运营商：即使缓存里有流量也不显示
        app.status_data = {"username": "202500000126", "service_name": "中国联通"}
        app.cfg["service"] = "中国联通"
        tip2, lines2 = app._tray_info()
        assert lines2 == ["已连接：王小明（202500000126）", "运营商：中国联通"], lines2
        assert "剩余流量" not in tip2, tip2

        # 未登录但所选为校园网：显示上次缓存的剩余流量
        app.online = False
        app.status_data = {}
        app.cfg.update({"username": "23330001", "service": "校园网"})
        app.account_names["23330001"] = "张三"
        app.account_traffic["23330001"] = "3.5GB"
        _, lines3 = app._tray_info()
        assert lines3 == ["未登录：张三（23330001）", "运营商：校园网", "剩余流量：3.5GB"], lines3

        # 未登录且非校园网：不显示流量
        app.cfg["service"] = "中国电信"
        app.account_traffic["23330001"] = "3.5GB"
        _, lines4 = app._tray_info()
        assert lines4 == ["未登录：张三（23330001）", "运营商：中国电信"], lines4
        print("[PASS] 托盘右键菜单：校园网账号显示第三行「剩余流量：x」，非校园网运营商不显示；最多 3 行抬头")
    finally:
        app.shutdown()
        if old is None:
            os.environ.pop("YSUNET_USER_DIR", None)
        else:
            os.environ["YSUNET_USER_DIR"] = old
        shutil.rmtree(base, ignore_errors=True)


def test_fetch_account_info_and_refresh():
    base = Path(tempfile.mkdtemp(prefix="ysu_v118_fetch_"))
    import os
    old = os.environ.get("YSUNET_USER_DIR")
    os.environ["YSUNET_USER_DIR"] = str(base)
    app = WebApp()
    app.service_sync_enabled = False
    calls = {"info": 0, "status": 0}

    class FakeClient:
        def __init__(self, proxies=None):
            self.proxies = proxies

        def get_status(self):
            calls["status"] += 1
            return {"online": True, "data": {"username": "u1", "service_name": "校园网"}}

        def get_account_info(self):
            calls["info"] += 1
            traffic = "7.1GB" if calls["info"] == 1 else "6.8GB"
            return {"name": "王小明", "accountInfo": [{"title": "剩余流量", "content": traffic}]}

    orig = web_app_mod.RuijieClient
    web_app_mod.RuijieClient = FakeClient
    try:
        app.cfg["service"] = "校园网"
        # _poll_status 在线时会自动触发后台补查姓名与流量
        app._poll_status()
        deadline = time.time() + 3
        while time.time() < deadline and not (app.account_names.get("u1") and app.account_traffic.get("u1")):
            time.sleep(0.03)
        assert app.account_names.get("u1") == "王小明" and app.account_traffic.get("u1") == "7.1GB", (
            app.account_names, app.account_traffic)
        assert calls["info"] == 1, calls
        tip, lines = app._tray_info()
        assert lines[-1] == "剩余流量：7.1GB" and "剩余流量 7.1GB" in tip, (lines, tip)

        # 5 分钟内再次轮询不重复请求账户信息
        app._maybe_fetch_account_name("u1")
        time.sleep(0.15)
        assert calls["info"] == 1, calls

        # 超过刷新间隔后自动更新流量
        app._account_info_at["u1"] = time.time() - (web_app_mod.TRAFFIC_REFRESH_SECONDS + 5)
        app._maybe_fetch_account_name("u1")
        deadline = time.time() + 3
        while time.time() < deadline and app.account_traffic.get("u1") != "6.8GB":
            time.sleep(0.03)
        assert app.account_traffic.get("u1") == "6.8GB" and calls["info"] == 2, (app.account_traffic, calls)
        assert app._tray_info()[1][-1] == "剩余流量：6.8GB"

        # 非校园网：姓名已缓存且流量过期也不请求账户信息
        app.online = True
        app.status_data = {"username": "u2", "service_name": "中国联通"}
        app.account_names["u2"] = "张三"
        app.account_traffic["u2"] = "9GB"
        app._account_info_at["u2"] = time.time() - (web_app_mod.TRAFFIC_REFRESH_SECONDS + 5)
        app._maybe_fetch_account_name("u2")
        time.sleep(0.15)
        assert calls["info"] == 2, calls
        assert app._tray_info()[1] == ["已连接：张三（u2）", "运营商：中国联通"]

        # 非校园网但姓名尚未缓存：只补查姓名，不显示流量
        app.status_data = {"username": "u3", "service_name": "中国电信"}
        app._maybe_fetch_account_name("u3")
        deadline = time.time() + 3
        while time.time() < deadline and not app.account_names.get("u3"):
            time.sleep(0.03)
        assert app.account_names.get("u3") == "王小明" and calls["info"] == 3, (app.account_names, calls)
        assert app._tray_info()[1] == ["已连接：王小明（u3）", "运营商：中国电信"]
        print("[PASS] 账户信息补查：在线校园网自动获取姓名与剩余流量，5 分钟内不重复请求，过期自动刷新；非校园网不查/不显示流量")
    finally:
        web_app_mod.RuijieClient = orig
        app.shutdown()
        if old is None:
            os.environ.pop("YSUNET_USER_DIR", None)
        else:
            os.environ["YSUNET_USER_DIR"] = old
        shutil.rmtree(base, ignore_errors=True)


if __name__ == "__main__":
    test_parse_traffic()
    test_tray_menu_shows_traffic_only_campus()
    test_fetch_account_info_and_refresh()
    print("ALL V1.1.8 TESTS PASSED")
