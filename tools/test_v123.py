"""v1.2.0 补充修复回归：旧版账号读取回退、登录页自动带入已保存账号、空下拉菜单与隐藏区域、账户页加油包展示。"""
import os
import shutil
import sys
import tempfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import automation, storage  # noqa: E402
from app.web_app import Api, WebApp  # noqa: E402


class _Env:
    def __init__(self, **env):
        self.env = env
        self.old = {}

    def __enter__(self):
        for k, v in self.env.items():
            self.old[k] = os.environ.get(k)
            os.environ[k] = v
        return self

    def __exit__(self, *a):
        for k, v in self.old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def test_pick_account_fallback_when_custom_empty():
    cfg = {"username": "", "service": "校园网", "auto_reconnect_use_saved_account": False,
           "auto_reconnect_username": "", "auto_reconnect_service": "校园网"}
    creds = {"username": "", "password": "", "reconnect_password": "",
             "accounts": [{"username": "202500000010", "password": "OldPw!", "service": "校园网",
                           "updated_at": 100.0}]}
    # 旧版本遗留配置：指定自动重连账号被关闭且未填写，但账号库有可用凭据 → 仍需读出
    for reason in ("monitor", "startup"):
        assert automation.pick_account(cfg, creds, reason) == ("202500000010", "OldPw!", "校园网"), reason
    # 多个已保存账号时取最近更新的一项
    creds["accounts"].append({"username": "202500000011", "password": "NewPw!", "service": "中国联通",
                              "updated_at": 200.0})
    assert automation.pick_account(cfg, creds, "monitor") == ("202500000011", "NewPw!", "中国联通")
    # 指定账号模式且填写了指定密码：优先指定账号，不被已保存账号覆盖
    cfg_custom = dict(cfg, auto_reconnect_username="custom01", auto_reconnect_service="中国移动")
    creds_custom = dict(creds, reconnect_password="CustomPw!")
    assert automation.pick_account(cfg_custom, creds_custom, "monitor") == ("custom01", "CustomPw!", "中国移动")
    # 账号库为空且无任何凭据：保持无凭据
    empty_creds = {"username": "", "password": "", "reconnect_password": "", "accounts": []}
    assert automation.pick_account(cfg, empty_creds, "monitor") == ("", "", "校园网")
    print("[PASS] pick_account：指定账号为空/关闭时回退到已保存账号；显式指定凭据仍优先；无凭据保持空")


def test_resolved_account_and_service_sync_with_legacy_config():
    base = Path(tempfile.mkdtemp(prefix="ysu_v123_acct_"))
    env = _Env(YSUNET_USER_DIR=str(base / "user"), YSUNET_SERVICE_DIR=str(base / "svc"))
    try:
        with env:
            store = storage.ConfigStore()
            cfg = store.load()
            cfg.update({"username": "", "save_password": False, "auto_reconnect_use_saved_account": False,
                        "auto_reconnect_username": ""})
            assert store.save(cfg)
            assert store.upsert_account("202500000010", "LegacyPw!", "校园网")
            # 旧版本保存账号但未勾选“记住密码”的真实状态
            fresh = store.load()
            assert fresh.get("username") == "" and fresh.get("save_password") is False
            assert store.resolved_account(fresh, "monitor") == ("202500000010", "LegacyPw!", "校园网")
            # 镜像到守护服务目录也能取到凭据
            assert storage.sync_service_store(fresh, store)
            svc = storage.ConfigStore(storage.service_dir(), machine_credentials=True)
            assert svc.resolved_account(svc.load(), "monitor")[:2] == ("202500000010", "LegacyPw!")
        print("[PASS] resolved_account / 服务目录同步：旧配置未记住密码但账号库有凭据时可解析出账号密码")
    finally:
        shutil.rmtree(base, ignore_errors=True)


def test_login_uses_saved_account_password():
    base = Path(tempfile.mkdtemp(prefix="ysu_v123_login_"))
    env = _Env(YSUNET_USER_DIR=str(base / "user"), YSUNET_SERVICE_DIR=str(base / "svc"))
    captured = {}

    class FakeClient:
        def __init__(self, *a, **k):
            pass

        def login(self, username, password, service, captcha=None):
            captured.update({"username": username, "password": password, "service": service})
            return {"success": True}

    try:
        with env:
            app = WebApp()
            app.service_sync_enabled = False
            try:
                api = Api(app)
                acc = api.save_account("202500000010", "SavedPw!", "校园网")
                assert acc["ok"] is True, acc
                boot = api.bootstrap()
                assert boot["config"]["username"] == "" and boot["config"]["save_password"] is False, boot["config"]
                assert any(a["username"] == "202500000010" and a["has_password"] for a in boot["saved_accounts"])
                with mock.patch("app.web_app.RuijieClient", FakeClient), \
                     mock.patch.object(app, "_poll_status", return_value={}):
                    res = api.login("202500000010", "", "校园网", False, False)
                assert res["ok"] is True, res
                assert captured == {"username": "202500000010", "password": "SavedPw!", "service": "校园网"}, captured
                assert app.store.get_account_password("202500000010") == "SavedPw!"
            finally:
                app.shutdown()
        print("[PASS] 登录接口：未勾选记住密码、登录框密码留空时，仍读取已保存账号的密码完成登录")
    finally:
        shutil.rmtree(base, ignore_errors=True)


def test_frontend_fixes_static():
    html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
    js = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
    css = (ROOT / "web" / "styles.css").read_text(encoding="utf-8")
    # 1) 通用 hidden 规则存在，没有保存账号时整块区域隐藏（修复“空下拉细条”）
    assert ".hidden { display: none !important; }" in css
    assert 'class="field hidden" id="savedAccountsField"' in html
    # 2) 下拉展开前必须存在选项，渲染时无账号清空菜单
    assert "if (show && !wrap.querySelector('.select-option')) return;" in js
    assert "savedAccountsSig = '';" in js and "menu.innerHTML = '';" in js
    # 3) 登录页自动带入最近保存的账号，并勾选记住密码
    assert "fallbackSaved = (S.savedAccounts || []).find((a) => a && a.username)" in js
    assert "$('savePwd').checked = !!(c.save_password || (fallbackSaved && fallbackSaved.has_password));" in js
    assert "if (!S.manualLogin && document.activeElement !== $('loginUser') && !$('loginUser').value) $('loginUser').value = loginUser;" in js
    # 手动输入 / 新账号：清空学号与密码并把焦点移到学号框，避免被匹配回原账号导致“没反应”
    assert "S.manualLogin = true;" in js and "$('loginUser').value = '';" in js
    # 4) 账户页展示门户 accountInfo（含“套餐&余额 / 加油包 / 剩余流量”）
    assert "data.accountInfo" in js and "套餐与用量" in js and "加油包" not in js.split("const skip")[0]
    print("[PASS] 前端修复：hidden 生效、空菜单不展开、登录页预填已保存账号、账户页展示套餐与用量（含加油包）")


if __name__ == "__main__":
    test_pick_account_fallback_when_custom_empty()
    test_resolved_account_and_service_sync_with_legacy_config()
    test_login_uses_saved_account_password()
    test_frontend_fixes_static()
    print("ALL V1.2.0 ACCOUNT FIX TESTS PASSED")
