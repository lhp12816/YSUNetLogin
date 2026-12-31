"""流量用量数据（全部来自官方自助服务）。

- 官方数据（校园网自助服务）：套餐总览、套餐内/外可用流量、计费周期、账户余额、流量加油包；
  仅展示学校校园网流量；多个网络服务分项时不合并计算。
- 用量明细（业务明细）：取官方流量扣费记录按发生时间聚合为今日每小时 / 本周每天 / 本月每天，
  仅统计校园网流量记录（排除带运营商名称的宽带记录）；不进行任何本机网卡采样。
- 阶梯预警：剩余比例（如 20%）或剩余流量（如 5GB）阈值，每档每计费周期提醒一次。
"""

from __future__ import annotations

import calendar
import re
import time
from datetime import datetime, timedelta

from vendor.ysu_net_login import self_service
from vendor.ysu_net_login.self_service import SelfServiceError

WEEKDAY_CN = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]


DEFAULT_TIERS = "20%,10%,5%"
DEFAULT_CHECK_INTERVAL = 600
MIN_CHECK_INTERVAL = 180
MAX_CHECK_INTERVAL = 3600


# ---------------------------------------------------------------------------
# 数值解析与格式化
# ---------------------------------------------------------------------------
def parse_size_mb(text) -> float:
    """把 '60 GB 0.00 MB'、'0.00 MB'、'20 GB' 等官方文本换算为 MB；无法解析返回 0。"""
    s = str(text or "")
    if "/" in s:
        s = s.split("/", 1)[0]
    total = 0.0
    for num, unit in re.findall(r"(\d+(?:\.\d+)?)\s*(TB|GB|MB|KB|B)\b", s, re.I):
        v = float(num)
        u = unit.upper()
        total += v * {"TB": 1024 * 1024, "GB": 1024, "MB": 1, "KB": 1 / 1024, "B": 1 / (1024 * 1024)}[u]
    return total


def fmt_size(mb: float) -> str:
    """MB 数值格式化为易读中文文本。"""
    try:
        mb = float(mb or 0)
    except Exception:
        mb = 0.0
    if mb >= 1024 * 1024:
        return f"{mb / (1024 * 1024):.2f} TB"
    if mb >= 1024:
        gb = mb / 1024
        return f"{gb:.2f} GB" if gb < 10 else f"{gb:.1f} GB"
    return f"{mb:.0f} MB" if mb >= 1 else f"{mb:.2f} MB"


def official_scope(service: str) -> dict:
    """官方自助服务套餐数据的口径：始终是学校校园网套餐，不把它误标成运营商宽带流量。"""
    svc = str(service or "校园网").strip() or "校园网"
    if "校园网" in svc:
        return {"key": "campus", "service": svc, "label": "校园网流量",
                "note": "数据来自校园网自助服务，为账号下所有在线设备共用的校园网套餐流量"}
    return {"key": "campus", "service": svc, "label": "校园网流量（学校套餐）",
            "note": f"当前选择的登录服务为{svc}宽带：运营商宽带流量由运营商单独计费，官方自助服务不提供其用量；"
                    "本卡显示的是学校校园网套餐流量，请勿与宽带流量混算"}


# ---------------------------------------------------------------------------
# 官方数据标准化
# ---------------------------------------------------------------------------
def _bucket_from_items(name: str, items: list) -> list[dict]:
    out = []
    for it in items or []:
        if not isinstance(it, dict):
            continue
        item_name = str(it.get("name") or "国内流量").strip()
        total_mb = parse_size_mb(it.get("totalFreeValueDesc"))
        left_mb = parse_size_mb(it.get("leftFreeValueDesc"))
        if total_mb <= 0 and left_mb <= 0:
            continue
        used_mb = max(0.0, total_mb - left_mb)
        pct = it.get("usingPercentages")
        try:
            pct = float(pct)
        except Exception:
            pct = (used_mb / total_mb * 100.0) if total_mb > 0 else 0.0
        out.append({"name": name or item_name, "item": item_name,
                    "total_mb": round(total_mb, 2), "used_mb": round(used_mb, 2),
                    "left_mb": round(left_mb, 2), "percent": round(max(0.0, min(100.0, pct)), 1)})
    return out


