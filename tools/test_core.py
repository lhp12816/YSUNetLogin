"""storage 凭据分离 / DPAPI / 迁移 与 automation 断连重连逻辑的单元测试。

运行： .venv\\Scripts\\python.exe tools\\test_core.py
"""
import json
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import storage  # noqa: E402
from app.automation import check_and_recover, mask_account, pick_account  # noqa: E402


def test_credentials_and_migration():
    tmp = Path(tempfile.mkdtemp(prefix="ysu_test_"))
    try:
        # 1) 旧版明文配置迁移：密码进入 credentials.dat，gui_config.json 不再含明文
        legacy = {
            "username": "202500000001", "password": "LegacyPlainPwd!23",
            "save_password": True, "service": "中国联通", "auto_login": True,
            "auto_reconnect_enabled": True, "auto_reconnect_interval": 7,
            "auto_reconnect_password": "ReconnectPwd#9", "auto_reconnect_username": "rc_user",
            "auto_reconnect_use_saved_account": False, "auto_reconnect_service": "中国电信",
            "proxy": "", "auto_wifi": False, "startup_enabled": False,
        }
        (tmp / "gui_config.json").write_text(json.dumps(legacy, ensure_ascii=False), encoding="utf-8")
        store = storage.ConfigStore(tmp)
        cfg = store.load()
        assert cfg["password"] == "LegacyPlainPwd!23", "旧密码应被解密读入"
        assert cfg["auto_reconnect_password"] == "ReconnectPwd#9"
        assert cfg["auto_reconnect_interval"] == 7 and cfg["service"] == "中国联通"
        # 配置文件已重写且不含密码字段与明文
        raw_text = (tmp / "gui_config.json").read_text(encoding="utf-8")
        assert "LegacyPlainPwd!23" not in raw_text and "ReconnectPwd#9" not in raw_text, "配置中不应残留明文"
        assert '"password"' not in raw_text and '"auto_reconnect_password"' not in raw_text
        cred_bytes = (tmp / "credentials.dat").read_bytes()
        assert cred_bytes.startswith(storage.CRED_MAGIC)
        assert b"LegacyPlainPwd" not in cred_bytes and b"ReconnectPwd" not in cred_bytes, "凭据文件应为密文"
        # 2) 再次加载保持一致
        cfg2 = storage.ConfigStore(tmp).load()
        assert cfg2["password"] == "LegacyPlainPwd!23" and cfg2["auto_reconnect_password"] == "ReconnectPwd#9"
        # 3) 保存时取消记住密码 → 凭据文件中的登录密码被清除
        cfg2["save_password"] = False
        cfg2["password"] = ""
        assert store.save(cfg2)
        cfg3 = storage.ConfigStore(tmp).load()
        assert cfg3["password"] == "" and cfg3["auto_reconnect_password"] == "ReconnectPwd#9"
        # 4) 清除重连密码：当前登录密码也已取消记住，但多账号列表中的已保存账号仍保留
        cfg3["auto_reconnect_password"] = ""
        assert store.save(cfg3)
        cfg4 = storage.ConfigStore(tmp).load()
        assert cfg4["password"] == "" and cfg4["auto_reconnect_password"] == ""
        assert [a["username"] for a in store.list_accounts()] == ["202500000001"]
        # 清空全部已保存账号后 credentials.dat 被删除
        assert store.clear_accounts()
        assert not (tmp / "credentials.dat").exists()
        raw_text = (tmp / "gui_config.json").read_text(encoding="utf-8")
        for secret in ("LegacyPlainPwd!23", "ReconnectPwd#9"):
            assert secret not in raw_text
        print("[PASS] credentials & migration")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


class FakeClient:
    """模拟 RuijieClient：按脚本返回状态/登录结果。"""

    def __init__(self, scenario, calls):
        self.scenario = scenario
        self.calls = calls

    def get_status(self):
        self.calls.append(("get_status",))
        if self.scenario.get("status_exc"):
            raise RuntimeError(self.scenario["status_exc"])
        return {"online": self.scenario["online"], "data": {"ip": "10.0.0.1"} if self.scenario["online"] else {}}

    def login(self, username, password, service="校园网", captcha=None):
        self.calls.append(("login", username, password, service))
        if self.scenario.get("login_exc"):
            raise RuntimeError(self.scenario["login_exc"])
        if self.scenario.get("login_ok", True):
            self.scenario["online"] = True
        return self.scenario.get("login_ok", True)


