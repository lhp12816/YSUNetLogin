"""v1.1.4 回归测试：托盘右键显示账号（姓名）与运营商；添加账号可不联网保存。"""
import os
import shutil
import sys
import tempfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import storage, tray  # noqa: E402
from app import web_app as web_app_mod  # noqa: E402
from app.web_app import Api, WebApp  # noqa: E402


class FailingClient:
    def __init__(self, proxies=None, **kwargs):
        pass

    def login(self, *args, **kwargs):
        raise RuntimeError("portal access failed")


def test_save_account_offline():
    base = Path(tempfile.mkdtemp(prefix="ysu_v114_"))
    orig_user_dir = os.environ.get("YSUNET_USER_DIR")
    os.environ["YSUNET_USER_DIR"] = str(base / "user")
    try:
        app = WebApp()
        app.service_sync_enabled = False
        app.store = storage.ConfigStore(base / "user")
        app.cfg = app.store.load()
        app._daemon_active = lambda: False
        api = Api(app)

        # 1) 纯离线保存：不调用 RuijieClient / 任何网络接口
        with mock.patch.object(web_app_mod, "RuijieClient", side_effect=AssertionError("不应联网")):
            r = api.save_account("202500000126", "pw-new", "中国电信")
            assert r["ok"] and [a["username"] for a in r["accounts"]] == ["202500000126"], r
            assert r["accounts"][0]["service"] == "中国电信" and r["accounts"][0]["has_password"]
            # 新增缺密码拒绝；已有账号留空密码保留原密码
            assert not api.save_account("99999999", "", "校园网")["ok"]
            assert api.save_account("202500000126", "", "中国移动")["ok"]
        assert app.store.get_account_password("202500000126") == "pw-new"
        assert app.store.get_account("202500000126")["service"] == "中国移动"
        raw = (base / "user" / "credentials.dat").read_bytes()
        assert b"pw-new" not in raw and b"202500000126" not in raw, "凭据文件必须为 DPAPI 密文"

        # 2) 保存的是当前活动账号且开启记住密码 → 同步更新配置中的密码/运营商
        app.cfg.update({"username": "202500000126", "service": "中国移动", "save_password": True,
                        "password": "pw-new"})
        assert app._save_cfg()
        cfg_text = (base / "user" / "gui_config.json").read_text(encoding="utf-8")
        assert "pw-new" not in cfg_text and '"password"' not in cfg_text
        assert api.save_account("202500000126", "pw-2", "校园网")["ok"]
        assert app.cfg["password"] == "pw-2" and app.cfg["service"] == "校园网"
        reloaded = app.store.load()
        assert reloaded["password"] == "pw-2" and reloaded["service"] == "校园网"
        assert app.store.get_account_password("202500000126") == "pw-2"

        # 3) 勾选记住密码直接登录：即使网络不可用未登录成功，账号也已保存
        with mock.patch.object(web_app_mod, "RuijieClient", FailingClient):
            r = api.login("23330009", "pw-offline", "校园网", True, False)
        assert not r["ok"] and any(a["username"] == "23330009" for a in r["saved_accounts"]), r
        assert app.store.get_account_password("23330009") == "pw-offline"
        app.shutdown()
        print("[PASS] 添加账号无需连接：本地 DPAPI 保存/更新/保留密码，记住密码登录失败也保留账号")
    finally:
        if orig_user_dir is None:
            os.environ.pop("YSUNET_USER_DIR", None)
        else:
            os.environ["YSUNET_USER_DIR"] = orig_user_dir
        shutil.rmtree(base, ignore_errors=True)


def test_tray_menu_header():
    app = WebApp()
    app.service_sync_enabled = False
    try:
        app.online = True
        app.status_data = {"username": "202500000126", "service_name": "校园网"}
        app.cfg.update({"username": "202500000126", "service": "校园网"})
        tip, lines = app._tray_info()
        assert lines == ["已连接：202500000126", "运营商：校园网"], lines
        assert "202500000126" in tip and "校园网" in tip
        app.account_names["202500000126"] = "王小明"
        tip, lines = app._tray_info()
        assert lines == ["已连接：王小明（202500000126）", "运营商：校园网"], lines
        assert "王小明" in tip
        # 未登录：显示上次账号与所选运营商
        app.online = False
        app.status_data = {}
        app.cfg.update({"username": "23330001", "service": "中国联通"})
        app.account_names["23330001"] = "张三"
        _, lines = app._tray_info()
        assert lines == ["未登录：张三（23330001）", "运营商：中国联通"], lines

        t = tray.TrayIcon(icon_path=str(ROOT / "assets" / "icon.ico"))
        t.set_menu_header(lines)
        labels = t.menu_labels()
        assert labels[:3] == [(lines[0], 0), (lines[1], 0), ("", -1)], labels
        assert ("显示主界面", tray.CMD_SHOW) in labels and ("立即检测并重连", tray.CMD_CHECK) in labels
        assert ("退出 YSUNetLogin", tray.CMD_QUIT) in labels
        print("[PASS] 托盘信息：右键菜单顶部显示连接账号（姓名）与运营商，命令项完整")
    finally:
        app.shutdown()


if __name__ == "__main__":
    test_save_account_offline()
    test_tray_menu_header()
    print("ALL V1.1.4 TESTS PASSED")
