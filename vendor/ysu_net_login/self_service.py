"""燕山大学校园网自助服务（https://auth1.ysu.edu.cn/self）只读查询与流量加油包使用客户端。

鉴权方式：通过统一身份认证 CAS-SSO（同 eportal 所用的账号密码，AES-ECB 加密表单）登录，
随后以同一 requests.Session 的会话 Cookie 调用 /sam/api/userself/* 官方接口；不保存密码，
不发起除官方接口外的任何请求。仅在用户明确点击「刷新」或「使用加油包」时调用对应接口。
"""

from __future__ import annotations

import base64
import hashlib
import threading
import time

import requests
from bs4 import BeautifulSoup
from Crypto.Cipher import AES
from Crypto.Util.Padding import pad

BASE = "https://auth1.ysu.edu.cn"
SELF_URL = BASE + "/self/"
DEFAULT_TIMEOUT = (3.05, 10.0)
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0 Safari/537.36")


class SelfServiceError(Exception):
    """自助服务调用失败（含中文原因）。"""


def _aes_ecb(key_b64: str, plaintext: str) -> str:
    key = base64.b64decode(key_b64)
    cipher = AES.new(key, AES.MODE_ECB)
    return base64.b64encode(cipher.encrypt(pad(plaintext.encode("utf-8"), AES.block_size))).decode()


