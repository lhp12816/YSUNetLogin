"""v1.1.1 缺陷修复回归测试：请求超时、安装校验、关联无 IP 恢复、ACL/任务脚本、探针多数表决、守护裁决。"""
import http.server
import json
import shutil
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import daemon, network, storage  # noqa: E402
from vendor.ysu_net_login.ruijie_client import RuijieClient  # noqa: E402


def test_client_default_timeout():
    c = RuijieClient(timeout=(0.8, 1.2))
    adapter = c.client.get_adapter("https://auth1.ysu.edu.cn/")
    assert adapter._default_timeout == (0.8, 1.2)

    class Slow(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            time.sleep(3.0)
            self.send_response(200)
            self.end_headers()
        def log_message(self, *a):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Slow)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    t0 = time.time()
    timed_out = False
    try:
        c.client.get(f"http://127.0.0.1:{srv.server_port}/slow")  # 不显式传 timeout，应套用适配器默认值
    except Exception as exc:
        timed_out = type(exc).__name__ in ("ReadTimeout", "ConnectTimeout", "Timeout")
    elapsed = time.time() - t0
    srv.shutdown()
    assert timed_out and elapsed < 2.8, (timed_out, elapsed)
    print(f"[PASS] 客户端无显式 timeout 的请求在 {elapsed:.1f}s 内超时（默认读取 1.2s），不会无限阻塞")


def test_prepare_service_config():
    cfg = {"username": "202500000001", "password": "", "auto_wifi": False, "auto_reconnect_use_saved_account": True,
           "auto_reconnect_username": "", "auto_reconnect_service": "校园网", "service": "校园网"}
    creds = {"username": "", "password": "", "reconnect_password": ""}
    _, err = daemon.prepare_service_config(cfg, creds)
    assert err and "记住密码" in err, err
    cfg2 = dict(cfg, password="pwd")
    prepared, err2 = daemon.prepare_service_config(cfg2, {"username": "202500000001", "password": "pwd", "reconnect_password": ""})
    assert not err2 and prepared["auto_wifi"] is True and prepared["daemon_enabled"] is True, (err2, prepared)
    assert prepared["username"] == "202500000001"
    print("[PASS] 安装守护前校验账号密码并强制开启 auto_wifi")


def test_acl_and_task_script():
    cmd = daemon._acl_command("C:/ProgramData/YSUNetLogin", user_sid="S-1-5-21-1-2-3-1001")
    text = " ".join(cmd)
    assert "/inheritance:r" in text and "/grant:r" in text and "*S-1-5-18:(OI)(CI)F" in text
    assert "*S-1-5-32-544:(OI)(CI)F" in text and "*S-1-5-21-1-2-3-1001:(OI)(CI)M" in text
    script = daemon._task_script(r"C:\A B\YSUNetLogin.exe", "--daemon", r"C:\A B\YSUNetLogin.exe", "--watchdog")
    for needle in ("ExecutionTimeLimit ([TimeSpan]::Zero)", "RestartCount 999", "RestartInterval (New-TimeSpan -Minutes 1)",
                   "-AllowStartIfOnBatteries", "-DontStopIfGoingOnBatteries", "-MultipleInstances IgnoreNew",
                   "New-ScheduledTaskTrigger -AtStartup", "Register-ScheduledTask", "YSUNetLogin-Daemon", "YSUNetLogin-Watchdog"):
        assert needle in script, needle
    print("[PASS] ACL 断开继承 + 任务设置（无限运行时长/失败重启/允许电池/IgnoreNew）")


def test_wifi_associated_without_ip():
    profs = ["CampusWiFi", "BackupWiFi"]
    events = []
    calls = {"dhcp": 0}

    def fake_ssid():
        return "CampusWiFi"

    def fake_netsh(*args, **kwargs):
        events.append(" ".join(args))

        class R:
            returncode = 0
            stdout = ""
            stderr = ""
        return R()

    def fake_dhcp(interface="", timeout=12.0):
        calls["dhcp"] += 1
        calls["dhcp_args"] = (interface, timeout)
        return True, "DHCP 续租完成"

    orig = (storage.wifi_profiles, storage.wifi_current_ssid, storage._netsh, storage.dhcp_renew,
            storage.network.link_state, storage.wifi_disconnect, storage.network.wifi_interface_alias)
    try:
        storage.wifi_profiles = lambda: profs
        storage.wifi_current_ssid = fake_ssid
        storage._netsh = fake_netsh
        storage.dhcp_renew = fake_dhcp
        storage.network.wifi_interface_alias = lambda saved=None: "WLAN"
        storage.wifi_disconnect = lambda *a, **k: (events.append("disconnect") or (True, "ok"))
        storage.network.link_state = lambda: {"link_ok": False, "wired_ok": False, "egress": "none",
                                              "is_wifi": True, "interfaces": [{"index": 1}]}
        ok, msg = storage.wifi_connect("CampusWiFi", wait_seconds=0.1)
        assert ok is False and "未获取到 IP" in msg, (ok, msg)
        # 每轮最多续租一次，且按接口续租（不再全量 ipconfig /renew），避免超出单周期预算
        assert calls["dhcp"] == 1 and calls["dhcp_args"] == ("WLAN", 12.0), calls
        assert any("disconnect" in e for e in events), events
        assert any("wlan connect" in e and "name=CampusWiFi" in e for e in events), events
        # 排除失败 SSID 后应轮到 BackupWiFi
        assert storage.choose_wifi_target("", profs, "CampusWiFi", exclude=["CampusWiFi"]) == "BackupWiFi"
        assert storage.choose_wifi_target("", profs, "CampusWiFi", exclude=["CampusWiFi", "BackupWiFi"]) in profs
    finally:
        (storage.wifi_profiles, storage.wifi_current_ssid, storage._netsh, storage.dhcp_renew,
         storage.network.link_state, storage.wifi_disconnect, storage.network.wifi_interface_alias) = orig
    print("[PASS] WiFi 已关联但无 IP：按接口单次 DHCP 续租→断开重连，不误报成功；失败 SSID 可轮换")


