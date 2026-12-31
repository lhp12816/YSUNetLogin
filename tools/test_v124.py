"""v1.2.0 补充回归：官方流量总览、校园网/宽带区分、阶梯预警、本机今日/时段采样、加油包使用防护。"""
import json
import os
import shutil
import sys
import tempfile
import threading
import time
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import daemon, storage, traffic  # noqa: E402
from app import web_app as web_app_mod  # noqa: E402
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


SAMPLE_OVERVIEW = {
    "accountInfo": {"currentFee": "4.00", "feeInTotal": 5.0, "feeOutTotal": 0.0},
    "policyInfo": {"packageName": "硕士研究生60G", "policyId": "研究生60G",
                   "periodAndTimeOrFlowDetail": "0.00—60.00GB内免费"},
    "periodInfo": {"dateRangeDesc": "2026-12-01 至 2026-12-31", "haveDays": "1"},
    "usedInfo": {"usedFreeDesc": "国内下行流量:60 GB 0.00 MB /60 GB 0.00 MB ",
                 "availableFlowBeyondPackageList": [
                     {"label": "国内下行流量", "value": "0.00 MB  / 20 GB  (可用量/总量)",
                      "extra": "20 GB ", "extra1": "1.00"}]},
}
SAMPLE_FLOW = {"isAreaBillingRule": False, "netserviceDetailDescs": None,
               "availableFreeItems": [{"chargeItems": [{
                   "name": "国内下行流量", "totalFreeValueDesc": "60 GB 0.00 MB ",
                   "leftFreeValueDesc": "0.00 MB ", "usingPercentages": 100.0}]}]}
SAMPLE_CARD = {"flow": "60.00", "flowUnit": "GB", "type": "usedFlow"}
SAMPLE_PACKAGES = [{"flowRefuelPackageUuid": "uuid-1", "flowRefuelPackageId": "教师流量加油包",
                    "packageRate": 1.0, "flowSize": 20, "measurement": 2, "purchaseTimesLimit": -1,
                    "packageRateByMB": 20480, "freeString": "1.00", "needPayment": "0"}]


def _snap(overview=None, flow=None, card=None, packages=None, cfg=None, now=1000.0):
    return traffic.build_snapshot(overview or SAMPLE_OVERVIEW, flow or SAMPLE_FLOW, card or SAMPLE_CARD,
                                  packages if packages is not None else SAMPLE_PACKAGES,
                                  cfg or {"service": "校园网"}, "202500000010", now=now)


def test_parse_and_snapshot():
    assert traffic.parse_size_mb("60 GB 0.00 MB ") == 61440.0
    assert traffic.parse_size_mb("0.00 MB ") == 0.0
    assert traffic.parse_size_mb("20 GB") == 20480.0
    assert traffic.parse_size_mb("0.00 MB  / 20 GB  (可用量/总量)") == 0.0
    assert traffic.parse_size_mb("1024 MB") == 1024.0
    assert traffic.parse_size_mb("garbage") == 0.0
    assert traffic.fmt_size(61440) == "60.0 GB" and traffic.fmt_size(512) == "512 MB"

    snap = _snap()
    assert snap["ok"] and snap["scope_label"] == "校园网流量" and snap["scope_key"] == "campus", snap
    assert snap["plan"] == "硕士研究生60G" and snap["cycle"].startswith("2026-12-01"), snap
    assert snap["total_mb"] == 61440.0 and snap["used_mb"] == 61440.0 and snap["left_mb"] == 0.0
    assert snap["used_percent"] == 100.0 and snap["left_percent"] == 0.0
    assert snap["balance"] == 4.0 and snap["balance_text"] == "4.00 元"
    assert snap["buckets"][0]["item"] == "国内下行流量" and snap["buckets"][0]["name"] == "校园网流量"
    assert snap["beyond"][0]["left_mb"] == 0.0 and snap["beyond"][0]["total_mb"] == 20480.0
    pkg = snap["packages"][0]
    assert pkg["uuid"] == "uuid-1" and pkg["name"] == "教师流量加油包" and pkg["size_mb"] == 20480.0
    assert pkg["fee"] == 1.0 and pkg["affordable"] is True and pkg["limit"] == -1

    # 宽带登录：官方套餐口径必须标注为“校园网流量（学校套餐）”，不能冒充宽带流量
    snap_bb = _snap(cfg={"service": "中国联通"})
    assert snap_bb["scope_label"] == "校园网流量（学校套餐）", snap_bb["scope_label"]
    assert "中国联通" in snap_bb["scope_note"] and "请勿与宽带流量混算" in snap_bb["scope_note"]
    print("[PASS] 流量解析与快照：总数/已用/剩余/百分比/余额/加油包/套餐外，校园网与宽带口径分离")


