import requests
import time
import base64
import json
from urllib.parse import urlparse, parse_qs
from requests.adapters import HTTPAdapter
from Crypto.Cipher import AES
from Crypto.Util.Padding import pad
from bs4 import BeautifulSoup

DEFAULT_TIMEOUT = (3.05, 8.0)  # (连接超时, 读取超时) 秒，防止门户挂起时无限阻塞


class _DefaultTimeoutAdapter(HTTPAdapter):
    """给所有未显式指定 timeout 的请求补上默认超时，避免守护进程被挂起的门户卡死。"""

    def __init__(self, timeout=DEFAULT_TIMEOUT, **kwargs):
        self._default_timeout = timeout
        super().__init__(**kwargs)

    def send(self, request, **kwargs):
        if kwargs.get("timeout") is None:
            kwargs["timeout"] = self._default_timeout
        return super().send(request, **kwargs)


class RuijieClient:
    """燕山大学锐捷V2网络认证客户端"""

    def __init__(self, verbose=False, timeout=DEFAULT_TIMEOUT):
        """
        初始化锐捷客户端

        Args:
            verbose: 是否输出详细日志
            timeout: 默认 (连接, 读取) 超时；所有未显式指定 timeout 的请求都会使用它
        """
        self.client = requests.Session()
        # 门户认证与下线必须直连校园网：忽略系统/环境代理（Clash 等代理开启时也能认证），
        # 否则请求会经代理转发，来源 IP 或可达性变化会导致认证门户无法访问或登录失败。
        self.client.trust_env = False
        self.timeout = timeout
        adapter = _DefaultTimeoutAdapter(timeout=timeout, max_retries=0)
        self.client.mount("http://", adapter)
        self.client.mount("https://", adapter)
        self.verbose = verbose

        # 设置User-Agent
        self.client.headers.update({
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/58.0.3029.110 Safari/537.3"
        })

    def _log(self, message):
        """输出日志信息"""
        if self.verbose:
            print(f"[DEBUG] {message}")

    def _aes_encrypt_ecb(self, key_b64, plaintext):
        """
        AES-ECB-PKCS7加密(cas-sso登录使用)

        Args:
            key_b64: Base64编码的AES密钥
            plaintext: 明文字符串

        Returns:
            Base64编码的密文
        """
        key = base64.b64decode(key_b64)
        cipher = AES.new(key, AES.MODE_ECB)
        padded = pad(plaintext.encode('utf-8'), AES.block_size)
        encrypted = cipher.encrypt(padded)
        return base64.b64encode(encrypted).decode('utf-8')

    def _unwrap_response(self, response, json_response=False):
        """
        解包响应结果

        Args:
            response: requests.Response对象
            json_response: 是否需要JSON响应处理

        Returns:
            响应数据或抛出异常
        """
        response.raise_for_status()

        if json_response:
            data = response.json()
            if data.get("code") == 200:
                return data.get("data")
            raise ValueError(f"API error: {data.get('message')}")

        return response.json()

    def get_online_user_info(self, session_id='114514'):
        """
        获取当前在线用户信息

        Args:
            session_id: 会话ID,检查状态时可以使用默认值

        Returns:
            用户在线信息字典
        """
        timestamp = int(time.time() * 1000)
        url = f"https://auth1.ysu.edu.cn/eportal/adaptor/getOnlineUserInfo?sessionId={session_id}&{timestamp}&version=this%20is%20a%20git-commit"

        response = self.client.get(url)
        return self._unwrap_response(response, json_response=True)

    def redirect_to_portal(self, redirect_url='https://auth1.ysu.edu.cn/eportal/redirect.jsp?mode=history'):
        """
        重定向到门户网站获取会话信息

        Args:
            redirect_url: 重定向URL

        Returns:
            包含sessionId等参数的字典
        """
        resp = self.client.get(redirect_url, allow_redirects=True)

        # 处理JavaScript重定向
        if "location.href=" in resp.text:
            redirect_url_2 = resp.text.split("'")[1].split("'")[0]
            resp = self.client.get(redirect_url_2, allow_redirects=True)

        if "portal-main" not in resp.request.url:
            raise Exception(f"Portal redirection failed. Expected URL to contain 'portal-main', but got: {resp.request.url}")

        # 解析URL参数
        parsed_url = urlparse(resp.request.url)
        request_params = parse_qs(parsed_url.query)

        # 移除列表包装,只保留第一个值
        request_params = {k: v[0] for k, v in request_params.items()}

        return request_params

    def _get_current_node(self, session_info, flowKey='portal_auth'):
        """
        获取当前登录流程节点

        Args:
            session_info: 会话信息字典
            flowKey: 流程键

        Returns:
            当前节点信息
        """
        node_url = "https://auth1.ysu.edu.cn/eportal/workFlow/getCurrentNode"
        response = self.client.post(
            node_url,
            json={
                "sessionId": session_info['sessionId'],
                "flowKey": flowKey
            }
        )

        node_resp = response.json()
        current_node = node_resp['data'].get('currentNodePath', 'Unknown')
        self._log(f"Current Node: {current_node}")

        return node_resp

    def cas_sso_login(self, username, password, session_info, captcha=None):
        """
        通过cas-sso直接登录(浏览器实际使用的流程)

        Args:
            username: 用户名
            password: 密码
            session_info: 会话信息字典

        Returns:
            bool: 登录是否成功
        """
        session_id = session_info.get('sessionId', '')
        custom_page_id = session_info.get('customPageId', '')
        nas_ip = session_info.get('nasIp', '')
        user_ip = session_info.get('userIp', '')
        ssid = session_info.get('ssid', '')
        mode = session_info.get('mode', '')

        timer = str(int(time.time() * 1000))
        cas_sso_url = (
            f"https://auth1.ysu.edu.cn/cas-sso/login?"
            f"flowSessionId={session_id}"
            f"&customPageId={custom_page_id}"
            f"&preview=false&appType=normal&language=zh-CN"
            f"&mode={mode}&timer={timer}"
            f"&nasIp={nas_ip}&userIp={user_ip}&ssid={ssid}"
        )

        # Step 1: GET cas-sso/login page to extract croypto and execution
        self._log(f"Fetching cas-sso login page...")
        resp = self.client.get(cas_sso_url)
        resp.raise_for_status()

        soup = BeautifulSoup(resp.text, 'html.parser')

        croypto_el = soup.find('p', {'id': 'login-croypto'})
        flowkey_el = soup.find('p', {'id': 'login-page-flowkey'})

        if not croypto_el or not flowkey_el:
            raise Exception("Failed to extract croypto/flowkey from cas-sso page")

        croypto = croypto_el.get_text(strip=True)
        execution = flowkey_el.get_text(strip=True)
        self._log(f"Got croypto: {croypto[:20]}..., execution length: {len(execution)}")

        # Step 2: Encrypt password with AES-ECB
        encrypted_password = self._aes_encrypt_ecb(croypto, password)
        encrypted_captcha = self._aes_encrypt_ecb(croypto, captcha or '')

        # Step 3: POST login form
        post_url = cas_sso_url + "&accept-language=zh-CN"
        form_data = {
            'username': username,
            'type': 'UsernamePassword',
            '_eventId': 'submit',
            'geolocation': '',
            'execution': execution,
            'captcha_code': captcha or '',
            'croypto': croypto,
            'password': encrypted_password,
            'captcha_payload': encrypted_captcha,
        }

        self._log(f"Submitting cas-sso login form...")
        resp = self.client.post(
            post_url, data=form_data,
            allow_redirects=True
        )

        self._log(f"Login response URL: {resp.url}")

        # Check if we got redirected to auth-success.html with a ticket
        if 'auth-success' in resp.url or 'ticket=' in resp.url:
            self._log("CAS-SSO login succeeded (got ticket)")
            return True

        # Check for error in response
        if resp.status_code == 200:
            error_soup = BeautifulSoup(resp.text, 'html.parser')
            error_el = error_soup.find(id='errorMessage')
            if error_el:
                raise Exception(f"Login failed: {error_el.get_text(strip=True)}")

        raise Exception(f"CAS-SSO login failed, final URL: {resp.url}")

    def get_cas_login_url_v2(self):
        """
        通过访问portal获取CAS登录URL(新方法)

        当用户未认证时,访问portal会自动重定向到CAS登录页面

        Returns:
            CAS登录URL字符串,如果已认证则返回None
        """
        # 访问portal入口,不自动跟随重定向
        portal_url = "https://auth1.ysu.edu.cn/eportal/redirect.jsp?mode=history"
        resp = self.client.get(portal_url, allow_redirects=False)

        # 检查是否有重定向
        redirect_count = 0
        while resp.status_code in [301, 302, 303, 307, 308] and redirect_count < 10:
            location = resp.headers.get('Location')
            self._log(f"Redirect {redirect_count}: {location[:100] if location else 'None'}...")

            # 如果重定向到CAS登录页面,返回这个URL
            if location and 'cer.ysu.edu.cn/authserver/login' in location:
                self._log(f"Found CAS login URL: {location}")
                return location

            # 继续跟随重定向
            if location:
                resp = self.client.get(location, allow_redirects=False)
                redirect_count += 1
            else:
                break

        # 如果没有重定向到CAS,可能已经认证
        self._log(f"No CAS redirect found, final status: {resp.status_code}, URL: {resp.request.url}")
        return None

    def get_cas_login_url(self, session_info):
        """
        获取CAS登录URL(包含delegatedclientid)

        Args:
            session_info: 会话信息字典

        Returns:
            CAS登录URL字符串
        """
        session_id = session_info.get('sessionId', '')
        custom_page_id = session_info.get('customPageId', '')
        nas_ip = session_info.get('nasIp', '')
        user_ip = session_info.get('userIp', '')
        ssid = session_info.get('ssid', '')
        user_mac = session_info.get('userMac', '')

        # 首先POST到sam-sso/login
        sam_url = f"https://auth1.ysu.edu.cn/sam-sso/login?flowSessionId={session_id}&customPageId={custom_page_id}&preview=false&appType=normal&language=zh-CN&nasIp={nas_ip}&userIp={user_ip}&ssid={ssid}&userMac={user_mac}"
        resp = self.client.post(sam_url, json=session_info, allow_redirects=True)

        # 获取CAS重定向URL(不自动跟随重定向)
        cas_redirect_url = "https://auth1.ysu.edu.cn/sam-sso/clientredirect?client_name=sidadapter&service=https://auth1.ysu.edu.cn/portal/entry/pc/authenticate;flowParams=undefined;from="
        resp = self.client.get(cas_redirect_url, allow_redirects=False)

        # 检查是否有重定向
        if resp.status_code in [301, 302, 303, 307, 308]:
            cas_login_url = resp.headers.get('Location')
            if cas_login_url and 'cer.ysu.edu.cn' in cas_login_url:
                self._log(f"Got CAS login URL: {cas_login_url}")
                return cas_login_url

        # 如果没有重定向到CAS,可能已经有有效的ticket
        if "ticket=" in resp.request.url:
            self._log("Already have a valid ticket, no CAS login needed")
            return None

        raise Exception(f"Failed to get CAS login URL. Status: {resp.status_code}, URL: {resp.request.url}")

    def complete_sam_login(self, session_info):
        """
        完成SAM登录流程(在CAS认证之后)

        注意:CAS登录成功后会自动重定向到cas-sso/login,
        然后再重定向到authenticate页面,所以不需要手动调用clientredirect

        Args:
            session_info: 会话信息字典

        Returns:
            None
        """
        self._log("SAM login completed via CAS redirect chain")

        # 验证用户在线状态,确保会话已建立
        session_id = session_info.get('sessionId', '')
        user_info = self.get_online_user_info(session_id)
        self._log(f"User online info after authenticate: {user_info}")

        self._get_current_node(session_info)

    def service_selection(self, session_info):
        """
        获取可用服务列表

        Args:
            session_info: 会话信息字典

        Returns:
            服务选择响应数据
        """
        service_url = "https://auth1.ysu.edu.cn/eportal/network/serviceSelection"
        response = self.client.post(service_url, json={
            "sessionId": session_info['sessionId']
        })

        self._get_current_node(session_info)
        return self._unwrap_response(response, json_response=True)

    def service_login(self, session_info, service="校园网"):
        """
        登录到指定服务

        Args:
            session_info: 会话信息字典
            service: 服务名称

        Returns:
            服务登录响应
        """
        service_url = "https://auth1.ysu.edu.cn/eportal/network/serviceLogin"
        response = self.client.post(service_url, json={
            "sessionId": session_info['sessionId'],
            "service": service
        })

        self._get_current_node(session_info)
        return response.json()

    def user_online(self, session_info):
        """
        检查用户是否在线

        Args:
            session_info: 会话信息字典

        Returns:
            用户在线状态数据
        """
        online_url = "https://auth1.ysu.edu.cn/eportal/network/userOnline"
        response = self.client.post(online_url, json={
            "sessionId": session_info['sessionId']
        })

        return self._unwrap_response(response, json_response=True)

    def get_account_info(self, session_info):
        """
        获取账户信息

        Args:
            session_info: 会话信息字典

        Returns:
            账户信息数据
        """
        account_url = "https://auth1.ysu.edu.cn/eportal/operator/getAccountInfo"
        response = self.client.post(account_url, json={
            "sessionId": session_info['sessionId']
        })

        return self._unwrap_response(response, json_response=True)

    def logout(self):
        """执行登出操作(便捷方法)"""
        try:
            # 1. 检查当前状态并获取 redirect_url
            is_logged_in, info = self.check_login_status()
            if not is_logged_in:
                return {"success": True, "message": "当前未登录"}

            # 2. 获取会话信息
            session_info = self.redirect_to_portal()

            # 3. 执行登出
            result = self.offline(session_info)

            if isinstance(result, dict):
                if result.get("code") == 200 or result.get("success"):
                    return {"success": True, "message": "登出成功"}
                else:
                    return {"success": False, "message": result.get("message", "登出失败")}
            return {"success": True, "message": "登出成功"}
        except Exception as e:
            return {"success": False, "message": str(e)}

    def get_status(self):
        """获取当前网络状态（便捷方法）"""
        try:
            is_logged_in, info = self.check_login_status()
            if is_logged_in and self._online_user_valid(info):
                portal_info = (info.get("portalOnlineUserInfo") or {}) if isinstance(info, dict) else {}
                online_info = (info.get("onlineUser") or {}) if isinstance(info, dict) else {}
                return {
                    "online": True,
                    "data": {
                        "username": portal_info.get("userName") or portal_info.get("userId", "—"),
                        "service_name": portal_info.get("service", "—"),
                        "ip": portal_info.get("userIp", "—"),
                        "login_time": online_info.get("authenticationTime", "—"),
                        "location": online_info.get("nodePhysicalLocation", "—")
                    }
                }
            if is_logged_in:
                return {"online": False, "data": {}, "error": "portal status incomplete"}
            # check_login_status 仅在其内部异常时返回 (False, None)，与“未登录但有重定向 URL”区分
            if info is None:
                return {"online": False, "data": {}, "error": "portal status unavailable"}
            return {"online": False, "data": {}}
        except Exception as e:
            return {"online": False, "data": {}, "error": str(e)}

    def get_account_info(self, session_info=None):
        """
        获取账户信息（便捷方法）
        - 无参调用（GUI）：自动获取会话并返回所有原始字段
        - 有参调用（CLI）：直接返回原始扁平字典
        """
        try:
            if session_info is not None:
                return self.get_account_info_raw(session_info)

            is_logged_in, info = self.check_login_status()
            if not is_logged_in:
                return {"提示": "当前未登录，请先登录"}

            session_info = self.redirect_to_portal()
            result = self.get_account_info_raw(session_info)

            if isinstance(result, dict):
                # 直接返回原始扁平字典的所有字段 + accountInfo
                display = {}
                for key, val in result.items():
                    if key != "accountInfo" and val is not None and val != "":
                        display[key] = val
                display["accountInfo"] = result.get("accountInfo", [])
                return display
            else:
                return {"提示": "获取账户信息失败"}
        except Exception as e:
            return {"提示": f"获取失败: {str(e)}"}

    def get_account_info_raw(self, session_info):
        """原始获取账户信息方法（需要 session_info）"""
        account_url = "https://auth1.ysu.edu.cn/eportal/operator/getAccountInfo"
        response = self.client.post(account_url, json={
            "sessionId": session_info['sessionId']
        }, timeout=10)
        
        return self._unwrap_response(response, json_response=True)

    def offline(self, session_info):
        """用户登出"""
        offline_url = "https://auth1.ysu.edu.cn/eportal/network/offline"
        response = self.client.post(offline_url, json={
            "sessionId": session_info['sessionId']
        })

        return self._unwrap_response(response, json_response=True)

    @staticmethod
    def _online_user_valid(info) -> bool:
        """判断 getOnlineUserInfo 返回的 data 是否包含真实在线用户信息。

        占位会话/异常响应可能带 HTTP 200 且缺少 redirectUrl，但 result=fail 或没有任何用户字段；
        这种情况不能当作“已登录”，否则界面会出现“已连接但账号/IP 全为空”的空壳状态。
        """
        if not isinstance(info, dict):
            return False
        portal = info.get("portalOnlineUserInfo")
        if not isinstance(portal, dict):
            return False
        if str(portal.get("result") or "").lower() in ("fail", "failed"):
            return False
        return bool(str(portal.get("userName") or portal.get("userId") or "").strip())

    def check_login_status(self):
        """
        检查当前登录状态

        Returns:
            tuple: (is_logged_in, user_info_or_redirect_url)
        """
        try:
            user_info = self.get_online_user_info()
        except Exception as e:
            self._log(f"Error checking login status: {e}")
            return False, None
        portal_info = user_info.get("portalOnlineUserInfo") if isinstance(user_info, dict) else {}
        redirect_url = portal_info.get("redirectUrl") if isinstance(portal_info, dict) else None

        if self._online_user_valid(user_info):
            return True, user_info

        # 占位 sessionId 通常返回未登录；也可能返回缺少 redirectUrl 的不完整数据。
        # 统一用真实门户会话复核，绝不因“没有 redirectUrl”就判定已登录。
        verified_offline = False
        try:
            session_info = self.redirect_to_portal()
            online_status = self.user_online(session_info)
            if online_status.get("online", False):
                session_id = session_info.get("sessionId")
                for attempt in range(2):
                    session_user_info = self.get_online_user_info(session_id)
                    if self._online_user_valid(session_user_info):
                        return True, session_user_info
                    if attempt == 0:
                        time.sleep(0.12)
                # 会话显示在线但拿不到用户信息：不返回空壳在线数据，交由后续轮询恢复
                self._log("Portal session reported online but user info is incomplete")
                return False, None
            verified_offline = True
        except Exception as fallback_error:
            self._log(f"Portal-session status fallback failed: {fallback_error}")
        if redirect_url or verified_offline:
            return False, redirect_url or ""
        return False, None

    def get_available_services(self, username, password):
        """
        获取可用服务列表(不执行登录)

        Args:
            username: 用户名
            password: 密码

        Returns:
            list: 可用服务列表
        """
        try:
            # 1. 检查当前状态
            is_logged_in, info = self.check_login_status()
            if is_logged_in:
                # 如果已登录,获取会话信息并查询服务
                session_info = self.redirect_to_portal()
                services = self.service_selection(session_info)
                return services

            # 2. 重定向到门户获取会话信息
            session_info = self.redirect_to_portal()
            self._log(f"Got session info: {session_info}")

            # 3. 通过cas-sso直接登录
            self.cas_sso_login(username, password, session_info)

            # 6. 获取服务列表
            services = self.service_selection(session_info)
            self._log(f"Available services: {services}")

            return services

        except Exception as e:
            if self.verbose:
                self._log(f"Get services failed: {e}")
            raise e

    def login(self, username, password, service="校园网", captcha=None):
        """
        执行完整的登录流程

        Args:
            username: 用户名
            password: 密码
            service: 要登录的服务名称
            captcha: 验证码(可选)

        Returns:
            bool: 登录是否成功
        """
        try:
            # 1. 检查当前状态
            is_logged_in, info = self.check_login_status()
            if is_logged_in:
                self._log("Already logged in")
                return True

            # 2. 重定向到门户获取会话信息
            session_info = self.redirect_to_portal()
            self._log(f"Got session info: {session_info}")

            # 3. 通过cas-sso直接登录
            self.cas_sso_login(username, password, session_info, captcha=captcha)

            # 5. 获取服务列表
            services = self.service_selection(session_info)
            self._log(f"Available services: {services}")

            # 6. 登录到指定服务
            login_result = self.service_login(session_info, service)
            self._log(f"Service login result: {login_result}")

            # 7. 验证登录状态
            online_status = self.user_online(session_info)
            self._log(f"User online status: {online_status}")

            # 8. 检查认证结果
            if login_result.get('code') == 200 and login_result.get('data'):
                auth_result = login_result['data'].get('authResult')
                if auth_result == 'fail':
                    auth_message = login_result['data'].get('authMessage', 'Unknown authentication error')
                    raise Exception(f"Authentication failed: {auth_message}")
                elif auth_result != 'success':
                    raise Exception(f"Unexpected authentication result: {auth_result}")
            else:
                raise Exception(f"Invalid service login response: {login_result}")

            # 9. 检查在线状态
            if not online_status.get('online', False):
                error_message = online_status.get('message', 'User is not online after authentication')
                raise Exception(f"Login verification failed: {error_message}")

            return True

        except Exception as e:
            if self.verbose:
                self._log(f"Login failed: {e}")
            raise e

    def logout(self):
        """
        执行登出操作

        Returns:
            bool: 登出是否成功
        """
        try:
            # 1. 检查当前状态
            is_logged_in, info = self.check_login_status()
            if not is_logged_in:
                self._log("Already logged out")
                return True

            # 2. 重定向到门户获取会话信息
            session_info = self.redirect_to_portal()
            self._log(f"Got session info for logout: {session_info}")

            # 3. 执行登出
            offline_result = self.offline(session_info)
            self._log(f"Offline result: {offline_result}")

            # 4. 验证登出状态
            final_status = self.user_online(session_info)
            self._log(f"Final user status: {final_status}")

            return True

        except Exception as e:
            if self.verbose:
                self._log(f"Logout failed: {e}")
            raise e


    # ------------------------------------------------------------------
    # 在线设备列表 / 下线其他设备（燕大门户自助管理接口）
    # ------------------------------------------------------------------
    _DEVICE_HEADERS = {"isPortal": "true", "Content-Type": "application/json"}

    def _find_devices(self, session_info):
        resp = self.client.post(
            "https://auth1.ysu.edu.cn/eportal/adaptor/devices/findDevice",
            json={"sessionId": session_info["sessionId"]},
            headers=self._DEVICE_HEADERS,
        )
        data = self._unwrap_response(resp, json_response=True) or {}
        return data.get("onlineDevices") or []

    def get_online_devices(self):
        """获取当前账号的在线设备列表，并标记本机（按门户 currentDevice 或 IP 匹配）。"""
        try:
            is_logged_in, info = self.check_login_status()
            if not is_logged_in:
                return {"ok": False, "devices": [], "message": "当前未登录，无法查询在线设备"}
            session_info = self.redirect_to_portal()
            my_ip = str(session_info.get("userIp") or "")
            devices = self._find_devices(session_info)
            result = []
            for d in devices:
                if not isinstance(d, dict):
                    continue
                item = dict(d)
                is_current = bool(d.get("currentDevice")) or (bool(my_ip) and str(d.get("userIpv4") or "") == my_ip)
                item["is_current"] = is_current
                result.append(item)
            # 本机排最前，其余按接入时间倒序
            result.sort(key=lambda x: (0 if x.get("is_current") else 1, str(x.get("accessTime") or "")), reverse=False)
            if not any(x.get("is_current") for x in result) and my_ip:
                # 无 currentDevice 标记且 IP 未匹配时，至少返回列表供只读展示
                pass
            return {"ok": True, "devices": result, "current_ip": my_ip, "message": ""}
        except Exception as exc:
            return {"ok": False, "devices": [], "message": str(exc) or type(exc).__name__}

    def kick_online_devices(self, online_user_uuids=None):
        """下线其他在线设备（不会下线本机）。online_user_uuids 为空时下线除本机外的全部设备。"""
        try:
            listing = self.get_online_devices()
            if not listing.get("ok"):
                return {"ok": False, "message": listing.get("message") or "无法获取在线设备列表", "devices": []}
            devices = listing.get("devices") or []
            current = [d for d in devices if d.get("is_current")]
            if not current:
                return {"ok": False, "message": "无法确认本机设备，为避免误下线已取消操作", "devices": devices}
            current_uuids = {d.get("onlineUserUuid") for d in current}
            if online_user_uuids is None:
                targets = [d for d in devices if not d.get("is_current")]
            else:
                wanted = {str(u) for u in online_user_uuids if u}
                if wanted & current_uuids:
                    return {"ok": False, "message": "不能下线当前正在使用的设备", "devices": devices}
                targets = [d for d in devices if d.get("onlineUserUuid") in wanted and not d.get("is_current")]
            target_uuids = [d.get("onlineUserUuid") for d in targets if d.get("onlineUserUuid")]
            if not target_uuids:
                return {"ok": False, "message": "没有可下线的其他设备", "devices": devices}
            session_info = self.redirect_to_portal()
            resp = self.client.post(
                "https://auth1.ysu.edu.cn/eportal/adaptor/kick-offline/batch",
                json={"sessionId": session_info["sessionId"], "onlineUserUuids": target_uuids},
                headers=self._DEVICE_HEADERS,
            )
            raw = resp.json() if resp.content else {}
            if not (raw.get("code") == 200 and raw.get("data", True) not in (False, None)):
                return {"ok": False, "message": str(raw.get("message") or "下线失败"), "devices": devices}
            # 重新拉取列表确认
            refreshed = self.get_online_devices()
            remaining = refreshed.get("devices") if refreshed.get("ok") else [d for d in devices if d.get("onlineUserUuid") not in target_uuids]
            return {"ok": True, "message": f"已下线 {len(target_uuids)} 台其他设备", "devices": remaining or [],
                    "kicked": len(target_uuids)}
        except Exception as exc:
            return {"ok": False, "message": str(exc) or type(exc).__name__, "devices": []}