def _parse_buckets(overview: dict, flow: dict, card: dict, scope: dict) -> list[dict]:
    buckets: list[dict] = []
    netservice = flow.get("netserviceDetailDescs")
    if isinstance(netservice, list) and netservice:
        for ent in netservice:
            if not isinstance(ent, dict):
                continue
            svc_name = str(ent.get("netserviceName") or ent.get("netServiceName") or ent.get("name")
                           or ent.get("label") or ent.get("desc") or "网络服务").strip()
            items = ent.get("chargeItems")
            if not items:
                avail = ent.get("availableFreeItems")
                if isinstance(avail, list) and avail and isinstance(avail[0], dict):
                    items = avail[0].get("chargeItems")
            for b in _bucket_from_items(svc_name, items or []):
                buckets.append(b)
    if not buckets:
        avail = flow.get("availableFreeItems")
        items = []
        if isinstance(avail, list) and avail and isinstance(avail[0], dict):
            items = avail[0].get("chargeItems") or []
        buckets = _bucket_from_items(scope["label"], items)
    if not buckets:
        # 回退：解析 usedFreeDesc "国内下行流量:60 GB 0.00 MB /60 GB 0.00 MB"
        used_info = overview.get("usedInfo") or {}
        desc = str(used_info.get("usedFreeDesc") or "")
        m = re.match(r"^\s*([^:：]+)[:：]\s*(.+?)\s*/\s*(.+?)\s*$", desc)
        if m:
            used_mb = parse_size_mb(m.group(2))
            total_mb = parse_size_mb(m.group(3))
            if total_mb <= 0:
                total_mb = used_mb
            left_mb = max(0.0, total_mb - used_mb)
            pct = used_mb / total_mb * 100.0 if total_mb > 0 else 0.0
            buckets = [{"name": scope["label"], "item": m.group(1).strip(),
                        "total_mb": round(total_mb, 2), "used_mb": round(used_mb, 2),
                        "left_mb": round(left_mb, 2), "percent": round(pct, 1)}]
    if not buckets:
        # 回退：card/flowAndTime 只给已用量
        try:
            used_val = float(card.get("flow") or 0)
            unit = str(card.get("flowUnit") or "GB").upper()
            used_mb = used_val * (1024 if unit == "GB" else 1 / 1024 if unit == "MB" else 1)
        except Exception:
            used_mb = 0.0
        if used_mb > 0:
            buckets = [{"name": scope["label"], "item": "国内下行流量",
                        "total_mb": round(used_mb, 2), "used_mb": round(used_mb, 2),
                        "left_mb": 0.0, "percent": 100.0}]
    return buckets


def _parse_packages(items: list, scope: dict) -> list[dict]:
    out = []
    for it in items or []:
        if not isinstance(it, dict):
            continue
        uuid = str(it.get("flowRefuelPackageUuid") or "")
        if not uuid:
            continue
        name = str(it.get("flowRefuelPackageId") or it.get("name") or "流量加油包").strip()
        try:
            flow_size = float(it.get("flowSize") or 0)
        except Exception:
            flow_size = 0.0
        try:
            measurement = int(it.get("measurement") or 2)
        except Exception:
            measurement = 2
        size_mb = flow_size * {1: 1.0, 2: 1024.0, 3: 1024.0 * 1024.0}.get(measurement, 1024.0)
        if size_mb <= 0 and it.get("packageRateByMB"):
            try:
                size_mb = float(it.get("packageRateByMB")) * 1024.0
            except Exception:
                pass
        try:
            fee = float(it.get("packageRate") or 0)
        except Exception:
            fee = 0.0
        try:
            limit = int(it.get("purchaseTimesLimit")) if it.get("purchaseTimesLimit") is not None else -1
        except Exception:
            limit = -1
        out.append({
            "uuid": uuid, "name": name, "size_mb": round(size_mb, 1), "size_text": fmt_size(size_mb),
            "fee": round(fee, 2), "fee_text": f"{fee:.2f} 元",
            "free_text": str(it.get("freeString") or ""),
            "need_payment": str(it.get("needPayment") or "0") not in ("0", "false", "False"),
            "limit": limit, "scope_label": scope["label"],
        })
    return out


