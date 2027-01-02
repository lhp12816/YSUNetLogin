"""v1.2.1 代理兼容回归测试。

覆盖：开启系统代理/环境变量代理时，门户认证、状态查询、退出登录、设备管理、官方流量查询与
外网探针都必须直连校园网（trust_env=False），不再经代理转发；程序内会误导校园网请求走代理的
设置项已移除。
"""
import inspect
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import automation, storage, traffic  # noqa: E402
from app.network import _probe_task  # noqa: E402
from app.web_app import Api  # noqa: E402
from vendor.ysu_net_login import ruijie_client, self_service  # noqa: E402
from vendor.ysu_net_login.ruijie_client import RuijieClient  # noqa: E402
from vendor.ysu_net_login.self_service import SelfServiceClient  # noqa: E402


class _CaptureSession:
    instances = []

    def __init__(self):
        self.headers = {}
        self.proxies = {}
        self.trust_env = True
        self.mounted = {}
        _CaptureSession.instances.append(self)

    def mount(self, prefix, adapter):
        self.mounted[prefix] = adapter

    def get(self, *a, **k):
        raise RuntimeError("capture-stop")


def test_campus_clients_disable_env_proxy():
    # 1) 锐捷门户客户端：所有请求禁止读取系统/环境代理
    orig = ruijie_client.requests.Session
    _CaptureSession.instances = []
    ruijie_client.requests.Session = _CaptureSession
    try:
        client = RuijieClient()
        sess = client.client
        assert sess.trust_env is False, "门户客户端未禁用系统代理，开启代理时会认证失败"
        assert not hasattr(client, "proxies"), "门户客户端不应再接受代理设置"
        assert "http://" in sess.mounted and "https://" in sess.mounted
    finally:
        ruijie_client.requests.Session = orig

    # 2) 官方自助服务（流量查询）：登录会话同样必须直连
    orig = self_service.requests.Session
    _CaptureSession.instances = []
    self_service.requests.Session = _CaptureSession
    try:
        c = SelfServiceClient("202500000010", "pw")
        try:
            c.login()
        except Exception:
            pass
        assert _CaptureSession.instances, "自助服务未创建会话"
        assert _CaptureSession.instances[0].trust_env is False, "自助服务会话未禁用系统代理"
        assert not hasattr(c, "proxies"), "自助服务客户端不应再接受代理设置"
    finally:
        self_service.requests.Session = orig

    # 3) 三态探针与外网连通检测：继续保持直连
    # network/storage 使用的是同一个 requests 模块，直接替换模块属性
    import requests as _rq
    orig_rq = _rq.Session
    _CaptureSession.instances = []
    _rq.Session = _CaptureSession
    try:
        try:
            _probe_task(("http://connect.rom.miui.com/generate_204", "204", ""), 1.0)
        except Exception:
            pass
        assert _CaptureSession.instances and _CaptureSession.instances[-1].trust_env is False
        _CaptureSession.instances = []
        storage.check_internet(timeout=1.0)
        assert _CaptureSession.instances and _CaptureSession.instances[-1].trust_env is False
    finally:
        _rq.Session = orig_rq
    print("[PASS] 门户/自助服务/探针/外网检测均禁用系统与环境代理，认证与流量查询始终直连")


def test_no_proxy_setting_plumbing():
    # 函数签名不再透传 proxies（避免任何调用方把校园网请求交给代理）
    for fn in (traffic.fetch_snapshot, traffic.use_package, automation.check_and_recover,
               self_service.get_client, self_service._cache_key):
        assert "proxies" not in inspect.signature(fn).parameters, fn
    assert "proxy" not in storage.DEFAULT_CONFIG, "配置中仍保留 proxy 项"
    assert not hasattr(storage, "build_proxies")
    assert not hasattr(Api, "apply_proxy"), "界面 API 仍可设置代理"
    html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
    js = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
    assert "proxyInput" not in html and "apply_proxy" not in html, "设置页仍存在代理输入"
    assert "proxyInput" not in js and "apply_proxy" not in js, "前端仍绑定代理设置"
    # 旧配置里残留的 proxy 字段无副作用：读取后不会影响新逻辑
    base = Path(tempfile.mkdtemp(prefix="ysu_v126_"))
    try:
        import json
        (base / "gui_config.json").write_text(json.dumps({"proxy": "http://127.0.0.1:7897"}), encoding="utf-8")
        st = storage.ConfigStore(base)
        cfg = st.load()
        assert "proxy" not in storage.DEFAULT_CONFIG
        assert RuijieClient().client.trust_env is False
    finally:
        shutil.rmtree(base, ignore_errors=True)
    print("[PASS] 代理设置项与参数链路已清理，旧配置残留 proxy 字段不影响启动与直连")


if __name__ == "__main__":
    test_campus_clients_disable_env_proxy()
    test_no_proxy_setting_plumbing()
    print("ALL V1.2.6 PROXY TESTS PASSED")
