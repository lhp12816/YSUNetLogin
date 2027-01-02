"""网络链路、三态 HTTP 探针与无线状态读取。

- 链路状态：ctypes 调用 Windows IP Helper API（GetIpForwardTable / GetIpAddrTable / GetIfEntry），
  不解析本地化的命令行文本。
- 三态判定：NO_LINK / UNAUTHENTICATED / AUTHENTICATED（另有 UNKNOWN 兜底），不依赖 ICMP；
  手动跟踪 HTTP 重定向链，以 auth1.ysu.edu.cn 作为门户判断依据。
- 当前 WiFi：WLAN API（受限时自动回退到 Get-NetConnectionProfile 与 netsh），不绑定 SSID。
"""

from __future__ import annotations

import ctypes
import json
import os
import re
import subprocess
import sys
import time
from ctypes import wintypes
from urllib.parse import urljoin, urlparse

import requests

PORTAL_HOST = "auth1.ysu.edu.cn"
PORTAL_URL = "https://auth1.ysu.edu.cn/"
PROBE_TARGETS = [
    ("http://connect.rom.miui.com/generate_204", "204", ""),
    ("http://www.msftconnecttest.com/connecttest.txt", "200", "Microsoft Connect Test"),
    ("http://captive.apple.com/hotspot-detect.html", "200", "Success"),
]
_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0
_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36"


def _decode_console(data: bytes) -> str:
    if not data:
        return ""
    utf8_hits = 0
    for i in range(len(data) - 2):
        b0, b1, b2 = data[i], data[i + 1], data[i + 2]
        if 0xE4 <= b0 <= 0xE9 and 0x80 <= b1 <= 0xBF and 0x80 <= b2 <= 0xBF:
            utf8_hits += 1
    if utf8_hits:
        try:
            return data.decode("utf-8")
        except Exception:
            pass
    try:
        return data.decode("gbk")
    except Exception:
        return data.decode("utf-8", "ignore")


# ---------------------------------------------------------------------------
# 链路状态
# ---------------------------------------------------------------------------
class _MIB_IFROW(ctypes.Structure):
    _fields_ = [
        ("wszName", wintypes.WCHAR * 256), ("dwIndex", wintypes.DWORD), ("dwType", wintypes.DWORD),
        ("dwMtu", wintypes.DWORD), ("dwSpeed", wintypes.DWORD), ("dwPhysAddrLen", wintypes.DWORD),
        ("bPhysAddr", ctypes.c_ubyte * 8), ("dwAdminStatus", wintypes.DWORD),
        ("dwOperStatus", wintypes.DWORD), ("dwLastChange", wintypes.DWORD),
        ("dwInOctets", wintypes.DWORD), ("dwInUcastPkts", wintypes.DWORD),
        ("dwInNUcastPkts", wintypes.DWORD), ("dwInDiscards", wintypes.DWORD),
        ("dwInErrors", wintypes.DWORD), ("dwInUnknownProtos", wintypes.DWORD),
        ("dwOutOctets", wintypes.DWORD), ("dwOutUcastPkts", wintypes.DWORD),
        ("dwOutNUcastPkts", wintypes.DWORD), ("dwOutDiscards", wintypes.DWORD),
        ("dwOutErrors", wintypes.DWORD), ("dwOutQLen", wintypes.DWORD),
        ("dwDescrLen", wintypes.DWORD), ("bDescr", ctypes.c_ubyte * 256),
    ]


class _MIB_IPADDRROW(ctypes.Structure):
    _fields_ = [
        ("dwAddr", wintypes.DWORD), ("dwIndex", wintypes.DWORD), ("dwMask", wintypes.DWORD),
        ("dwBCastAddr", wintypes.DWORD), ("dwReasmSize", wintypes.DWORD),
        ("unused1", wintypes.USHORT), ("unused2", wintypes.USHORT),
    ]


class _MIB_IPADDRTABLE(ctypes.Structure):
    _fields_ = [("dwNumEntries", wintypes.DWORD), ("table", _MIB_IPADDRROW * 1)]


