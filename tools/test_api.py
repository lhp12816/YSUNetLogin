"""WebApp / Api 层集成测试：监控线程调度、自动检测（当前在线场景）、配置事件推送。

使用临时目录作为配置目录，不会改动真实用户配置。
"""
import json
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import storage  # noqa: E402
from app.web_app import Api, WebApp  # noqa: E402


class FakeWindow:
    def __init__(self):
        self.scripts = []

    def evaluate_js(self, script):
        self.scripts.append(script)
        return None

    def events(self):
        out = []
        for s in self.scripts:
            if "onEvent(" in s:
                body = s[s.index("onEvent(") + len("onEvent("):].rstrip(");\n ")
                try:
                    out.append(json.loads(body))
                except Exception:
                    pass
        return out


def main():
    tmp = Path(tempfile.mkdtemp(prefix="ysu_api_"))
    app = WebApp()
    app.service_sync_enabled = False  # 使用临时配置目录，禁止镜像到真实 ProgramData
    app.store = storage.ConfigStore(tmp)
    app.cfg = app.store.load()
    app.window = FakeWindow()
    # 本测试验证 GUI 本地监控回退路径；若本机已安装后台守护，显式按“未运行守护”处理
    app._daemon_active = lambda: False
    api = Api(app)

    boot = api.bootstrap()
    assert boot["version"] == "1.2.0", boot["version"]
    assert boot["config"]["accent"] in ("ysu", "indigo", "teal", "violet", "amber", "rose")
    assert "password" not in boot["config"], "bootstrap 不应返回密码字段"
    assert app.online is None
    print("[PASS] bootstrap 返回结构正确，且不包含敏感字段")

    # 启用自动重连（间隔 1 分钟），确认定时时间被设置
    res = api.save_reconnect({"enabled": True, "interval": 1, "use_saved": True,
                              "username": "", "service": "校园网", "drop_window_minutes": 0})
    assert res["ok"] and res["monitor"]["enabled"] and res["monitor"]["interval"] == 1
    assert res["monitor"]["next_check_at"] > time.time(), res["monitor"]
    # 非法间隔会被钳制到 1–60
    res = api.save_reconnect({"enabled": True, "interval": 999, "use_saved": True})
    assert res["monitor"]["interval"] == 60
    res = api.save_reconnect({"enabled": True, "interval": 1, "use_saved": True, "drop_window_minutes": 0})
    print("[PASS] 自动重连设置保存 + 间隔钳制 + 下次检测时间计算")

    # 启动监控线程，并把下次检测提前到 1 秒后 → 应触发一次定时检测
    app._next_check = time.time() + 1.0
    app._stop.clear()
    t = threading.Thread(target=app._monitor_loop, daemon=True)
    t.start()
    deadline = time.time() + 8
    started = False
    while time.time() < deadline:
        if any("自动任务开始：定时检测" in e["msg"] for e in list(app.logs)):
            started = True
            break
        time.sleep(0.2)
    assert started, "监控线程未触发定时检测: " + str(list(app.logs))
    # 等待检测完成（当前已在线 → 不应调用登录）
    deadline = time.time() + 10
    while time.time() < deadline and app._monitor_running:
        time.sleep(0.2)
    logs = [e["msg"] for e in app.logs]
    assert any("当前已在线" in m for m in logs), logs
    assert not any("正在自动登录" in m for m in logs), "在线时不应触发登录"
    assert app._next_check > time.time() + 30, "完成后应重新排期（1 分钟后）"
    assert app.online is True and app.status_data.get("ip"), app.status_data
    print("[PASS] 监控线程定时检测：已在线 → 不登录，重新排期，状态已同步")

    # 手动检测（在线场景）
    res = api.run_monitor_now()
    assert res["ok"] and res["started"], res
    deadline = time.time() + 8
    while time.time() < deadline and app._monitor_running:
        time.sleep(0.2)
    logs = [e["msg"] for e in app.logs]
    assert any("检测完成：当前已在线" in m for m in logs), logs[-6:]
    print("[PASS] 手动检测：在线时提示无需登录")

    # 关闭自动重连 → 定时器清零、monitor 事件推送
    res = api.save_reconnect({"enabled": False, "interval": 1, "use_saved": True})
    assert res["ok"] and not res["monitor"]["enabled"] and res["monitor"]["next_check_at"] == 0, res
    ev_types = [e["type"] for e in app.window.events()]
    assert "monitor" in ev_types and "log" in ev_types and "state" in ev_types, set(ev_types)
    print("[PASS] 关闭自动重连 + 事件推送（state/log/monitor）")

    # 外观 / 主题色 / 代理等设置项
    assert api.set_appearance("light")["ok"] and app.cfg["appearance"] == "light"
    assert api.set_appearance("dark")["ok"]
    assert api.set_accent("teal")["ok"] and app.cfg["accent"] == "teal"
    assert api.apply_proxy("127.0.0.1:7890")["ok"] and app.cfg["proxy"] == "http://127.0.0.1:7890"
    saved = json.loads((tmp / "gui_config.json").read_text(encoding="utf-8"))
    assert saved["accent"] == "teal" and "password" not in saved
    print("[PASS] 外观 / 主题色 / 代理设置落盘正确")

    app.shutdown()
    print("ALL API TESTS PASSED")


if __name__ == "__main__":
    main()