def build_snapshot(overview: dict, flow: dict, card: dict, packages: list,
                   cfg: dict, username: str = "", now: float | None = None) -> dict:
    now = time.time() if now is None else float(now)
    cfg = cfg if isinstance(cfg, dict) else {}
    service = str(cfg.get("service") or "校园网")
    scope = official_scope(service)
    overview = overview if isinstance(overview, dict) else {}
    flow = flow if isinstance(flow, dict) else {}
    card = card if isinstance(card, dict) else {}
    policy = overview.get("policyInfo") or {}
    period = overview.get("periodInfo") or {}
    used_info = overview.get("usedInfo") or {}
    acct = overview.get("accountInfo") or {}

    buckets = _parse_buckets(overview, flow, card, scope)
    # 主桶：名字与当前服务匹配的服务项优先，否则取第一项
    primary = buckets[0] if buckets else {"name": scope["label"], "total_mb": 0.0, "used_mb": 0.0,
                                          "left_mb": 0.0, "percent": 0.0}
    for b in buckets:
        if scope["service"] and scope["service"] in str(b.get("name") or ""):
            primary = b
            break

    beyond = []
    for it in used_info.get("availableFlowBeyondPackageList") or []:
        if not isinstance(it, dict):
            continue
        value = str(it.get("value") or "")
        left_mb = parse_size_mb(value)
        total_txt = str(it.get("extra") or "")
        total_mb = parse_size_mb(total_txt) if total_txt else 0.0
        beyond.append({"label": str(it.get("label") or "套餐外流量"),
                       "left_mb": round(left_mb, 2), "total_mb": round(total_mb, 2),
                       "left_text": fmt_size(left_mb), "total_text": fmt_size(total_mb) if total_mb else ""})

    pkg_list = _parse_packages(packages, scope)
    try:
        balance = float(acct.get("currentFee") or 0)
    except Exception:
        balance = 0.0
    for p in pkg_list:
        p["affordable"] = balance + 1e-6 >= float(p.get("fee") or 0)

    total_mb = float(primary.get("total_mb") or 0)
    left_mb = float(primary.get("left_mb") or 0)
    used_mb = float(primary.get("used_mb") or 0)
    used_pct = float(primary.get("percent") or 0)
    left_pct = round(max(0.0, min(100.0, 100.0 - used_pct)), 1) if total_mb > 0 else 0.0

    return {
        "ok": True, "ts": now, "username": username, "service": service,
        "scope_key": scope["key"], "scope_label": scope["label"], "scope_note": scope["note"],
        "plan": str(policy.get("packageName") or "—"),
        "policy": str(policy.get("policyId") or ""),
        "rule": str(policy.get("periodAndTimeOrFlowDetail") or ""),
        "cycle": str(period.get("dateRangeDesc") or "—"),
        "days_left": str(period.get("haveDays") or ""),
        "total_mb": round(total_mb, 2), "used_mb": round(used_mb, 2),
        "left_mb": round(left_mb, 2), "used_percent": round(used_pct, 1), "left_percent": left_pct,
        "buckets": buckets, "beyond": beyond, "packages": pkg_list,
        "balance": round(balance, 2), "balance_text": f"{balance:.2f} 元",
        "source": "官方自助服务",
    }


MAX_USAGE_RECORDS = 600   # 官方业务明细最多翻 6 页 × 100 条
FETCH_DEADLINE_SECONDS = 30.0  # 一次刷新（登录 + 总览 + 明细 + 加油包详情）的总时限


def _check_deadline(deadline: float) -> None:
    if time.time() > deadline:
        raise SelfServiceError("查询官方流量数据超时（超过 30 秒），请稍后重试")