def test_probe_majority():
    link = {"link_ok": True, "interfaces": [{"index": 1}], "default_route": {"if_index": 1}}
    orig = (network.link_state, network._probe_task)

    def run_with(states):
        seq = iter(states)
        network._probe_task = lambda target, timeout: next(seq)
        return network.probe_state()

    try:
        network.link_state = lambda: link
        r = run_with([
            {"state": "authenticated"}, {"state": "authenticated"}, {"state": "unknown", "error": "timeout"},
            {"state": "unauthenticated", "portal_url": "https://auth1.ysu.edu.cn/x"},
        ])
        assert r["state"] == "authenticated" and "2/3" in r["detail"], r
        r = run_with([
            {"state": "authenticated"}, {"state": "unauthenticated", "portal_url": "https://auth1.ysu.edu.cn/eportal/redirect.jsp"},
            {"state": "unknown"}, {"state": "unauthenticated"},
        ])
        assert r["state"] == "unknown", r  # 无多数票，不武断判定
        r = run_with([
            {"state": "unauthenticated", "portal_url": "https://auth1.ysu.edu.cn/eportal/redirect.jsp"},
            {"state": "unauthenticated", "portal_url": "https://auth1.ysu.edu.cn/eportal/redirect.jsp"},
            {"state": "authenticated"}, {"state": "unauthenticated"},
        ])
        assert r["state"] == "unauthenticated" and r["portal_url"].startswith("https://auth1.ysu.edu.cn"), r
    finally:
        network.link_state, network._probe_task = orig
    print("[PASS] 探针多数表决：2/3 通过才算在线或未认证，平票/分裂记为 unknown")


def test_daemon_cycle_rules():
    import os
    tmp = Path(tempfile.mkdtemp(prefix="ysu_v111_"))
    old_sd = os.environ.get("YSUNET_SERVICE_DIR")
    os.environ["YSUNET_SERVICE_DIR"] = str(tmp)  # 隔离心跳与日志，不写入真实 ProgramData
    try:
        store = storage.ConfigStore(tmp, machine_credentials=True)
        cfg = store.load()
        cfg.update({"username": "202500000001", "password": "pwd", "save_password": True,
                    "auto_wifi": False, "service": "校园网"})
        assert store.save(cfg)
        link = {"link_ok": True, "wired_ok": False, "egress": "wifi", "iface_kind": "wifi", "wifi_ok": True,
                "is_wifi": True, "ip": "10.0.0.2", "gateway": "10.0.0.1", "interfaces": [{"index": 1}],
                "default_route": {"if_index": 1}}
        calls = []
        orig = (daemon.network.probe_state, daemon.storage.auto_wifi_connect, daemon.check_and_recover,
                daemon.storage.wifi_current_ssid)
        try:
            # A. auto_wifi=False 时守护也必须执行 WiFi 恢复；恢复后探针通过
            daemon.storage.wifi_current_ssid = lambda: "CampusWiFi"
            daemon.storage.auto_wifi_connect = lambda *a, **k: (calls.append(("wifi", a, k)) or (True, "已连接到 CampusWiFi"))
            seq = iter([
                {"state": "no_link", "link": {"link_ok": False, "interfaces": [], "egress": "none"}, "probes": [], "detail": "链路未就绪"},
                {"state": "authenticated", "link": link, "probes": [], "detail": "多数探针通过（3/3）"},
            ])
            daemon.network.probe_state = lambda: next(seq)
            summary = daemon._run_cycle(store, 0, [])
            assert calls and summary["online"] is True and summary["action"] == "wifi_connect", (calls, summary)
            # B. 门户说在线但外网探针未通过 → 不得判 online（防误报）
            calls.clear()
            seq2 = iter([
                {"state": "unauthenticated", "link": link, "probes": [], "detail": "被重定向", "portal_url": "https://auth1.ysu.edu.cn/x"},
                {"state": "unauthenticated", "link": link, "probes": [], "detail": "被重定向"},
            ])
            daemon.network.probe_state = lambda: next(seq2)
            daemon.check_and_recover = lambda **kw: {"action": "login", "online_after": True, "online_before": False,
                                                     "message": "自动登录成功，网络已恢复", "login_error": ""}
            summary = daemon._run_cycle(store, 0, [])
            assert summary["online"] is False and "外网检测未通过" in summary["message"], summary
        finally:
            (daemon.network.probe_state, daemon.storage.auto_wifi_connect, daemon.check_and_recover,
             daemon.storage.wifi_current_ssid) = orig
    finally:
        if old_sd is None:
            os.environ.pop("YSUNET_SERVICE_DIR", None)
        else:
            os.environ["YSUNET_SERVICE_DIR"] = old_sd
        shutil.rmtree(tmp, ignore_errors=True)
    print("[PASS] 守护周期：无视 auto_wifi 开关执行 WiFi 恢复；探针为最终裁决，门户误报在线会被推翻")


if __name__ == "__main__":
    test_client_default_timeout()
    test_prepare_service_config()
    test_acl_and_task_script()
    test_wifi_associated_without_ip()
    test_probe_majority()
    test_daemon_cycle_rules()
    print("ALL V1.1.1 TESTS PASSED")