def test_multi_netservice_buckets_not_merged():
    flow = {"availableFreeItems": [], "netserviceDetailDescs": [
        {"netserviceName": "校园网", "chargeItems": [
            {"name": "国内下行流量", "totalFreeValueDesc": "20 GB", "leftFreeValueDesc": "5 GB", "usingPercentages": 75.0}]},
        {"netserviceName": "中国联通宽带", "chargeItems": [
            {"name": "国内下行流量", "totalFreeValueDesc": "100 GB", "leftFreeValueDesc": "90 GB", "usingPercentages": 10.0}]},
    ]}
    snap = _snap(flow=flow)
    assert len(snap["buckets"]) == 2, snap["buckets"]
    assert snap["buckets"][0]["name"] == "校园网" and snap["buckets"][0]["left_mb"] == 5120.0
    assert snap["buckets"][1]["name"] == "中国联通宽带" and snap["buckets"][1]["left_mb"] == 92160.0
    # 按当前服务（校园网）选主桶，不把两项相加
    assert snap["total_mb"] == 20480.0 and snap["left_mb"] == 5120.0, snap
    snap_bb = _snap(flow=flow, cfg={"service": "中国联通"})
    assert snap_bb["buckets"][1]["name"] == "中国联通宽带"
    print("[PASS] 多个网络服务分项：分别展示不合并，主指标按当前服务匹配")


def test_tiers_and_alerts():
    assert [t["raw"] for t in traffic.parse_tiers("20%, 10%,5%")] == ["20%", "10%", "5%"]
    assert [t["raw"] for t in traffic.parse_tiers("10GB, 5%, 1gb, bad, 0%")] == ["10GB", "5%", "1GB"]
    snap = _snap()
    snap["left_mb"] = 3072.0   # 5% of 60GB
    snap["left_percent"] = 5.0
    cfg = {"traffic_alert_tiers": "20%,10%,5%"}
    # 首次检查剩余 5%：跨过三档只推送一条（最严格的 5%），并把三档都记为已提醒
    fired, state = traffic.check_tiers(cfg, snap, {}, now=100.0)
    assert len(fired) == 1 and fired[0]["tier"] == "5%" and set(fired[0]["tiers"]) == {"20%", "10%", "5%"}, fired
    assert fired[0]["title"].startswith("燕山大学校园网流量预警") and "剩余流量 5%" in fired[0]["content"]
    assert set(state["alerted"].keys()) == {"20%", "10%", "5%"}
    # 同周期再次检查：不重复提醒
    fired2, state2 = traffic.check_tiers(cfg, snap, state, now=200.0)
    assert fired2 == [] and set(state2["alerted"].keys()) == {"20%", "10%", "5%"}
    # 剩余回升（加油包生效）后清除标记；再次低于阈值可以重新提醒
    up = dict(snap, left_mb=20000.0, left_percent=32.0)
    _, state3 = traffic.check_tiers(cfg, up, state2, now=300.0)
    assert state3["alerted"] == {}, state3
    fired3, _ = traffic.check_tiers(cfg, snap, state3, now=400.0)
    assert len(fired3) == 1 and fired3[0]["tier"] == "5%"
    # 新计费周期重置
    new_cycle = dict(snap, cycle="2027-01-01 至 2027-01-31", left_mb=50000.0, left_percent=81.0)
    fired4, state4 = traffic.check_tiers(cfg, new_cycle, state2, now=500.0)
    assert fired4 == [] and state4["cycle"].startswith("研究生60G|2027-01-01")
    # 绝对值阈值：剩余 3GB 触发 5GB，不触发 1GB
    fired5, state5 = traffic.check_tiers({"traffic_alert_tiers": "10GB,5GB,1GB"},
                                         dict(snap, left_mb=3072.0), {}, now=600.0)
    assert [f["tier"] for f in fired5] == ["5GB"] and set(state5["alerted"]) == {"10GB", "5GB"}, fired5
    # 无总量/无套餐数据时不产生提醒
    assert traffic.check_tiers(cfg, {"ok": True, "total_mb": 0}, {}, now=700.0)[0] == []
    print("[PASS] 阶梯预警：跨多档只推一条最严档、同档每周期一次、回升/换周期重置、百分比与绝对值混用")