class _MIB_IPFORWARDROW(ctypes.Structure):
    _fields_ = [
        ("dwForwardDest", wintypes.DWORD), ("dwForwardMask", wintypes.DWORD),
        ("dwForwardPolicy", wintypes.DWORD), ("dwForwardNextHop", wintypes.DWORD),
        ("dwForwardIfIndex", wintypes.DWORD), ("dwForwardType", wintypes.DWORD),
        ("dwForwardProto", wintypes.DWORD), ("dwForwardAge", wintypes.DWORD),
        ("dwForwardNextHopAS", wintypes.DWORD), ("dwForwardMetric1", wintypes.DWORD),
        ("dwForwardMetric2", wintypes.DWORD), ("dwForwardMetric3", wintypes.DWORD),
        ("dwForwardMetric4", wintypes.DWORD), ("dwForwardMetric5", wintypes.DWORD),
    ]


class _MIB_IPFORWARDTABLE(ctypes.Structure):
    _fields_ = [("dwNumEntries", wintypes.DWORD), ("table", _MIB_IPFORWARDROW * 1)]


def _ip_to_str(addr: int) -> str:
    return ".".join(str((addr >> shift) & 0xFF) for shift in (0, 8, 16, 24))


def _is_usable_ip(ip: str) -> bool:
    return bool(ip) and not ip.startswith("0.") and not ip.startswith("169.254.") and ip != "127.0.0.1"


_VIRTUAL_IF_KEYWORDS = (
    "hyper-v", "vethernet", "virtual", "vmware", "virtualbox", "tap-win", "tap-", "tunnel", "wintun",
    "wireguard", "tailscale", "zerotier", "openvpn", "vpn", "loopback", "bluetooth", "npcap",
    "pseudo", "wsl", "docker", "clash", "mihomo", "sing-box",
)


def _is_physical_ethernet(descr: str, is_wifi: bool) -> bool:
    if is_wifi:
        return False
    low = (descr or "").lower()
    return not any(k in low for k in _VIRTUAL_IF_KEYWORDS)


class _SOCKADDR_IN(ctypes.Structure):
    _fields_ = [("sin_family", wintypes.USHORT), ("sin_port", wintypes.USHORT),
                ("sin_addr", ctypes.c_ubyte * 4), ("sin_zero", ctypes.c_ubyte * 8)]