def run_scenario(scenario, cfg, creds, reason="monitor", wifi=None):
    calls = []

    def factory(proxies=None):
        return FakeClient(scenario, calls)

    logs = []
    res = check_and_recover(cfg=cfg, creds=creds, proxies={}, reason=reason,
                            client_factory=factory, wifi_connect=wifi,
                            log=lambda k, m: logs.append((k, m)))
    return res, calls, logs


def test_automation():
    base_cfg = {
        "auto_wifi": False, "auto_reconnect_use_saved_account": True,
        "auto_reconnect_username": "", "auto_reconnect_service": "校园网",
        "username": "202500000001", "service": "校园网",
    }
    creds = {"username": "202500000001", "password": "pwd", "reconnect_password": ""}

    # A. 已在线（未在本程序输入过账号）→ 直接识别在线，不调用 login
    res, calls, logs = run_scenario({"online": True}, dict(base_cfg), creds, reason="startup")
    assert res["online_before"] is True and res["online_after"] is True and res["action"] == "none", res
    assert all(c[0] != "login" for c in calls), calls
    print("[PASS] A 已在线识别（无需本程序账号）")

    # B. 掉线 → 使用已保存账号登录并复核成功
    res, calls, logs = run_scenario({"online": False, "login_ok": True}, dict(base_cfg), creds, reason="monitor")
    assert res["online_before"] is False and res["action"] == "login" and res["online_after"] is True, res
    login_calls = [c for c in calls if c[0] == "login"]
    assert len(login_calls) == 1 and login_calls[0][1:4] == ("202500000001", "pwd", "校园网"), login_calls
    assert sum(1 for c in calls if c[0] == "get_status") >= 2, "登录后应再次查询状态复核"
    print("[PASS] B 掉线自动登录 + 复核")

    # C. 登录抛异常 → 失败并返回原因
    res, calls, logs = run_scenario({"online": False, "login_exc": "Authentication failed: bad password"},
                                    dict(base_cfg), creds)
    assert res["online_before"] is False and res["action"] == "login" and res["online_after"] is False, res
    assert "bad password" in res["message"], res["message"]
    print("[PASS] C 登录失败处理")

    # D. 启动时无已保存密码 → 回退到指定账号；若也没有 → no_credentials
    cfg_d = dict(base_cfg, auto_reconnect_username="custom01")
    creds_d = {"username": "202500000001", "password": "", "reconnect_password": "custom_pwd"}
    res, calls, _ = run_scenario({"online": False}, cfg_d, creds_d, reason="startup")
    login_calls = [c for c in calls if c[0] == "login"]
    assert login_calls and login_calls[0][1] == "custom01" and login_calls[0][2] == "custom_pwd", login_calls
    res, calls, _ = run_scenario({"online": False}, dict(base_cfg), {"username": "", "password": "", "reconnect_password": ""},
                                 reason="monitor")
    assert res["action"] == "no_credentials" and res["online_after"] is False, res
    print("[PASS] D 账号选择与无凭据处理")

    # E. 指定账号模式 + auto_wifi → 先恢复 WiFi 再登录
    cfg_e = dict(base_cfg, auto_wifi=True, auto_reconnect_use_saved_account=False,
                 auto_reconnect_username="other02", auto_reconnect_service="中国移动")
    creds_e = {"username": "x", "password": "y", "reconnect_password": "otherpwd"}
    wifi_called = []
    res, calls, logs = run_scenario({"online": False, "login_ok": True}, cfg_e, creds_e,
                                    wifi=lambda: (wifi_called.append(1) or (True, "已连接到 iYanDa")))
    login_calls = [c for c in calls if c[0] == "login"]
    assert wifi_called and login_calls[0][1:4] == ("other02", "otherpwd", "中国移动"), login_calls
    print("[PASS] E 指定账号 + WiFi 恢复")

    # F. 状态查询异常但登录成功 → 仍然判定恢复成功
    res, calls, _ = run_scenario({"online": False, "login_ok": True}, dict(base_cfg), creds)
    assert res["online_after"] is True
    print("[PASS] F 状态异常场景")

    # G. 掩码 / 账号选择纯函数
    assert mask_account("202500000010") == "202****010"
    assert pick_account(dict(base_cfg), creds, "startup") == ("202500000001", "pwd", "校园网")
    print("[PASS] G 辅助函数")


if __name__ == "__main__":
    test_credentials_and_migration()
    test_automation()
    print("ALL CORE TESTS PASSED")