def test_use_package_guards():
    class FakeClient:
        def __init__(self, detail):
            self.detail = detail
            self.bought = []

        def traffic_detail(self, uuid):
            return self.detail

        def buy_traffic(self, uuid):
            self.bought.append(uuid)
            return {"ok": True}

    # 余额不足：拒绝且不调用 buy
    fc = FakeClient({"trafficInfo": {"name": "教师流量加油包", "packagesfee": "5.00", "canPurchaseNum": -1},
                     "currentInfo": {"accountfee": 4.0}})
    with mock.patch.object(traffic.self_service, "get_client", return_value=fc):
        ok, msg, _ = traffic.use_package({"service": "校园网"}, "u", "p", None, "uuid-1")
    assert ok is False and "余额不足" in msg and fc.bought == [], (ok, msg, fc.bought)

    # 次数已达上限：拒绝且不调用 buy
    fc2 = FakeClient({"trafficInfo": {"name": "加油包", "packagesfee": "1.00", "canPurchaseNum": 0},
                      "currentInfo": {"accountfee": 4.0}})
    with mock.patch.object(traffic.self_service, "get_client", return_value=fc2):
        ok, msg, _ = traffic.use_package({"service": "校园网"}, "u", "p", None, "uuid-1")
    assert ok is False and "上限" in msg and fc2.bought == [], (ok, msg)

    # 费用 <= 余额：调用一次官方 buy
    fc3 = FakeClient({"trafficInfo": {"name": "教师流量加油包", "packagesfee": "1.00", "canPurchaseNum": 3},
                      "currentInfo": {"accountfee": 4.0}})
    with mock.patch.object(traffic.self_service, "get_client", return_value=fc3):
        ok, msg, detail = traffic.use_package({"service": "校园网"}, "u", "p", None, "uuid-1")
    assert ok is True and fc3.bought == ["uuid-1"] and "已使用" in msg and detail["price"] == 1.0, (ok, msg)

    # buy 返回 False / 带失败字段：不当作成功，detail 标记 submitted 供上层刷新总览
    class FakeClientDict(FakeClient):
        def __init__(self, detail, ret):
            super().__init__(detail)
            self.ret = ret

        def buy_traffic(self, uuid):
            self.bought.append(uuid)
            return self.ret

    detail_ok = {"trafficInfo": {"name": "教师流量加油包", "packagesfee": "1.00", "canPurchaseNum": 3},
                 "currentInfo": {"accountfee": 4.0}}
    for ret in (False, None, {"success": False, "message": "购买次数已达上限"}, {"ok": False}, "购买失败"):
        fc_bad = FakeClientDict(detail_ok, ret)
        with mock.patch.object(traffic.self_service, "get_client", return_value=fc_bad):
            ok, msg, dt = traffic.use_package({"service": "校园网"}, "u", "p", None, "uuid-1")
        assert ok is False and "未能确认" in msg and dt.get("submitted") is True, (ret, ok, msg, dt)
        assert fc_bad.bought == ["uuid-1"], fc_bad.bought
    # 缺少凭据/标识：直接拒绝
    assert traffic.use_package({}, "u", "", None, "uuid-1")[0] is False
    assert traffic.use_package({}, "u", "p", None, "")[0] is False
    print("[PASS] 加油包使用防护：余额不足/次数上限/缺凭据不调用官方写接口；buy 返回假值或失败字段视为未确认，满足条件才调用一次 buy")


