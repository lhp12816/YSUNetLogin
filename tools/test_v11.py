"""v1.1 新增能力测试：SSID 无关 WiFi、守护 API、其他设备下线安全校验、三态探针逻辑。"""
import json
import shutil
import sys
import tempfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import network, storage  # noqa: E402
from app.web_app import Api, WebApp  # noqa: E402
from vendor.ysu_net_login.ruijie_client import RuijieClient  # noqa: E402


def test_wifi_target_selection():
    profiles = ["BackupWiFi", "CampusWiFi", "iYanDa"]
    assert storage.choose_wifi_target("CampusWiFi", profiles, "BackupWiFi") == "CampusWiFi"
    assert storage.choose_wifi_target("", profiles, "CampusWiFi") == "CampusWiFi"  # 当前已连接优先，不强制 iYanDa
    assert storage.choose_wifi_target("不存在", profiles, "CampusWiFi") == "CampusWiFi"
    assert storage.choose_wifi_target("", profiles, "") in profiles
    assert storage.choose_wifi_target("", [], "") == ""
    print("[PASS] WiFi 目标选择：首选/当前/已保存，不绑定 iYanDa")


def test_wifi_snapshot_live():
    snap = storage.wifi_snapshot("")
    assert isinstance(snap["profiles"], list) and snap["profiles"], snap
    assert "link" in snap and "egress" in snap["link"]
    assert snap["ssid"] in snap["profiles"] or snap["ssid"] == "", snap
    print(f"[PASS] WiFi 快照：当前={snap['ssid']!r}，已保存 {len(snap['profiles'])} 个，出口={snap['link'].get('egress')}")


def test_tri_state_probe_live():
    res = network.probe_state()
    assert res["state"] in ("authenticated", "unauthenticated", "no_link", "unknown"), res
    if res["state"] == "authenticated":
        assert res["link"].get("link_ok") is True
        assert any(p.get("state") == "authenticated" for p in res["probes"][:3]), res["probes"]
    print(f"[PASS] 三态探针：{res['state']}（{res['detail']}），不依赖 ICMP")


def test_kick_guard_unit():
    """单元测试：kick_online_devices 绝不下线本机，且 payload 字段正确。"""
    c = RuijieClient()
    fake_devices = {"ok": True, "devices": [
        {"onlineUserUuid": "cur", "is_current": True, "deviceName": "本机"},
        {"onlineUserUuid": "other1", "is_current": False, "deviceName": "其他"},
    ], "current_ip": "10.0.0.1"}
    posted = []

    class FakeResp:
        content = b"{}"
        def json(self):
            return {"code": 200, "message": "OK", "data": True}

    c.redirect_to_portal = lambda: {"sessionId": "sid", "userIp": "10.0.0.1"}
    c.get_online_devices = lambda: fake_devices
    c.client.post = lambda url, json=None, headers=None: (posted.append((url, json)) or FakeResp())
    # 尝试下线本机 → 拒绝，不发请求
    r = c.kick_online_devices(["cur"])
    assert not r["ok"] and "不能下线当前" in r["message"] and not posted, r
    # 下线其他设备 → 仅发送 other1
    r = c.kick_online_devices(["other1"])
    assert r["ok"] and posted and posted[0][1]["onlineUserUuids"] == ["other1"], (r, posted)
    assert posted[0][0].endswith("/eportal/adaptor/kick-offline/batch")
    posted.clear()
    # 不指定 uuid → 自动排除本机
    r = c.kick_online_devices(None)
    assert r["ok"] and posted[0][1]["onlineUserUuids"] == ["other1"], posted
    print("[PASS] 下线其他设备：payload 正确且绝不包含本机")


def test_api_v11_live():
    tmp = Path(tempfile.mkdtemp(prefix="ysu_v11_"))
    try:
        app = WebApp()
        app.service_sync_enabled = False  # 使用临时配置目录，禁止镜像到真实 ProgramData
        app.store = storage.ConfigStore(tmp)
        app.cfg = app.store.load()
        api = Api(app)
        boot = api.bootstrap()
        assert boot["version"] == "1.2.1" and "daemon" in boot
        assert "password" not in boot["config"]
        wifi = api.get_wifi()
        assert wifi["ok"] and isinstance(wifi["profiles"], list) and "link" in wifi
        cur = wifi.get("ssid") or ""
        if cur:
            r = api.set_wifi_preferred(cur)
            assert r["ok"] and r["preferred"] == cur
            r2 = api.connect_wifi(cur)
            assert r2["ok"] and r2["preferred"] == cur, r2
        bad = api.set_wifi_preferred("__no_such_ssid__")
        assert not bad["ok"]
        print(f"[PASS] Api WiFi：读取当前={cur!r}，可设置首选并连接已保存网络")
        # 真实在线设备列表（只读）
        res = api.refresh_other_devices()
        if res["ok"]:
            cur_devs = [d for d in res["devices"] if d["is_current"]]
            others = [d for d in res["devices"] if not d["is_current"]]
            assert len(cur_devs) == 1, res["devices"]
            print(f"[PASS] Api 在线设备：本机 {len(cur_devs)}，其他 {len(others)}（已识别本机，安全）")
            # 仅验证本机保护，不真正下线别人的设备
            r = api.kick_device(cur_devs[0]["uuid"])
            assert not r["ok"] and "不能下线当前" in r["message"], r
            print("[PASS] Api 下线保护：请求下线本机被拒绝，未发送下线请求")
        else:
            print("[SKIP] 在线设备列表不可用：", res.get("message"))
        assert api.daemon_status()["ok"]
        print("[PASS] 守护状态 API 可用")
    finally:
        app.shutdown()
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    test_wifi_target_selection()
    test_wifi_snapshot_live()
    test_tri_state_probe_live()
    test_kick_guard_unit()
    test_api_v11_live()
    print("ALL V1.1 TESTS PASSED")