class SelfServiceClient:
    def __init__(self, username: str, password: str, proxies: dict | None = None,
                 timeout=DEFAULT_TIMEOUT):
        self.username = str(username or "").strip()
        self._password = str(password or "")
        self.proxies = proxies or {}
        self.timeout = timeout
        self.session: requests.Session | None = None

    # ---- 登录 ---------------------------------------------------------------
    def login(self) -> None:
        """统一身份认证登录并建立自助服务会话；失败抛出 SelfServiceError。"""
        if not self.username or not self._password:
            raise SelfServiceError("未配置可用的学号或密码，无法查询官方流量数据")
        session = requests.Session()
        session.headers.update({"User-Agent": UA})
        if self.proxies:
            session.proxies.update(self.proxies)
        try:
            resp = session.get(SELF_URL, timeout=self.timeout, allow_redirects=True)
            soup = BeautifulSoup(resp.text, "html.parser")
            croypto_el = soup.find("p", {"id": "login-croypto"})
            flow_el = soup.find("p", {"id": "login-page-flowkey"})
            if not (croypto_el and flow_el):
                # 未跳转到登录页，可能已有会话；直接用接口校验
                self.session = session
                self.api("GET", "/sam/api/userself/package/overview")
                return
            croypto = croypto_el.get_text(strip=True)
            execution = flow_el.get_text(strip=True)
            post_url = resp.url + ("&" if "?" in resp.url else "?") + "accept-language=zh-CN"
            form = {
                "username": self.username,
                "type": "UsernamePassword",
                "_eventId": "submit",
                "geolocation": "",
                "execution": execution,
                "captcha_code": "",
                "croypto": croypto,
                "password": _aes_ecb(croypto, self._password),
                "captcha_payload": _aes_ecb(croypto, ""),
            }
            after = session.post(post_url, data=form, allow_redirects=True, timeout=self.timeout)
            if "/cas-sso/login" in after.url:
                err = BeautifulSoup(after.text, "html.parser").find(id="errorMessage")
                msg = err.get_text(strip=True) if err else "统一身份认证未通过（账号或密码错误，或需要安全验证）"
                raise SelfServiceError(f"自助服务登录失败：{msg}")
            # 已获得 CAS SSO 会话，再访问自助服务入口以完成 OAuth2 授权
            session.get(SELF_URL, timeout=self.timeout, allow_redirects=True)
            self.session = session
            # 用官方总览接口校验会话是否真正可用
            self.api("GET", "/sam/api/userself/package/overview", _retry=False)
        except SelfServiceError:
            raise
        except requests.Timeout:
            raise SelfServiceError("连接校园网自助服务超时，请稍后重试")
        except Exception as exc:
            raise SelfServiceError(f"连接校园网自助服务失败：{type(exc).__name__}")

    # ---- 通用请求 -----------------------------------------------------------
    def api(self, method: str, path: str, data: dict | None = None, _retry: bool = True):
        if self.session is None:
            self.login()
        headers = {
            "clientType": "self",
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "zh-CN,zh;q=0.9",
            "Referer": SELF_URL + "index",
        }
        try:
            kwargs = {"headers": headers, "timeout": self.timeout, "allow_redirects": True}
            if method.upper() == "GET":
                kwargs["params"] = data or None
            else:
                kwargs["json"] = data if data is not None else {}
            resp = self.session.request(method.upper(), BASE + path, **kwargs)
            ctype = str(resp.headers.get("content-type") or "")
            if resp.status_code in (401, 403) or "text/html" in ctype:
                raise SelfServiceError("自助服务会话已失效")
            try:
                obj = resp.json()
            except Exception:
                raise SelfServiceError("自助服务返回了无法解析的内容")
            if not isinstance(obj, dict):
                raise SelfServiceError("自助服务返回格式异常")
            if obj.get("code") != 200:
                msg = str(obj.get("message") or f"错误码 {obj.get('code')}")
                raise SelfServiceError(msg if _retry is False else f"自助服务返回错误：{msg}")
            return obj.get("data")
        except SelfServiceError as exc:
            if _retry:
                try:
                    self.login()
                except SelfServiceError:
                    raise exc
                return self.api(method, path, data, _retry=False)
            raise
        except requests.Timeout:
            raise SelfServiceError("请求校园网自助服务超时")
        except SelfServiceError:
            raise
        except Exception as exc:
            raise SelfServiceError(f"请求校园网自助服务失败：{type(exc).__name__}")

    # ---- 官方接口 -----------------------------------------------------------
    def overview(self) -> dict:
        return self.api("GET", "/sam/api/userself/package/overview") or {}

    def flow(self) -> dict:
        return self.api("GET", "/sam/api/userself/package/flow") or {}

    def card_flow_time(self) -> dict:
        return self.api("POST", "/sam/api/userself/card/flowAndTime", {}) or {}

    def traffic_list(self) -> list:
        data = self.api("GET", "/sam/api/userself/traffic/list")
        return data if isinstance(data, list) else []

    def traffic_detail(self, uuid: str) -> dict:
        return self.api("POST", "/sam/api/userself/traffic/detail",
                        {"flowRefuelPackageUuid": str(uuid)}) or {}

    def buy_traffic(self, uuid: str) -> dict:
        """使用/购买指定流量加油包（官方 traffic/buy 接口，会改变套餐状态且不可撤销）。"""
        return self.api("POST", "/sam/api/userself/traffic/buy",
                        {"flowRefuelPackageUuid": str(uuid)}) or {}

    def finance_records(self, start_ms: int, end_ms: int, page_size: int = 100,
                        max_pages: int = 6, deadline: float | None = None) -> tuple[list[dict], int]:
        """官方「业务明细」中的流量计费记录（按发生时间倒序，自动翻页，最多 max_pages 页）。

        返回 (已取记录, 官方 total)；total 大于已取条数说明记录被截断。
        """
        types = [1, 2, 27, 3, 4, 5, 6]  # 认证设备/网关/国内上下行/国际上下行 流量扣费
        out: list[dict] = []
        total = 0
        page = 1
        while page <= max_pages:
            if deadline is not None and time.time() > deadline:
                if out:
                    break
                raise SelfServiceError("查询官方流量数据超时，请稍后重试")
            data = self.api("POST", "/sam/api/userself/business/finance/records", {
                "chargeType": types, "startTime": int(start_ms), "endTime": int(end_ms),
                "pageIndex": page, "pageSize": int(page_size)}) or {}
            results = data.get("results") or []
            try:
                total = max(total, int(data.get("total") or 0))
            except Exception:
                pass
            if not isinstance(results, list) or not results:
                break
            out.extend(r for r in results if isinstance(r, dict))
            if total <= 0 or len(out) >= total:
                break
            page += 1
        return out, max(total, len(out))


# ---------------------------------------------------------------------------
# 会话缓存：同一账号密码复用已登录会话，避免每次查询都走一次 CAS 登录
# ---------------------------------------------------------------------------
_CLIENTS: dict[tuple, SelfServiceClient] = {}
_LOCK = threading.RLock()


def _cache_key(username: str, password: str, proxies: dict | None) -> tuple:
    digest = hashlib.sha256(str(password or "").encode("utf-8")).hexdigest()[:16]
    return (str(username or "").strip(), digest, tuple(sorted((proxies or {}).items())))


def get_client(username: str, password: str, proxies: dict | None = None,
               force_login: bool = False) -> SelfServiceClient:
    key = _cache_key(username, password, proxies)
    with _LOCK:
        client = _CLIENTS.get(key)
        if client is not None and not force_login:
            return client
        client = SelfServiceClient(username, password, proxies=proxies)
        client.login()
        # 仅保留最近少量账号的会话，避免长期运行后内存占用增长
        _CLIENTS.pop(key, None)
        while len(_CLIENTS) >= 8:
            _CLIENTS.pop(next(iter(_CLIENTS)))
        _CLIENTS[key] = client
        return client