def link_state() -> dict:
    """返回当前网络链路快照：以 Windows 实际选路接口为出口，有线仅统计物理以太网。"""
    info: dict = {
        "link_ok": False, "wired_ok": False, "wifi_ok": False, "egress": "none", "iface_kind": "none",
        "if_index": 0, "alias": "", "ip": "", "gateway": "", "is_wifi": False,
        "default_route": None, "wifi_ip": "", "wired_ip": "", "interfaces": [],
    }
    if sys.platform != "win32":
        return info
    try:
        iphlpapi = ctypes.windll.iphlpapi
        ips: dict[int, str] = {}
        size = wintypes.DWORD(0)
        iphlpapi.GetIpAddrTable(None, ctypes.byref(size), False)
        if size.value:
            buf = ctypes.create_string_buffer(size.value + 64)
            if iphlpapi.GetIpAddrTable(buf, ctypes.byref(size), False) == 0:
                table = ctypes.cast(buf, ctypes.POINTER(_MIB_IPADDRTABLE)).contents
                rows = ctypes.cast(ctypes.addressof(table.table),
                                   ctypes.POINTER(_MIB_IPADDRROW * table.dwNumEntries)).contents
                for row in rows:
                    ip = _ip_to_str(row.dwAddr)
                    if _is_usable_ip(ip):
                        ips[int(row.dwIndex)] = ip
        fsize = wintypes.DWORD(0)
        iphlpapi.GetIpForwardTable(None, ctypes.byref(fsize), False)
        routes: list[tuple[int, int, int]] = []  # (metric, ifIndex, nextHop)
        if fsize.value:
            buf = ctypes.create_string_buffer(fsize.value + 64)
            if iphlpapi.GetIpForwardTable(buf, ctypes.byref(fsize), False) == 0:
                table = ctypes.cast(buf, ctypes.POINTER(_MIB_IPFORWARDTABLE)).contents
                rows = ctypes.cast(ctypes.addressof(table.table),
                                   ctypes.POINTER(_MIB_IPFORWARDROW * table.dwNumEntries)).contents
                for row in rows:
                    if int(row.dwForwardDest) == 0 and int(row.dwForwardMask) == 0 and int(row.dwForwardNextHop) != 0:
                        routes.append((int(row.dwForwardMetric1), int(row.dwForwardIfIndex), int(row.dwForwardNextHop)))
        routes.sort()
        # 询问 IP Helper：Windows 去往外部地址时实际会选择哪个接口（会综合接口 metric / 策略路由）
        best_idx = 0
        try:
            dest = _SOCKADDR_IN()
            dest.sin_family = 2  # AF_INET
            dest.sin_port = 0
            dest.sin_addr[:] = (1, 1, 1, 1)
            best = wintypes.DWORD(0)
            if iphlpapi.GetBestInterfaceEx(ctypes.byref(dest), ctypes.byref(best)) == 0 and int(best.value) > 0:
                best_idx = int(best.value)
        except Exception:
            best_idx = 0
        iface_cache: dict[int, _MIB_IFROW] = {}
        for _m, idx, _hop in routes:
            if idx not in iface_cache:
                row = _MIB_IFROW()
                row.dwIndex = idx
                if iphlpapi.GetIfEntry(ctypes.byref(row)) == 0:
                    iface_cache[idx] = row
        # 若最佳接口未出现在默认路由表（少见），退回到按 metric 排序的第一条
        if best_idx and not any(idx == best_idx for _m, idx, _hop in routes):
            best_idx = 0
        for idx, ip in ips.items():
            row = iface_cache.get(idx)
            if row is None:
                row = _MIB_IFROW()
                row.dwIndex = idx
                if iphlpapi.GetIfEntry(ctypes.byref(row)) != 0:
                    row = None
            if row is None:
                continue
            descr = bytes(row.bDescr[:min(int(row.dwDescrLen), 256)]).decode("mbcs", "ignore").strip("\x00 ")
            is_wifi = int(row.dwType) == 71
            is_phys_eth = _is_physical_ethernet(descr, is_wifi)
            has_route = any(r_idx == idx for _m, r_idx, _h in routes)
            oper_up = int(row.dwOperStatus) in (1, 5)
            entry = {"index": idx, "ip": ip, "oper_up": oper_up, "is_wifi": is_wifi,
                     "is_physical_ethernet": is_phys_eth, "descr": descr, "has_default": has_route}
            info["interfaces"].append(entry)
            if oper_up and has_route:
                if is_wifi:
                    info["wifi_ok"] = True
                    info["wifi_ip"] = info["wifi_ip"] or ip
                elif is_phys_eth:
                    info["wired_ok"] = True
                    info["wired_ip"] = info["wired_ip"] or ip
        if routes:
            chosen = next((r for r in routes if best_idx and r[1] == best_idx), None)
            # 如果系统最佳接口没有默认路由条目（例如部分 VPN TUN），仍取排序第一条用于展示，但不会算作物理有线
            metric, idx, hop = chosen or routes[0]
            row = iface_cache.get(idx)
            ip = ips.get(idx, "")
            info["default_route"] = {"if_index": idx, "gateway": _ip_to_str(hop), "metric": metric, "ip": ip}
            if row is not None:
                descr = bytes(row.bDescr[:min(int(row.dwDescrLen), 256)]).decode("mbcs", "ignore").strip("\x00 ")
                is_wifi = int(row.dwType) == 71
                if int(row.dwOperStatus) in (1, 5) and _is_usable_ip(ip):
                    info["link_ok"] = True
                    info["if_index"] = idx
                    info["ip"] = ip
                    info["gateway"] = _ip_to_str(hop)
                    info["is_wifi"] = is_wifi
                    info["alias"] = descr
                    if is_wifi:
                        info["egress"] = "wifi"
                        info["iface_kind"] = "wifi"
                    elif _is_physical_ethernet(descr, is_wifi):
                        info["egress"] = "ethernet"
                        info["iface_kind"] = "ethernet"
                    else:
                        info["egress"] = "other"
                        info["iface_kind"] = "other"
    except Exception:
        pass
    return info


