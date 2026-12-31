"""v1.1.10 回归测试：下拉框 Esc/失焦关闭、账户信息失败 60 秒重试。"""
import os
import re
import shutil
import sys
import tempfile
import time
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import daemon, storage  # noqa: E402
from app import web_app as web_app_mod  # noqa: E402
from app.web_app import WebApp  # noqa: E402

JS = (ROOT / "web" / "app.js").read_text(encoding="utf-8")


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


# ---------------------------------------------------------------------------
# 2. 自定义下拉：焦点在选项上按 Esc 可关闭并回到触发按钮；Tab 移出自动关闭
# ---------------------------------------------------------------------------
def test_saved_dropdown_escape_and_focusout():
    btn_block = JS[JS.index("$('savedAccountBtn').addEventListener('keydown'"):]
    btn_block = btn_block[:btn_block.index("});") + 3]
    assert "Escape" not in btn_block, "Esc 应由 document 级监听统一处理，避免只在按钮聚焦时生效"
    assert "document.addEventListener('keydown'" in JS
    m = re.search(r"document\.addEventListener\('keydown', \(e\) => \{\s*const wrap = \$\('savedAccountWrap'\);\s*"
                  r"if \(e\.key === 'Escape' && wrap && wrap\.classList\.contains\('open'\)\) \{\s*"
                  r"e\.preventDefault\(\);\s*closeSavedAccountsMenu\(\);\s*"
                  r"const btn = \$\('savedAccountBtn'\); if \(btn\) btn\.focus\(\);", JS)
    assert m, "缺少 document 级 Esc 关闭并回焦触发按钮"
    m2 = re.search(r"document\.addEventListener\('focusin', \(e\) => \{\s*const wrap = \$\('savedAccountWrap'\);\s*"
                   r"if \(wrap && wrap\.classList\.contains\('open'\) && !wrap\.contains\(e\.target\)\) closeSavedAccountsMenu\(\);", JS)
    assert m2, "缺少 focusin 移出自动关闭"
    print("[PASS] 自定义下拉：焦点在任意选项按 Esc 关闭并回到按钮；Tab 移出下拉区域自动收起")


# ---------------------------------------------------------------------------
# 3. 账户信息刷新失败：缓存流量保留，60 秒后可重试（不是等满 5 分钟）
# ---------------------------------------------------------------------------
def test_account_info_failure_retries_after_60s():
    base = Path(tempfile.mkdtemp(prefix="ysu_v1110_fetch_"))
    old = os.environ.get("YSUNET_USER_DIR")
    os.environ["YSUNET_USER_DIR"] = str(base)
    app = WebApp()
    app.service_sync_enabled = False
    calls = {"info": 0}

    class FakeClient:
        def __init__(self, proxies=None):
            pass

        def get_account_info(self):
            calls["info"] += 1
            if calls["info"] == 1:
                raise RuntimeError("portal timeout")
            return {"name": "王小明", "accountInfo": [{"title": "剩余流量", "content": "6.5GB"}]}

    orig = web_app_mod.RuijieClient
    web_app_mod.RuijieClient = FakeClient
    try:
        assert web_app_mod.TRAFFIC_REFRESH_SECONDS == 300
        app.online = True
        app.status_data = {"username": "u1", "service_name": "校园网"}
        app.cfg["service"] = "校园网"
        app.account_names["u1"] = "王小明"
        app.account_traffic["u1"] = "7GB"
        app._account_info_at["u1"] = time.time() - (web_app_mod.TRAFFIC_REFRESH_SECONDS + 5)

        app._maybe_fetch_account_name("u1")
        deadline = time.time() + 3
        while time.time() < deadline and ("u1" in app._name_fetching or calls["info"] == 0):
            time.sleep(0.02)
        assert calls["info"] == 1
        assert app.account_traffic.get("u1") == "7GB", "刷新失败应保留上次有效流量"
        age = time.time() - app._account_info_at["u1"]
        assert 225 <= age <= 260, f"失败后时间戳应后退到约 60 秒后可重试（age={age:.1f}s）"

        # 立即再轮询不应重试（仍需等待约 60 秒）
        app._maybe_fetch_account_name("u1")
        time.sleep(0.15)
        assert calls["info"] == 1, calls

        # 60 秒后重试成功：流量更新，并恢复正常 5 分钟刷新节拍
        app._account_info_at["u1"] = time.time() - (web_app_mod.TRAFFIC_REFRESH_SECONDS + 1)
        app._maybe_fetch_account_name("u1")
        deadline = time.time() + 3
        while time.time() < deadline and app.account_traffic.get("u1") != "6.5GB":
            time.sleep(0.02)
        assert calls["info"] == 2 and app.account_traffic.get("u1") == "6.5GB", (calls, app.account_traffic)
        assert time.time() - app._account_info_at["u1"] < 5, "成功后应按正常 5 分钟周期刷新"
        print("[PASS] 账户信息刷新失败：保留缓存流量，失败后约 60 秒即可重试；成功后恢复 5 分钟节拍")
    finally:
        web_app_mod.RuijieClient = orig
        app.shutdown()
        if old is None:
            os.environ.pop("YSUNET_USER_DIR", None)
        else:
            os.environ["YSUNET_USER_DIR"] = old
        shutil.rmtree(base, ignore_errors=True)


if __name__ == "__main__":
    test_saved_dropdown_escape_and_focusout()
    test_account_info_failure_retries_after_60s()
    print("ALL V1.1.10 TESTS PASSED")