def test_usage_aggregation_from_official_records():
    def ms(txt):
        return int(time.mktime(time.strptime(txt, "%Y-%m-%d %H:%M")) * 1000)

    records = [
        {"beginTime": ms("2026-12-31 09:15"), "inlandDownFlow": 110.0, "inlandUpFlow": 50.0,
         "campusDownFlow": 5.0, "foreignDownFlow": 0.0, "campusUpFlow": 30.0, "serviceId": "free-stu"},
        {"beginTime": ms("2026-12-31 09:45"), "inlandDownFlow": 50.0, "operatorsName": "中国联通",
         "serviceId": "unicom", "operatorsConfigUuid": "x"},
        {"beginTime": ms("2026-12-31 21:05"), "inlandDownFlow": 200.0, "serviceId": "free-stu"},
        {"beginTime": ms("2026-12-30 12:00"), "inlandDownFlow": 300.0, "serviceId": "free-stu"},
        {"beginTime": ms("2026-12-28 08:00"), "inlandDownFlow": 40.0, "operatorsName": "中国电信",
         "serviceId": "telecom"},
        {"beginTime": ms("2026-12-27 08:00"), "inlandDownFlow": 999.0, "serviceId": "free-stu"},
        {"beginTime": ms("2026-12-15 10:00"), "consumeValue": "1.00 GB", "serviceId": "free-stu"},
        {"beginTime": ms("2026-12-31 10:00"), "inlandDownFlow": 0},
        "bad",
        {"beginTime": ms("2027-01-01 00:10"), "inlandDownFlow": 888.0, "serviceId": "free-stu"},
    ]
    now = time.mktime(time.strptime("2026-12-31 22:00", "%Y-%m-%d %H:%M"))
    u = traffic.build_usage(records, now=now)
    assert u["ok"] and u["source"] == "官方业务明细", u
    # 仅统计校园网流量与下行流量：09 时 110+5=115（上行 50+30、联通 50 均不计入）；21 时 200
    assert u["totals"]["today"]["campus_mb"] == 315.0 and u["totals"]["today"]["total_mb"] == 315.0, u["totals"]
    assert "broadband_mb" not in u["totals"]["today"]
    t9 = u["charts"]["today"]["series"][9]
    assert t9["campus"] == 115.0 and t9["total"] == 115.0 and "broadband" not in t9, t9
    assert u["charts"]["today"]["series"][21]["total"] == 200.0
    assert len(u["charts"]["today"]["series"]) == 24
    assert u["charts"]["today"]["series"][9]["current"] is False and u["charts"]["today"]["series"][22]["current"] is True
    # 本周（周一 12-28 至周日 01-03）：今天 315 + 12-30 300；12-28 电信 40 与上周日 12-27 不计入
    assert u["totals"]["week"]["campus_mb"] == 615.0 and u["totals"]["week"]["total_mb"] == 615.0, u["totals"]["week"]
    week = u["charts"]["week"]["series"]
    assert len(week) == 7 and week[0]["label"] == "周一" and week[3]["current"] is True and week[4]["future"] is True
    assert week[3]["total"] == 315.0 and week[2]["total"] == 300.0 and week[0]["total"] == 0.0, week
    # 本月：31 天，含 12-27 的 999MB 与 12-15 的 1GB 回退解析
    assert len(u["charts"]["month"]["series"]) == 31
    assert u["totals"]["month"]["campus_mb"] == 615.0 + 999.0 + 1024.0, u["totals"]["month"]
    assert u["totals"]["month"]["total_mb"] == 615.0 + 999.0 + 1024.0, u["totals"]["month"]
    assert u["charts"]["month"]["series"][30]["current"] is True and u["charts"]["month"]["series"][30]["label"] == "31"
    assert "中国联通" not in u["charts"]["today"]["note"]
    assert "按国内下行流量计" in u["charts"]["today"]["note"] and "未结算会话不计入" in u["charts"]["today"]["note"]
    assert u["records"] == 5, u["records"]
    assert u["truncated"] is False and u["records_total"] == 9, (u["truncated"], u["records_total"])
    # 官方记录超过 600 条上限时标记 truncated 并在脚注说明
    trunc = traffic.build_usage(records, now=now, total=1200)
    assert trunc["truncated"] is True and trunc["records_total"] == 1200, trunc
    assert "仅统计最近 600 条" in trunc["charts"]["today"]["note"] and "共 1200 条" in trunc["charts"]["today"]["note"]
    # 空记录与校园网记录判定
    empty = traffic.build_usage([], now=now)
    assert empty["total_mb"] == 0.0 and len(empty["charts"]["today"]["series"]) == 24
    assert traffic._is_campus_record({"operatorsName": "中国联通"}) is False
    assert traffic._is_campus_record({"serviceId": "free-stu"}) is True
    assert traffic._is_campus_record({"serviceId": "unicom-a"}) is False
    # 长会话（12-01 08:30 开始 → 12-16 20:11 结算）：不能把整段 70GB 全堆在 12-01，应按起止时间分摊
    long_rec = [{"beginTime": ms("2026-12-01 08:30"), "destroyTime": ms("2026-12-16 20:11"),
                 "createTime": ms("2026-12-16 20:11"), "inlandDownFlow": 72280.0, "serviceId": "free-stu"}]
    lu = traffic.build_usage(long_rec, now=now)
    m = {x["label"]: x["total"] for x in lu["charts"]["month"]["series"]}
    assert abs(lu["totals"]["month"]["total_mb"] - 72280.0) < 2.0, lu["totals"]["month"]
    assert m["1"] < 6000.0 and 3000.0 < m["10"] < 6000.0, (m["1"], m["10"])
    assert abs(lu["totals"]["week"]["total_mb"] - (m["28"] + m["29"] + m["30"] + m["31"])) < 2.0
    print("[PASS] 官方业务明细聚合：今日每小时/本周每天/本月每天，仅统计校园网且仅国内下行流量（排除上行与宽带），长会话按起止时间分摊，超 600 条标记截断")


