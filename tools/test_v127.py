"""v1.2.2 状态显示“已连接但信息全空”修复回归测试。

覆盖：
1. 门户占位会话返回缺少 redirectUrl 的不完整数据时，不再误判已登录；
   以真实门户会话复核，且拿不到完整用户信息时不返回空壳在线状态。
2. WebApp._poll_status 并发调用合并为一次查询，状态更新与快照原子化，
   不再出现“online=True 但 status_data 为空”；不完整在线信息不覆盖旧的有效状态。
3. 前端对在线但信息未同步的状态显示“同步中”，并自动补查。
"""
import os
import shutil
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import web_app as web_app_mod  # noqa: E402
from app.web_app import WebApp  # noqa: E402
from vendor.ysu_net_login.ruijie_client import RuijieClient  # noqa: E402


def _user_info(username="202500000010", ip="10.0.0.9", service="校园网", result="success", redirect=None):
    portal = {"result": result, "userName": username, "userIp": ip, "service": service}
    if redirect is not None:
        portal["redirectUrl"] = redirect
    online = {"authenticationTime": "2027-01-02 17:00:00", "nodePhysicalLocation": "教学区域有线"} if username else {}
    return {"portalOnlineUserInfo": portal, "onlineUser": online}


def test_check_login_status_rejects_empty_payload():
    # 1) 占位会话返回 fail 且缺少 redirectUrl（本次故障触发条件）：应走真实会话复核并拿到完整信息
    client = object.__new__(RuijieClient)
    client.verbose = False
    calls = {"user_info": [], "redirect": 0, "online": 0}

    def get_online_user_info(session_id="114514"):
        calls["user_info"].append(session_id)
        if session_id == "114514":
            bad = _user_info(username=None, ip=None, result="fail")
            bad["portalOnlineUserInfo"].pop("redirectUrl", None)
            return bad
        return _user_info()

    client.get_online_user_info = get_online_user_info
    client.redirect_to_portal = lambda *a, **k: (calls.__setitem__("redirect", calls["redirect"] + 1) or {"sessionId": "sess-ok"})
    client.user_online = lambda si: (calls.__setitem__("online", calls["online"] + 1) or {"online": True})
    ok, info = client.check_login_status()
    assert ok is True and client._online_user_valid(info) and info["portalOnlineUserInfo"]["userName"] == "202500000010", (ok, info)
    assert calls["redirect"] == 1 and calls["online"] == 1 and "sess-ok" in calls["user_info"], calls

    # 2) 会话在线但始终拿不到完整用户信息：不得返回“在线 + 空信息”
    client2 = object.__new__(RuijieClient)
    client2.verbose = False
    attempts = {"n": 0}

    def bad_user_info(session_id="114514"):
        attempts["n"] += 1
        return _user_info(username=None, ip=None, result="success")  # 无 userName/userId，且无 redirectUrl

    client2.get_online_user_info = bad_user_info
    client2.redirect_to_portal = lambda *a, **k: {"sessionId": "sess-x"}
    client2.user_online = lambda si: {"online": True}
    t0 = time.time()
    ok2, info2 = client2.check_login_status()
    assert ok2 is False and info2 is None, (ok2, info2)
    assert attempts["n"] >= 3, "占位查询 + 会话用户信息重试应至少 3 次"  # 1 占位 + 2 次会话重试
    st = client2.get_status()
    assert st.get("online") is False and st.get("data") == {}, st

    # 3) 占位会话直接返回完整在线信息：无需额外门户请求
    client3 = object.__new__(RuijieClient)
    client3.verbose = False
    client3.get_online_user_info = lambda *a, **k: _user_info(redirect="https://auth1.ysu.edu.cn/eportal/redirect.jsp")
    client3.redirect_to_portal = lambda *a, **k: (_ for _ in ()).throw(AssertionError("不应回退"))
    ok3, info3 = client3.check_login_status()
    assert ok3 is True and client3._online_user_valid(info3)
    st3 = client3.get_status()
    assert st3["online"] is True and st3["data"]["username"] == "202500000010" and st3["data"]["ip"] == "10.0.0.9", st3
    print("[PASS] 门户状态校验：空壳在线数据不再被误判为已连接，真实会话复核可拿到完整信息")