# ---------------------------------------------------------------------------
# 三态探针
# ---------------------------------------------------------------------------
def _host_is_portal(host: str | None) -> bool:
    h = (host or "").lower().strip(".")
    return h == PORTAL_HOST or h.endswith("." + PORTAL_HOST)


def _probe_once(session: requests.Session, url: str, mode: str, expect: str, timeout: float) -> dict:
    hops: list[dict] = []
    cur = url
    visited = set()
    last_err = ""
    deadline = time.monotonic() + max(timeout * 2.5, timeout + 2.0)
    for _ in range(5):
        if cur in visited:
            break
        visited.add(cur)
        remaining = deadline - time.monotonic()
        if remaining <= 0.2:
            return {"url": url, "state": "unknown", "error": "probe budget exceeded", "hops": hops}
        try:
            resp = session.get(cur, timeout=(min(2.5, remaining), min(timeout, remaining)), allow_redirects=False)
        except Exception as exc:
            last_err = f"{type(exc).__name__}: {exc}"
            return {"url": url, "state": "unknown", "error": last_err[:160], "hops": hops}
        hops.append({"url": cur, "status": resp.status_code, "ms": int(resp.elapsed.total_seconds() * 1000)})
        loc = resp.headers.get("Location") or ""
        cur_host = (urlparse(cur).hostname or "").lower()
        if resp.status_code in (301, 302, 303, 307, 308) and loc:
            nxt = urljoin(cur, loc)
            nxt_host = (urlparse(nxt).hostname or "").lower()
            if _host_is_portal(nxt_host) or _host_is_portal(cur_host):
                return {"url": url, "state": "unauthenticated", "portal_url": nxt, "hops": hops}
            cur = nxt
            continue
        if _host_is_portal(cur_host):
            return {"url": url, "state": "unauthenticated", "portal_url": cur, "hops": hops}
        if mode == "204" and resp.status_code == 204:
            return {"url": url, "state": "authenticated", "final_url": cur, "hops": hops}
        if mode == "200" and resp.status_code == 200 and (not expect or expect in (resp.text or "")):
            return {"url": url, "state": "authenticated", "final_url": cur, "hops": hops}
        text = (resp.text or "")[:4000] if resp.status_code == 200 else ""
        if any(k in text for k in ("login-croypto", "cas-sso", PORTAL_HOST, "portal-main")):
            return {"url": url, "state": "unauthenticated", "portal_url": cur, "hops": hops}
        return {"url": url, "state": "unknown", "hops": hops, "status": resp.status_code}
    return {"url": url, "state": "unknown", "hops": hops, "error": last_err[:160] or "redirect loop"}


def _probe_task(target: tuple[str, str, str], timeout: float) -> dict:
    """在独立线程内使用独立 Session 执行单个探针（禁用系统代理）。"""
    url, mode, expect = target
    session = requests.Session()
    session.trust_env = False
    session.headers.update({"User-Agent": _UA, "Cache-Control": "no-cache"})
    return _probe_once(session, url, mode, expect, timeout)