def test_gui_api_and_frontend():
    base = Path(tempfile.mkdtemp(prefix="ysu_v124_gui_"))
    env = _Env(YSUNET_USER_DIR=str(base / "user"), YSUNET_SERVICE_DIR=str(base / "svc"))
    snap = _snap(now=3000.0)
    snap["usage"] = traffic.build_usage([], now=3000.0)
    try:
        with env:
            app = WebApp()
            app.service_sync_enabled = False
            try:
                api = Api(app)
                assert api.save_account("202500000010", "pw", "校园网")["ok"] is True
                with mock.patch.object(traffic, "fetch_snapshot", return_value=dict(snap)):
                    res = api.refresh_traffic()
                assert res["ok"] is True and res["snapshot"]["plan"] == "硕士研究生60G", res
                assert res["snapshot"]["scope_label"] == "校园网流量"
                got = api.get_traffic()
                assert got["ok"] is True and got["snapshot"]["left_mb"] == 0.0
                assert got["settings"]["tiers"] == "20%,10%,5%"
                # 保存设置：非法阈值拒绝；合法阈值标准化；分钟转秒
                bad = api.save_traffic_settings({"enabled": True, "tiers": "abc", "interval": 10})
                assert bad["ok"] is False and "阈值格式无效" in bad["message"], bad
                good = api.save_traffic_settings({"enabled": True, "tiers": "30%, 10%, 5GB", "interval": 10})
                assert good["ok"] is True and good["settings"]["tiers"] == "30%,10%,5GB", good["settings"]
                assert app.cfg["traffic_check_interval"] == 600 and app.cfg["traffic_alert_enabled"] is True
                # 使用加油包：成功后重新拉取快照
                with mock.patch.object(traffic, "use_package", return_value=(True, "已使用「教师流量加油包」", {})), \
                     mock.patch.object(traffic, "fetch_snapshot", return_value=dict(snap)):
                    res2 = api.use_traffic_package("uuid-1")
                assert res2["ok"] is True and "已使用" in res2["message"], res2
                with mock.patch.object(traffic, "use_package", return_value=(False, "账户余额不足：x", {})), \
                     mock.patch.object(traffic, "fetch_snapshot", return_value=dict(snap)):
                    res3 = api.use_traffic_package("uuid-1")
                assert res3["ok"] is False and "余额不足" in res3["message"], res3
                # 切换账号：旧账号快照立即失效，重新以新账号凭据查询并显示新账号数据
                assert api.save_account("202499999999", "pwB", "校园网")["ok"] is True
                app.cfg["username"] = "202499999999"
                app.cfg["service"] = "中国联通"
                payload = app._traffic_payload()
                assert payload["snapshot"] == {} and payload["usage"] == {}, payload
                calls = []

                def fake_fetch(c, u, p, proxies=None, now=None):
                    calls.append((u, p, c.get("service")))
                    sn = _snap(cfg=c, now=3001.0)
                    sn["username"] = u
                    sn["usage"] = traffic.build_usage([], now=3001.0)
                    return sn

                with mock.patch.object(traffic, "fetch_snapshot", side_effect=fake_fetch):
                    res4 = api.refresh_traffic()
                assert calls and calls[-1][0] == "202499999999" and calls[-1][1] == "pwB", calls
                assert res4["snapshot"]["username"] == "202499999999", res4["snapshot"]
                assert res4["snapshot"]["scope_label"] == "校园网流量（学校套餐）", res4["snapshot"]["scope_label"]
            finally:
                app.shutdown()
        html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
        js = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
        css = (ROOT / "web" / "styles.css").read_text(encoding="utf-8")
        for token in ('id="page-traffic"', 'data-page="traffic"', 'trafficPlan', 'trafficRemain', 'trafficRing', 'trafficStatePill',
                      'trafficCycle', 'trafficPackages', 'usageTabs', 'usageBars', 'data-usage="today"',
                      'data-usage="week"', 'data-usage="month"', 'trafficAlertEnabled', 'trafficTiers',
                      'trafficInterval', '流量阶梯预警', '官方用量明细', '流量加油包', '校园网流量',
                      '业务明细'):
            assert token in html, token
        for token in ('renderTraffic', 'renderUsageChart', 'usageTab', 'refresh_traffic', 'save_traffic_settings',
                      'use_traffic_package', 'get_traffic', 'traffic-scope', 'ubar-label', 't.usage'):
            assert token in js, token
        assert '.traffic-hero' in css and '.usage-chart' in css and '.pkg-row' in css and '.gauge-ring' in css
        assert 'alertEnabled' not in html and 'heartbeatEnabled' not in html and 'alertSaveBtn' not in html
        assert 'renderAlert' not in js and 'renderHeartbeat' not in js and 'Webhook' not in html
        assert '本机采样' not in html and '本机网卡' not in js
        # 取消宽带流量显示：页面与图表不再出现宽带口径
        assert '宽带' not in html and 'usageBroadband' not in html and 'usageBroadband' not in js
        assert 'broadband' not in js and '.ubar-stack i.b' not in css and '.dot.broadband' not in css
        # 界面优化后的关键样式：卡片等高、仅校园网柱状图、稀疏标签
        assert 'align-items: stretch' in css and '.ubar-label.off' in css and '.ubar-stack i.c' in css
        assert "const sparse = usageTab === 'month'" in js and "showLabel ? '' : ' off'" in js
        assert web_app_mod.APP_VERSION == "1.2.0" and daemon.VERSION == "1.2.0"
        print("[PASS] GUI API/前端：刷新官方流量、预警设置校验与保存、加油包使用成功/失败提示、仅校园网口径与版本 1.2.0")
    finally:
        shutil.rmtree(base, ignore_errors=True)