def test_poll_status_coalesces_and_never_torn():
    base = Path(tempfile.mkdtemp(prefix="ysu_v127_"))
    old = os.environ.get("YSUNET_USER_DIR")
    os.environ["YSUNET_USER_DIR"] = str(base)
    app = None
    try:
        app = WebApp()
        app.service_sync_enabled = False
        gate = threading.Event()
        calls = {"n": 0}

        class SlowClient:
            def __init__(self, *a, **k):
                pass

            def get_status(self):
                calls["n"] += 1
                gate.wait(timeout=3.0)
                return {"online": True, "data": {
                    "username": "202500000010", "service_name": "校园网",
                    "ip": "10.0.0.9", "login_time": "2027-01-02 17:00:00", "location": "教学区域有线"}}

        orig = web_app_mod.RuijieClient
        web_app_mod.RuijieClient = SlowClient
        try:
            results = []
            threads = [threading.Thread(target=lambda: results.append(app._poll_status())) for _ in range(3)]
            for t in threads:
                t.start()
            deadline = time.time() + 3
            while time.time() < deadline and calls["n"] < 1:
                time.sleep(0.02)
            time.sleep(0.15)
            assert calls["n"] == 1, f"并发状态查询应合并为一次，实际 {calls['n']} 次"
            snap = app._state_payload()
            assert snap["online"] is None and snap["data"] == {}, "首次查询完成前不应出现半成品在线状态"
            gate.set()
            for t in threads:
                t.join(timeout=3)
            assert len(results) == 3 and all(r.get("online") is True for r in results), results
            assert calls["n"] == 1, f"等待中的调用应复用在途结果，实际请求 {calls['n']} 次"
            assert app.online is True and app.status_data.get("username") == "202500000010" and app.status_data.get("ip") == "10.0.0.9", app.status_data
            assert app._state_payload()["data"] == app.status_data

            # 不完整在线信息：有旧有效数据时保留，不覆盖成全 —
            class EmptyOnlineClient:
                def __init__(self, *a, **k):
                    pass

                def get_status(self):
                    return {"online": True, "data": {}}

            web_app_mod.RuijieClient = EmptyOnlineClient
            app._poll_status()
            assert app.online is True and app.status_data.get("username") == "202500000010", (app.online, app.status_data)

            # 无旧有效数据时：回到“检测中”（online=None），绝不能是 online=True + 空 data
            app.online = None
            app.status_data = {}
            r = app._poll_status()
            assert app.online is None and app.status_data == {} and r.get("online") is None, (r, app.online, app.status_data)
        finally:
            web_app_mod.RuijieClient = orig
    finally:
        if app is not None:
            try:
                app.shutdown()
            except Exception:
                pass
        if old is None:
            os.environ.pop("YSUNET_USER_DIR", None)
        else:
            os.environ["YSUNET_USER_DIR"] = old
        shutil.rmtree(base, ignore_errors=True)
    print("[PASS] 状态轮询串行合并、快照原子，空壳在线信息不会出现")


def test_force_poll_does_not_reuse_stale_inflight():
    """登录/下线等操作后的强制刷新不能复用在操作前已开始的旧查询。"""
    base = Path(tempfile.mkdtemp(prefix="ysu_v127f_"))
    old = os.environ.get("YSUNET_USER_DIR")
    os.environ["YSUNET_USER_DIR"] = str(base)
    app = None
    try:
        app = WebApp()
        app.service_sync_enabled = False
        started = threading.Event()
        release = threading.Event()
        calls = {"n": 0}

        class Client:
            def __init__(self, *a, **k):
                pass

            def get_status(self):
                calls["n"] += 1
                if calls["n"] == 1:
                    started.set()
                    release.wait(timeout=3.0)
                    return {"online": False, "data": {}}  # 操作前的旧结果：未在线
                return {"online": True, "data": {
                    "username": "202500000010", "service_name": "校园网",
                    "ip": "10.0.0.9", "login_time": "2027-01-02 17:00:00", "location": "教学区域有线"}}

        orig = web_app_mod.RuijieClient
        web_app_mod.RuijieClient = Client
        try:
            old_thread = threading.Thread(target=app._poll_status)
            old_thread.start()
            assert started.wait(timeout=2)
            fresh = {}

            def run_fresh():
                fresh["res"] = app._poll_status(force=True)

            new_thread = threading.Thread(target=run_fresh)
            new_thread.start()
            time.sleep(0.15)
            assert calls["n"] == 1, "旧查询未结束时不应并发发起新查询"
            release.set()
            old_thread.join(timeout=3)
            new_thread.join(timeout=3)
            assert calls["n"] == 2, f"force=True 应在旧查询结束后重新查询，实际请求 {calls['n']} 次"
            assert fresh["res"].get("online") is True, fresh
            assert app.online is True and app.status_data.get("username") == "202500000010", (app.online, app.status_data)
        finally:
            web_app_mod.RuijieClient = orig
    finally:
        if app is not None:
            try:
                app.shutdown()
            except Exception:
                pass
        if old is None:
            os.environ.pop("YSUNET_USER_DIR", None)
        else:
            os.environ["YSUNET_USER_DIR"] = old
        shutil.rmtree(base, ignore_errors=True)
    print("[PASS] force 刷新不复用操作前的旧查询结果")


def test_frontend_pending_state():
    html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
    js = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
    assert "正在同步连接信息" in html or "正在同步连接信息" in js
    assert "ensureStatusInfo" in js and "已连接 · 同步中" in js
    assert "'正在检测状态…'" in js and "infoPending" in js
    for jargon in ("三态探针", "三态探测", "守护自愈", "后台守护", "高频检测", "SSID", "DPAPI", "凭据", "看门狗", "心跳"):
        assert jargon not in html, f"关于页/设置页仍残留术语：{jargon}"
    assert "面向燕山大学校园网的登录与自动连接工具" in html
    print("[PASS] 前端在线但信息未就绪时显示同步中并自动补查；界面文案已去除内部术语")


if __name__ == "__main__":
    test_check_login_status_rejects_empty_payload()
    test_poll_status_coalesces_and_never_torn()
    test_force_poll_does_not_reuse_stale_inflight()
    test_frontend_pending_state()
    print("ALL V1.2.7 STATUS TESTS PASSED")