def probe_state(timeout: float = 3.0) -> dict:
    """并发三态探测（3 个外部探针多数表决 + 门户探针仅作入口识别）。

    state ∈ {no_link, unauthenticated, authenticated, unknown}
    """
    from concurrent.futures import ThreadPoolExecutor, wait

    link = link_state()
    if not link.get("link_ok"):
        if not link.get("interfaces") and not link.get("default_route"):
            detail = "未检测到可用的网络连接"
        elif link.get("default_route") is None:
            detail = "没有找到网络出口"
        else:
            detail = "网络尚未就绪，或没有获取到 IP 地址"
        return {"state": "no_link", "link": link, "probes": [], "portal_url": "", "detail": detail,
                "ts": time.time()}
    timeout = max(1.0, min(3.0, float(timeout)))
    targets = list(PROBE_TARGETS) + [(PORTAL_URL, "200", "")]
    executor = ThreadPoolExecutor(max_workers=4)
    try:
        futures = [executor.submit(_probe_task, t, timeout) for t in targets]
        wait(futures, timeout=8.5)
        results = []
        for i, fut in enumerate(futures):
            if fut.done():
                try:
                    results.append(fut.result())
                except Exception as exc:
                    results.append({"url": targets[i][0], "state": "unknown", "error": type(exc).__name__, "hops": []})
            else:
                results.append({"url": targets[i][0], "state": "unknown", "error": "timeout", "hops": []})
    finally:
        executor.shutdown(wait=False)
    ext_probes = results[:3]
    portal_probe = results[3]
    probes = ext_probes + [portal_probe]
    auth = [p for p in ext_probes if p.get("state") == "authenticated"]
    unauth = [p for p in ext_probes if p.get("state") == "unauthenticated"]
    if len(auth) >= 2:
        return {"state": "authenticated", "link": link, "probes": probes, "portal_url": "",
                "detail": f"多数检测通过（{len(auth)}/3）：已联网", "ts": time.time()}
    if len(unauth) >= 2:
        portal_url = next((p.get("portal_url") for p in unauth if p.get("portal_url")), "")
        if not portal_url or not _host_is_portal(urlparse(portal_url).hostname):
            portal_url = portal_probe.get("portal_url") or portal_url
        return {"state": "unauthenticated", "link": link, "probes": probes, "portal_url": portal_url,
                "detail": f"检测到需要登录校园网（{len(unauth)}/3）", "ts": time.time()}
    errs = [p.get("error") or ("HTTP %s" % p.get("status")) for p in ext_probes if p.get("error") or p.get("status")]
    detail = f"网络检测结果不一致（正常 {len(auth)}/3，需要登录 {len(unauth)}/3）" + (f"：{errs[0][:80]}" if errs else "")
    return {"state": "unknown", "link": link, "probes": probes, "portal_url": "", "detail": detail,
            "ts": time.time()}


# ---------------------------------------------------------------------------
# 当前 WiFi 读取（不依赖管理员权限的优先路径 + 回退）
# ---------------------------------------------------------------------------
def _current_wifi_wlanapi() -> str:
    if sys.platform != "win32":
        return ""
    try:
        wlanapi = ctypes.windll.wlanapi

        class _GUID(ctypes.Structure):
            _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD), ("Data3", wintypes.WORD),
                        ("Data4", ctypes.c_ubyte * 8)]

        class _IFACE(ctypes.Structure):
            _fields_ = [("InterfaceGuid", _GUID), ("strInterfaceDescription", wintypes.WCHAR * 256),
                        ("strInterfaceState", wintypes.DWORD)]

        class _IFACE_LIST(ctypes.Structure):
            _fields_ = [("dwNumberOfItems", wintypes.DWORD), ("dwIndex", wintypes.DWORD),
                        ("InterfaceInfo", _IFACE * 8)]

        handle = wintypes.HANDLE()
        neg = wintypes.DWORD()
        if wlanapi.WlanOpenHandle(2, None, ctypes.byref(neg), ctypes.byref(handle)) != 0:
            return ""
        try:
            plist = ctypes.POINTER(_IFACE_LIST)()
            if wlanapi.WlanEnumInterfaces(handle, None, ctypes.byref(plist)) != 0:
                return ""
            lst = plist.contents
            for i in range(lst.dwNumberOfItems):
                info = lst.InterfaceInfo[i]
                if int(info.strInterfaceState) != 1:  # wlan_interface_state_connected
                    continue
                data = ctypes.c_void_p()
                size = wintypes.DWORD()
                opcode = wintypes.DWORD()
                # wlan_intf_opcode_current_connection = 7
                rc = wlanapi.WlanQueryInterface(handle, ctypes.byref(info.InterfaceGuid), 7, None,
                                                ctypes.byref(size), ctypes.byref(data), ctypes.byref(opcode))
                if rc == 0 and data.value and size.value >= 556:
                    try:
                        raw = ctypes.string_at(data.value, size.value)
                        state = int.from_bytes(raw[0:4], "little")
                        if state == 1:
                            ssid_len = int.from_bytes(raw[520:524], "little")
                            ssid = raw[524:524 + min(ssid_len, 32)].decode("utf-8", "ignore")
                            if ssid:
                                return ssid
                    finally:
                        try:
                            wlanapi.WlanFreeMemory(data)
                        except Exception:
                            pass
        finally:
            try:
                wlanapi.WlanCloseHandle(handle, None)
            except Exception:
                pass
    except Exception:
        return ""
    return ""