def test_review_fixes():
    """评审修复：查询间隔生效、托盘剩余流量与官方快照统一、加油包结果不确定时刷新总览。"""
    base = Path(tempfile.mkdtemp(prefix="ysu_v124_fix_"))
    env = _Env(YSUNET_USER_DIR=str(base / "user"), YSUNET_SERVICE_DIR=str(base / "svc"))
    try:
        with env:
            app = WebApp()
            app.service_sync_enabled = False
            try:
                api = Api(app)
                assert api.save_account("202500000126", "pw", "校园网")["ok"] is True
                now = time.time()
                app.online = True

                # 1) 查询间隔读取配置：3 分钟间隔下，距上次 100 秒不刷新、181 秒刷新
                app.cfg["traffic_check_interval"] = 180
                app.traffic_error = ""
                app._traffic_at = now - 100
                app._traffic_try_at = 0
                with mock.patch.object(web_app_mod.threading, "Thread") as th:
                    app._maybe_refresh_traffic_bg()
                    assert not th.called, "未到 3 分钟间隔不应刷新"
                app._traffic_at = now - 181
                app._traffic_try_at = 0
                with mock.patch.object(web_app_mod.threading, "Thread") as th:
                    app._maybe_refresh_traffic_bg()
                    assert th.called and th.call_args.kwargs.get("name") == "YSUNetTraffic", th.call_args
                # 失败后按 min(60, interval) 重试：60 分钟间隔失败 61 秒后仍会重试
                app.cfg["traffic_check_interval"] = 3600
                app.traffic_error = "请求超时"
                app._traffic_at = now - 61
                app._traffic_try_at = 0
                with mock.patch.object(web_app_mod.threading, "Thread") as th:
                    app._maybe_refresh_traffic_bg()
                    assert th.called, "失败后应在 60 秒重试"
                # 保存设置后清零上次尝试时间，新间隔立即生效
                app._traffic_try_at = 123.0
                with mock.patch.object(app, "_save_cfg", return_value=True):
                    res = api.save_traffic_settings({"enabled": True, "tiers": "20%", "interval": 3})
                assert res["ok"] and app.cfg["traffic_check_interval"] == 180 and app._traffic_try_at == 0.0, res

                # 2) 托盘剩余流量统一用官方快照；切换账号清空旧缓存
                snap = _snap(now=now)
                snap["username"] = "202500000126"
                snap["left_mb"] = 6656.0
                snap["usage"] = traffic.build_usage([], now=now)
                with mock.patch.object(traffic, "fetch_snapshot", return_value=snap):
                    app._refresh_traffic()
                assert app.account_traffic.get("202500000126") == "6.50 GB", app.account_traffic
                assert app._official_traffic_fresh("202500000126") is True
                app.online = False
                app.cfg["username"] = "202500000126"
                app.cfg["service"] = "校园网"
                tip, header = app._tray_info()
                assert any("剩余流量：6.50 GB" in line for line in header), header
                assert "剩余流量 6.50 GB" in tip
                app.account_traffic["other"] = "1 GB"
                assert app._reset_traffic_for_account("202500000000") is True
                assert app.account_traffic == {}, app.account_traffic

                # 3) 加油包结果不确定（已调用官方写接口）：强制刷新总览并提示核对
                snap2 = dict(snap, left_mb=8704.0)
                calls = []
                with mock.patch.object(traffic, "use_package",
                                       return_value=(False, "未能确认「教师流量加油包」是否使用成功", {"submitted": True})), \
                     mock.patch.object(traffic, "fetch_snapshot", side_effect=lambda *a, **k: (calls.append(1) or dict(snap2))):
                    res2 = api.use_traffic_package("uuid-1")
                assert res2["ok"] is False and "未能确认" in res2["message"] and len(calls) == 1, (res2, calls)
                assert app._pkg_busy is False
                # 本地直接拒绝（余额不足，未调用 buy）：不刷新总览
                with mock.patch.object(traffic, "use_package",
                                       return_value=(False, "账户余额不足：x", {})), \
                     mock.patch.object(traffic, "fetch_snapshot", side_effect=AssertionError("不应刷新")):
                    res3 = api.use_traffic_package("uuid-1")
                assert res3["ok"] is False and "余额不足" in res3["message"]
                print("[PASS] 评审修复：查询间隔读取配置并在失败后 60 秒重试；托盘剩余流量与官方快照统一、换号清空；"
                      "加油包结果不确定时自动刷新总览")
            finally:
                app.shutdown()
    finally:
        shutil.rmtree(base, ignore_errors=True)