def fetch_snapshot(cfg: dict, username: str, password: str, proxies: dict | None = None,
                   now: float | None = None) -> dict:
    """登录官方自助服务并抓取流量总览与加油包列表；失败抛出 SelfServiceError。"""
    if not username or not password:
        raise SelfServiceError("未保存可用账号或密码，无法查询官方流量数据")
    deadline = time.time() + FETCH_DEADLINE_SECONDS
    client = self_service.get_client(username, password, proxies)
    try:
        overview = client.overview()
        _check_deadline(deadline)
        flow = client.flow()
        _check_deadline(deadline)
        card = client.card_flow_time()
        _check_deadline(deadline)
        packages = client.traffic_list()
    except SelfServiceError:
        # 会话过期：强制重新登录后重试一次
        _check_deadline(deadline)
        client = self_service.get_client(username, password, proxies, force_login=True)
        overview = client.overview()
        _check_deadline(deadline)
        flow = client.flow()
        _check_deadline(deadline)
        card = client.card_flow_time()
        _check_deadline(deadline)
        packages = client.traffic_list()
    snap = build_snapshot(overview, flow, card, packages, cfg, username, now=now)
    # 补充加油包可买次数（官方 detail 接口，失败不影响总览）
    for p in snap.get("packages") or []:
        if time.time() > deadline:
            break
        try:
            detail = client.traffic_detail(p["uuid"])
            info = detail.get("trafficInfo") or {}
            cur = detail.get("currentInfo") or {}
            if info.get("canPurchaseNum") is not None:
                p["can_purchase"] = info.get("canPurchaseNum")
            if cur.get("accountfee") is not None:
                try:
                    bal = float(cur.get("accountfee"))
                    snap["balance"] = round(bal, 2)
                    snap["balance_text"] = f"{bal:.2f} 元"
                except Exception:
                    pass
            if info.get("packagesfee") is not None:
                try:
                    p["fee"] = round(float(info.get("packagesfee")), 2)
                    p["fee_text"] = f"{float(info.get('packagesfee')):.2f} 元"
                except Exception:
                    pass
            p["affordable"] = snap["balance"] + 1e-6 >= float(p.get("fee") or 0)
        except SelfServiceError:
            pass
    # 官方「业务明细」：按小时/天聚合今日、本周、本月校园网流量（不含运营商宽带）
    now_ts = time.time() if now is None else float(now)
    try:
        _check_deadline(deadline)
        dt = datetime.fromtimestamp(now_ts)
        month_start = dt.date().replace(day=1)
        week_start = dt.date() - timedelta(days=dt.date().weekday())
        start_date = min(month_start, week_start)
        start_ms = int(time.mktime((start_date.year, start_date.month, start_date.day,
                                    0, 0, 0, 0, 0, -1)) * 1000)
        records, total = client.finance_records(start_ms, int(now_ts * 1000),
                                                max_pages=MAX_USAGE_RECORDS // 100, deadline=deadline)
        snap["usage"] = build_usage(records, now_ts, total=total)
    except SelfServiceError as exc:
        usage = build_usage([], now_ts)
        usage["error"] = str(exc)
        snap["usage"] = usage
    return snap


def _buy_confirmation(result) -> tuple[bool, str]:
    """判断 traffic/buy 返回是否明确成功：data 为假或带失败字段时一律不当作成功。"""
    if result is False or result is None:
        return False, "官方未确认使用结果"
    if isinstance(result, str):
        text = result.strip()
        if not text or any(k in text for k in ("失败", "不足", "上限", "错误", "异常")):
            return False, text or "官方未确认使用结果"
        return True, ""
    if isinstance(result, (int, float)):
        return bool(result), "" if result else "官方返回失败"
    if isinstance(result, dict):
        for key in ("success", "ok", "result"):
            if key in result and result[key] in (False, 0, "false", "False", "0"):
                return False, str(result.get("message") or result.get("msg") or "官方返回失败")
        status = str(result.get("status") or result.get("state") or "").lower()
        if status in ("fail", "failed", "error"):
            return False, str(result.get("message") or result.get("msg") or "官方返回失败")
        message = str(result.get("message") or result.get("msg") or "")
        if any(k in message for k in ("失败", "不足", "上限", "错误")):
            return False, message
    return True, ""


def use_package(cfg: dict, username: str, password: str, proxies: dict | None,
                uuid: str) -> dict:
    """使用/购买指定流量加油包（官方 traffic/buy，不可撤销）。返回 (ok, message, detail)。"""
    if not uuid:
        return False, "缺少加油包标识", {}
    if not username or not password:
        return False, "未保存可用账号或密码，无法使用加油包", {}
    try:
        client = self_service.get_client(username, password, proxies)
        try:
            detail = client.traffic_detail(uuid)
        except SelfServiceError:
            client = self_service.get_client(username, password, proxies, force_login=True)
            detail = client.traffic_detail(uuid)
        info = detail.get("trafficInfo") or {}
        cur = detail.get("currentInfo") or {}
        try:
            price = float(info.get("packagesfee") or 0)
        except Exception:
            price = 0.0
        try:
            balance = float(cur.get("accountfee") or 0)
        except Exception:
            balance = 0.0
        can_num = info.get("canPurchaseNum")
        try:
            if can_num is not None and int(can_num) == 0:
                return False, "本周期购买次数已达上限，无法继续使用", {}
        except Exception:
            pass
        if price > balance + 1e-6:
            return False, f"账户余额不足：加油包需 {price:.2f} 元，当前余额 {balance:.2f} 元，请先到官方自助服务充值", {}
        result = client.buy_traffic(uuid)
        name = str(info.get("name") or "流量加油包")
        confirmed, reason = _buy_confirmation(result)
        if not confirmed:
            return False, (f"未能确认「{name}」是否使用成功（{reason}）。已自动刷新总览，"
                           "请先核对余额与流量，确认未到账后再重试，以免重复扣费"), {
                "name": name, "price": price, "balance": balance, "submitted": True}
        return True, f"已使用「{name}」，费用 {price:.2f} 元（当前余额 {balance:.2f} 元），流量立即生效、月底清零", {
            "name": name, "price": price, "balance": balance, "submitted": True}
    except SelfServiceError as exc:
        return False, f"使用加油包失败：{exc}", {}
    except Exception as exc:
        return False, f"使用加油包失败：{type(exc).__name__}", {}


# ---------------------------------------------------------------------------
# 官方用量明细（自助服务「业务明细」）：按小时/天聚合校园网流量（不含宽带）
# ---------------------------------------------------------------------------
# 套餐与总览「已用」均按「国内下行流量」计费；明细也只统计下行字段，避免把上行/其它计费项混入
FLOW_FIELDS = ("inlandDownFlow", "foreignDownFlow", "campusDownFlow")


def _record_mb(rec: dict) -> float:
    """单条官方流量记录的计费用量（MB）：只取下行流量字段，回退 totalTraffic / consumeValue。"""
    total = 0.0
    for key in FLOW_FIELDS:
        try:
            total += float(rec.get(key) or 0.0)
        except Exception:
            continue
    if total <= 0:
        try:
            total = float(rec.get("totalTraffic") or 0.0)
        except Exception:
            total = 0.0
    if total <= 0:
        val = str(rec.get("consumeValue") or "")
        if any(u in val.upper() for u in ("MB", "GB", "KB", "TB")):
            total = parse_size_mb(val)
    return max(0.0, total)


def _is_campus_record(rec: dict) -> bool:
    """仅统计校园网流量记录：带运营商名称或非 free* 服务标识的记录属于运营商宽带，不纳入校园网用量。"""
    operator = str(rec.get("operatorsName") or "").strip()
    service = str(rec.get("serviceId") or "").strip()
    if operator:
        return False
    if service and not service.lower().startswith("free"):
        return False
    return True


def _series(key: str, label: str, tip: str, bucket: dict | None,
            current: bool = False, future: bool = False) -> dict:
    b = bucket or {}
    c = float(b.get("campus") or 0.0)
    return {"key": key, "label": label, "tip": tip,
            "campus": round(c, 2), "total": round(c, 2),
            "current": bool(current), "future": bool(future)}


def _tot(campus_mb: float) -> dict:
    c = float(campus_mb or 0.0)
    return {"campus_mb": round(c, 2), "total_mb": round(c, 2)}


def build_usage(records: list, now: float | None = None, total: int | None = None) -> dict:
    """把官方「业务明细」的校园网流量记录聚合为：今日每小时、本周每天、本月每天。

    官方记录的一次计费会话可能跨越多天（beginTime 为会话开始、createTime/destroyTime 为结算时间），
    整段流量若都记在开始时间会造成第一天暴增；因此按会话起止时间把流量分摊到经过的各小时/各天。
    total 为官方返回的记录总数，大于本次取回的 records 条数时标记 truncated。
    """
    now = time.time() if now is None else float(now)
    dt = datetime.fromtimestamp(now)
    today = dt.date()
    week_start = today - timedelta(days=today.weekday())
    month_start = today.replace(day=1)
    last_day = calendar.monthrange(dt.year, dt.month)[1]
    window_start = min(month_start, week_start)
    hours = [0.0 for _ in range(24)]
    days: dict[str, dict] = {}
    kept = 0

    def add_part(d, hour: int, part: float) -> None:
        if part <= 0 or d > today or d < window_start:
            return
        key = d.strftime("%Y-%m-%d")
        bucket = days.setdefault(key, {"campus": 0.0, "hours": {}})
        bucket["campus"] += part
        bucket["hours"][f"{hour:02d}"] = bucket["hours"].get(f"{hour:02d}", 0.0) + part
        if d == today:
            hours[hour] += part

    valid_records = 0
    for rec in records or []:
        if not isinstance(rec, dict):
            continue
        valid_records += 1
        if not _is_campus_record(rec):
            continue
        try:
            start_ms = float(rec.get("beginTime") or rec.get("createTime") or 0)
        except Exception:
            start_ms = 0.0
        if start_ms <= 0:
            continue
        try:
            end_ms = float(rec.get("destroyTime") or rec.get("createTime") or start_ms)
        except Exception:
            end_ms = start_ms
        start_ts = start_ms / 1000.0 if start_ms > 1e11 else start_ms
        end_ts = end_ms / 1000.0 if end_ms > 1e11 else end_ms
        if end_ts <= start_ts:
            end_ts = start_ts + 1.0
        try:
            sdt = datetime.fromtimestamp(start_ts)
            edt = datetime.fromtimestamp(end_ts)
        except Exception:
            continue
        if sdt.date() > today or edt.date() < window_start:
            continue
        mb = _record_mb(rec)
        if mb <= 0:
            continue
        kept += 1
        total_sec = (edt - sdt).total_seconds()
        if edt - sdt > timedelta(days=45):
            # 防御异常超长记录：均摊到窗口内天数上限，避免循环过大
            total_sec = 45 * 86400.0
            edt = sdt + timedelta(days=45)
        cur = sdt
        guard = 0
        while cur < edt and guard < 1200:
            guard += 1
            hour_end = cur.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
            seg_end = min(edt, hour_end)
            part = mb * (seg_end - cur).total_seconds() / total_sec if total_sec > 0 else mb
            add_part(cur.date(), cur.hour, part)
            cur = seg_end

    today_series = []
    for h in range(24):
        today_series.append(_series(f"{h:02d}", f"{h:02d}", f"今日 {h:02d}:00–{h + 1:02d}:00",
                                    {"campus": hours[h]}, current=(h == dt.hour)))
    week_series = []
    for i in range(7):
        d = week_start + timedelta(days=i)
        key = d.strftime("%Y-%m-%d")
        future = d > today
        bucket = None if future else days.get(key)
        week_series.append(_series(key, WEEKDAY_CN[i], f"{key} {WEEKDAY_CN[i]}",
                                   bucket, current=(d == today), future=future))
    month_series = []
    for day in range(1, last_day + 1):
        d = today.replace(day=day)
        key = d.strftime("%Y-%m-%d")
        future = d > today
        bucket = None if future else days.get(key)
        month_series.append(_series(key, str(day), f"{key} {WEEKDAY_CN[d.weekday()]}",
                                    bucket, current=(d == today), future=future))

    def _sum_range(start) -> dict:
        c = 0.0
        d = start
        while d <= today:
            c += float((days.get(d.strftime("%Y-%m-%d")) or {}).get("campus") or 0.0)
            d += timedelta(days=1)
        return _tot(c)

    today_tot = _tot((days.get(today.strftime("%Y-%m-%d")) or {}).get("campus"))
    week_tot = _sum_range(week_start)
    month_tot = _sum_range(month_start)
    source_note = ("官方业务明细的已结算记录（按国内下行流量计，不含上行与运营商宽带，账户级共用）；"
                   "未结算会话不计入，跨天记录按起止时间分摊为估算")
    total_records = max(valid_records, int(total or 0))
    truncated = bool(total is not None and total_records > valid_records)
    if truncated:
        source_note += f"；明细记录较多，仅统计最近 {MAX_USAGE_RECORDS} 条（官方共 {total_records} 条），更早的记录未包含"
    return {
        "ok": True, "source": "官方业务明细", "today": today.isoformat(),
        "campus_mb": today_tot["campus_mb"], "total_mb": today_tot["total_mb"],
        "records": kept, "records_total": total_records, "truncated": truncated, "updated_at": now,
        "totals": {"today": today_tot, "week": week_tot, "month": month_tot},
        "charts": {
            "today": {"range": f"{today.isoformat()} · 每小时", "note": source_note, "series": today_series},
            "week": {"range": f"本周 {week_start.strftime('%m/%d')} – {(week_start + timedelta(days=6)).strftime('%m/%d')} · 每天",
                     "note": source_note, "series": week_series},
            "month": {"range": f"{dt.year} 年 {dt.month} 月 · 每天", "note": source_note, "series": month_series},
        },
    }


# ---------------------------------------------------------------------------
# 阶梯预警
# ---------------------------------------------------------------------------
def parse_tiers(text: str) -> list[dict]:
    """解析阈值文本，如 '20%,10%,5%' 或 '10GB,5GB,1GB'；支持混合。"""
    out = []
    for tok in re.split(r"[,，;；\s]+", str(text or "")):
        tok = tok.strip()
        if not tok:
            continue
        m = re.match(r"^(\d+(?:\.\d+)?)\s*(%|GB|MB)$", tok, re.I)
        if not m:
            continue
        val = float(m.group(1))
        unit = m.group(2).upper()
        if unit == "%":
            if 0 < val <= 100:
                out.append({"raw": f"{val:g}%", "kind": "percent", "value": val})
        else:
            mb = val * (1024 if unit == "GB" else 1)
            if mb > 0:
                out.append({"raw": f"{val:g}{unit}", "kind": "abs", "value": val, "mb": mb})
    return out


def alert_text(snapshot: dict, tier: dict, now: float | None = None) -> tuple[str, str]:
    ts = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now or time.time()))
    import socket
    host = socket.gethostname()
    title = f"燕山大学校园网流量预警 · {snapshot.get('scope_label') or '校园网'} · {host}"
    lines = [
        f"主机：{host}",
        f"账号：{snapshot.get('username') or '—'}（{snapshot.get('service') or '校园网'}）",
        f"触发阈值：剩余流量 {tier.get('raw')}",
        f"当前剩余：{fmt_size(snapshot.get('left_mb'))} / 总计 {fmt_size(snapshot.get('total_mb'))}"
        f"（已用 {snapshot.get('used_percent')}%，剩余 {snapshot.get('left_percent')}%）",
        f"套餐：{snapshot.get('plan') or '—'}（{snapshot.get('cycle') or '—'}）",
        f"账户余额：{snapshot.get('balance_text') or '—'}",
        "说明：流量为账户级（全部在线设备共用）；如已用完可在「流量用量」页查看可用加油包。",
        f"时间：{ts}",
    ]
    return title, "\n".join(lines)