def _net_connection_profiles() -> list[dict]:
    """读取 Get-NetConnectionProfile（普通用户可用；返回 InterfaceAlias/Name）。"""
    if sys.platform != "win32":
        return []
    script = ("[Console]::OutputEncoding=[System.Text.Encoding]::UTF8;"
              "Get-NetConnectionProfile | Select-Object InterfaceAlias,Name,InterfaceIndex | ConvertTo-Json -Compress")
    ps = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "WindowsPowerShell", "v1.0", "powershell.exe")
    if not os.path.exists(ps):
        ps = "powershell"
    try:
        res = subprocess.run(
            [ps, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", script],
            capture_output=True, timeout=8, creationflags=_NO_WINDOW,
        )
        text = _decode_console(res.stdout or b"").strip()
        data = json.loads(text) if text else []
        if isinstance(data, dict):
            data = [data]
        return [d for d in data if isinstance(d, dict)]
    except Exception:
        return []


def current_wifi_ssid(saved_profiles: list[str] | None = None) -> str:
    """读取当前已连接的 WiFi SSID；不是 WiFi 或读取失败返回空串。"""
    ssid = _current_wifi_wlanapi()
    if ssid:
        return ssid
    saved = {p.lower() for p in (saved_profiles or [])}
    wifi_alias_words = ("wlan", "wi-fi", "wifi", "无线")
    for prof in _net_connection_profiles():
        name = str(prof.get("Name") or "").strip()
        if not name:
            continue
        alias = str(prof.get("InterfaceAlias") or "").lower()
        if any(w in alias for w in wifi_alias_words) or (saved and name.lower() in saved):
            return name
    # netsh 回退（可能受位置权限/管理员限制）
    try:
        res = subprocess.run(["netsh", "wlan", "show", "interfaces"], capture_output=True, timeout=6,
                             creationflags=_NO_WINDOW)
        text = _decode_console(res.stdout or b"")
        connected = False
        for line in text.splitlines():
            low = line.lower()
            if "状态" in line or "state" in low:
                if ("已连接" in line or "connected" in low) and "disconnected" not in low:
                    connected = True
                elif "已断开" in line or "disconnected" in low:
                    connected = False
        if connected:
            for line in text.splitlines():
                m = re.match(r"^\s*SSID\s*:\s*(.+?)\s*$", line, re.IGNORECASE)
                if m and not line.strip().lower().startswith("bssid"):
                    return m.group(1)
    except Exception:
        pass
    return ""


def wifi_interface_alias(saved_profiles: list[str] | None = None) -> str:
    """返回当前无线网卡的连接名（如 WLAN），供 ipconfig /renew 按接口续租；读取失败返回空串。"""
    saved = {p.lower() for p in (saved_profiles or [])}
    wifi_alias_words = ("wlan", "wi-fi", "wifi", "无线")
    try:
        profiles = _net_connection_profiles()
    except Exception:
        return ""
    for prof in profiles:
        alias = str(prof.get("InterfaceAlias") or "").strip()
        name = str(prof.get("Name") or "").strip().lower()
        if alias and (any(w in alias.lower() for w in wifi_alias_words) or (saved and name in saved)):
            return alias
    return ""