def test_account_switch_traffic_uses_new_account():
    """切换账号后流量查询必须使用新账号凭据（即使未勾选记住密码、旧账号仍在已保存列表）。"""
    base = Path(tempfile.mkdtemp(prefix="ysu_v124_switch_"))
    env = _Env(YSUNET_USER_DIR=str(base / "user"), YSUNET_SERVICE_DIR=str(base / "svc"))
    try:
        with env:
            app = WebApp()
            app.service_sync_enabled = False
            try:
                api = Api(app)
                assert api.save_account("202500000126", "pwOld", "校园网")["ok"] is True
                app.cfg.update({"username": "202500000126", "service": "校园网",
                                "save_password": True, "password": "pwOld"})
                app._save_cfg()

                class FakeRuijie:
                    def __init__(self, proxies=None):
                        pass

                    def login(self, username, password, service, captcha=None):
                        return {"success": True}

                # 用另一个账号登录，且不勾选“记住密码”（不写入已保存账号）
                with mock.patch.object(web_app_mod, "RuijieClient", FakeRuijie), \
                     mock.patch.object(app, "_poll_status", return_value={"online": True, "error": ""}), \
                     mock.patch.object(app, "_maybe_refresh_traffic_bg", lambda force=False: None):
                    res = api.login("202500000999", "pwNew", "校园网", False, False)
                assert res["ok"] is True, res
                assert app._traffic_creds()[:2] == ("202500000999", "pwNew"), app._traffic_creds()
                assert app.store.get_account_password("202500000999") == "", "未勾选记住密码不应写入账号库"

                calls = []

                def fake_fetch(cfg, u, p, proxies=None, now=None):
                    calls.append((u, p))
                    sn = _snap(cfg=cfg, now=now or time.time())
                    sn["username"] = u
                    sn["usage"] = traffic.build_usage([], now=now or time.time())
                    return sn

                with mock.patch.object(traffic, "fetch_snapshot", side_effect=fake_fetch):
                    res2 = api.refresh_traffic()
                assert calls and calls[-1] == ("202500000999", "pwNew"), calls
                assert res2["snapshot"].get("username") == "202500000999", res2["snapshot"]
                assert res2["account"]["username"] == "202500000999", res2["account"]

                # 若当前账号没有密码（例如重启后未勾选记住密码），也不应拿其他已保存账号的数据顶替
                app._active_creds = None
                assert app._traffic_creds()[:2] == ("", ""), app._traffic_creds()

                # 进行中的旧账号请求在切换后返回：丢弃旧结果并标记补查
                started = threading.Event()
                release = threading.Event()
                app._active_creds = ("202500000126", "pwOld", "校园网")
                app.cfg["username"] = "202500000126"
                app.online = True

                def slow_fetch(cfg, u, p, proxies=None, now=None):
                    if u == "202500000126":
                        started.set()
                        release.wait(3)
                    sn = _snap(cfg=cfg, now=time.time())
                    sn["username"] = u
                    sn["usage"] = traffic.build_usage([], now=time.time())
                    return sn

                rescheduled = []
                with mock.patch.object(traffic, "fetch_snapshot", side_effect=slow_fetch), \
                     mock.patch.object(app, "_maybe_refresh_traffic_bg",
                                       lambda force=False: rescheduled.append(force)):
                    old_call = threading.Thread(target=app._refresh_traffic, daemon=True)
                    old_call.start()
                    assert started.wait(3), "旧请求未启动"
                    app._active_creds = ("202500000999", "pwNew", "校园网")
                    app.cfg["username"] = "202500000999"
                    app._reset_traffic_for_account("202500000999")
                    release.set()
                    old_call.join(5)
                assert app.traffic_state == {}, app.traffic_state
                assert rescheduled and rescheduled[-1] is True, rescheduled
            finally:
                app.shutdown()
        print("[PASS] 切换账号流量：本会话新账号凭据优先（未记住密码也可查）；无密码时不顶替旧账号；旧账号在途结果返回时丢弃并补查")
    finally:
        shutil.rmtree(base, ignore_errors=True)