def check_tiers(cfg: dict, snapshot: dict, state: dict, now: float | None = None) -> tuple[list[dict], dict]:
    """检查阶梯阈值，返回 (新触发告警列表, 新状态)。每档每周期只触发一次。"""
    now = time.time() if now is None else float(now)
    tiers = parse_tiers(cfg.get("traffic_alert_tiers") or DEFAULT_TIERS)
    state = dict(state or {})
    if not tiers or not snapshot.get("ok"):
        return [], state
    cycle_key = f"{snapshot.get('policy') or snapshot.get('plan')}|{snapshot.get('cycle')}|" \
                f"{snapshot.get('username') or ''}|{snapshot.get('scope_key') or ''}"
    if state.get("cycle") != cycle_key:
        state = {"cycle": cycle_key, "alerted": {}}
    alerted = dict(state.get("alerted") or {})
    # 剩余流量回升（新周期重置/加油包生效）时清除绝对阈值提醒标记，必要时可再次预警
    left_mb = float(snapshot.get("left_mb") or 0)
    left_pct = float(snapshot.get("left_percent") or 0)
    for t in tiers:
        mark = alerted.get(t["raw"])
        if not mark:
            continue
        recovered = (t["kind"] == "percent" and left_pct > t["value"] + 0.5) or \
                    (t["kind"] == "abs" and left_mb > t["mb"] * 1.05)
        if recovered:
            alerted.pop(t["raw"], None)
    hits = []
    if snapshot.get("total_mb", 0) <= 0:
        return [], {"cycle": cycle_key, "alerted": alerted}
    for t in tiers:
        if t["raw"] in alerted:
            continue
        hit = (left_pct <= t["value"]) if t["kind"] == "percent" else (left_mb <= t["mb"])
        if hit:
            hits.append(t)
    fired = []
    if hits:
        # 同一轮跨过多个档位时只提醒一条（按“剩余比例”折算后最严格的一档），其余档位一并标记为已提醒
        total_mb = float(snapshot.get("total_mb") or 0)

        def _remaining_ratio(t: dict) -> float:
            if t["kind"] == "percent":
                return t["value"] / 100.0
            return (t.get("mb", 0.0) / total_mb) if total_mb > 0 else 1.0

        worst = min(hits, key=_remaining_ratio)
        title, content = alert_text(snapshot, worst, now)
        fired.append({"tier": worst["raw"], "tiers": [t["raw"] for t in hits],
                      "title": title, "content": content})
        for t in hits:
            alerted[t["raw"]] = now
    state = {"cycle": cycle_key, "alerted": alerted, "checked_at": now}
    return fired, state