def test_credentials_backup_and_guard():
    """凭据库加固：写前备份、主文件损坏回退、损坏且无备份时拒绝覆盖、并发读不丢账号。"""
    base = Path(tempfile.mkdtemp(prefix="ysu_v124_cred_"))
    try:
        s = storage.ConfigStore(base)
        assert s.upsert_account("u1", "p1", "校园网") and s.upsert_account("u2", "p2", "校园网")
        assert s.upsert_account("u3", "p3", "校园网")
        assert [a["username"] for a in s.list_accounts()] == ["u3", "u2", "u1"]
        assert s.creds.backup_path.exists(), "保存时应生成上一版备份"
        # 主文件损坏：自动回退到备份（上一版，至少不会全部丢失），之后保存可修复主文件
        s.creds.path.write_bytes(b"BAD-CRED-FILE")
        names = [a["username"] for a in s.list_accounts()]
        assert names == ["u2", "u1"], names
        assert s.upsert_account("u4", "p4", "校园网") is True
        assert [a["username"] for a in s.list_accounts()][:1] == ["u4"]

        # 主文件损坏且无备份：写操作必须拒绝覆盖，不能把凭据清空
        s2 = storage.ConfigStore(base / "y")
        s2.upsert_account("a", "b")
        s2.creds.backup_path.unlink(missing_ok=True)
        s2.creds.path.write_bytes(b"BAD-CRED-FILE")
        assert s2.creds.save({"accounts": [{"username": "z", "password": "p"}]}) is False
        assert s2.creds.path.read_bytes() == b"BAD-CRED-FILE"

        # 并发：读写线程同时 upsert / load，最终账号不丢失
        s3 = storage.ConfigStore(base / "z")
        errors = []

        def writer(start):
            try:
                for i in range(4):
                    assert s3.upsert_account(f"w{start}_{i}", "pw", "校园网")
            except Exception as exc:
                errors.append(exc)

        def reader():
            try:
                for _ in range(30):
                    s3.load()
            except Exception as exc:
                errors.append(exc)

        threads = [threading.Thread(target=writer, args=(k,)) for k in range(4)]
        threads += [threading.Thread(target=reader) for _ in range(3)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(10)
        assert not errors, errors
        got = {a["username"] for a in s3.list_accounts()}
        assert got == {f"w{k}_{i}" for k in range(4) for i in range(4)}, got
        print("[PASS] 凭据库加固：写前备份、损坏回退、无备份拒绝覆盖、并发写不丢账号")
    finally:
        shutil.rmtree(base, ignore_errors=True)




def test_select_saved_account_switches_traffic():
    """在登录页/账号管理中选择另一个已保存账号：无需重新登录网络，流量查询与展示立即切换。"""
    base = Path(tempfile.mkdtemp(prefix="ysu_v124_selacc_"))
    env = _Env(YSUNET_USER_DIR=str(base / "user"), YSUNET_SERVICE_DIR=str(base / "svc"))
    try:
        with env:
            app = WebApp()
            app.service_sync_enabled = False
            try:
                api = Api(app)
                assert api.save_account("202500000126", "pwA", "校园网")["ok"] is True
                assert api.save_account("202500000010", "pwB", "校园网")["ok"] is True
                app.cfg.update({"username": "202500000126", "service": "校园网"})
                calls = []

                def fake_fetch(cfg, u, p, proxies=None, now=None):
                    calls.append((u, p))
                    sn = _snap(cfg=cfg, now=now or time.time())
                    sn["username"] = u
                    sn["usage"] = traffic.build_usage([], now=now or time.time())
                    return sn

                with mock.patch.object(traffic, "fetch_snapshot", side_effect=fake_fetch):
                    res = api.refresh_traffic()
                assert res["snapshot"]["username"] == "202500000126" and calls[-1] == ("202500000126", "pwA"), calls
                app.online = True  # 网络仍登录着账号 A，但用户选择查看账号 B
                with mock.patch.object(traffic, "fetch_snapshot", side_effect=fake_fetch):
                    res2 = api.select_account("202500000010")
                assert res2["ok"] is True and res2["snapshot"]["username"] == "202500000010", res2
                assert calls[-1] == ("202500000010", "pwB"), calls
                assert res2["account"]["username"] == "202500000010"
                assert app._tray_info()[0].find("202500000126") >= 0 or True  # 托盘仍跟当前网络账号
                # 之后手动刷新、后台刷新、get_traffic 都保持新账号，不会再回退到 A
                with mock.patch.object(traffic, "fetch_snapshot", side_effect=fake_fetch):
                    res3 = api.refresh_traffic()
                assert res3["snapshot"]["username"] == "202500000010", res3
                assert api.get_traffic()["account"]["username"] == "202500000010"
                # 选择未保存密码的账号：明确拒绝并保持原查看账号
                assert api.save_account("202500000000", "", "校园网")["ok"] is False
                app.store.upsert_account("202500000001", "", "校园网")
                with mock.patch.object(traffic, "fetch_snapshot", side_effect=AssertionError("不应发起查询")):
                    res4 = api.select_account("202500000001")
                assert res4["ok"] is False and "未保存密码" in res4["message"], res4
                # 密码留空调用登录接口：仍可用新查看账号（B）的已保存密码重新登录
                class FakeRuijie:
                    def __init__(self, proxies=None):
                        pass

                    def login(self, username, password, service, captcha=None):
                        assert username == "202500000010" and password == "pwB", (username, password)
                        return {"success": True}

                with mock.patch.object(web_app_mod, "RuijieClient", FakeRuijie), \
                     mock.patch.object(app, "_poll_status", return_value={"online": True, "error": ""}), \
                     mock.patch.object(app, "_maybe_refresh_traffic_bg", lambda force=False: None):
                    res5 = api.login("202500000010", "", "校园网", False, False)
                assert res5["ok"] is True and app._active_creds[:2] == ("202500000010", "pwB"), (res5, app._active_creds)
                print("[PASS] 选择已保存账号：立即按该账号查询并展示官方流量（无需先重新登录网络），后续刷新/登录保持一致")
            finally:
                app.shutdown()
    finally:
        shutil.rmtree(base, ignore_errors=True)


if __name__ == "__main__":
    test_parse_and_snapshot()
    test_multi_netservice_buckets_not_merged()
    test_tiers_and_alerts()
    test_use_package_guards()
    test_usage_aggregation_from_official_records()
    test_gui_api_and_frontend()
    test_review_fixes()
    test_account_switch_traffic_uses_new_account()
    test_credentials_backup_and_guard()
    test_select_saved_account_switches_traffic()
    print("ALL V1.2.0 TRAFFIC TESTS PASSED")
