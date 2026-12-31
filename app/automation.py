"""断连检测与自动重连核心逻辑（与界面解耦，便于单元测试）。

策略：
1. 先通过门户会话确认当前是否在线（不依赖本程序是否输入过账号密码）；
2. 已在线：直接返回，不发起任何登录；
3. 未在线：必要时先恢复网络（有线优先，不限 SSID），再使用配置的账号登录；
4. 登录后再次查询门户状态做复核，返回可展示的结果。
"""

from __future__ import annotations

from typing import Callable

from vendor.ysu_net_login.ruijie_client import RuijieClient

SERVICE_DEFAULT = "校园网"
AUTH_BACKOFF = (600, 1800, 3600)  # 凭据被拒：10 / 30 / 60 分钟，不随掉线高频窗口加速
CAPTCHA_HOLD = 1800               # 需要验证码：暂停 30 分钟
CAPTCHA_PAUSE = 3600              # 连续 3 次需要验证码：暂停 60 分钟
CAPTCHA_PAUSE_AFTER = 3
_AUTH_REJECT_MARKERS = (
    "authentication failed", "login failed:", "cas-sso login failed", "login verification failed",
    "用户名或密码", "账号或密码", "密码错误", "认证失败", "用户不存在",
)


def is_auth_rejected(text: str) -> bool:
    """判断登录失败是否属于凭据/运营商被门户拒绝（而非链路或门户不可达）。"""
    low = str(text or "").lower()
    return any(marker in low for marker in _AUTH_REJECT_MARKERS)


def mask_account(name: str) -> str:
    name = str(name or "")
    if not name:
        return ""
    if len(name) <= 4:
        return name[:1] + "***"
    return name[:3] + "****" + name[-3:]


def _fill_from_accounts(user: str, pwd: str, svc: str, accounts: dict) -> tuple[str, str, str]:
    if user and not pwd:
        acc = accounts.get(user)
        if isinstance(acc, dict) and acc.get("password"):
            return user, str(acc["password"]), str(acc.get("service") or svc or SERVICE_DEFAULT)
    return user, pwd, svc


def pick_account(cfg: dict, creds: dict, reason: str = "monitor") -> tuple[str, str, str]:
    """按场景选择用于自动登录的账号，返回 (username, password, service)。

    优先级：当前记住的账号 → 指定自动重连账号 → 已保存账号列表（同用户名或最近更新）。
    creds["accounts"] 为 CredentialStore 中的已保存账号（可含密码）。
    """
    accounts: dict[str, dict] = {}
    for acc in creds.get("accounts") or []:
        if isinstance(acc, dict) and str(acc.get("username") or "").strip():
            accounts[str(acc["username"]).strip()] = acc

    saved_user = str(creds.get("username") or cfg.get("username") or "")
    saved_pwd = str(creds.get("password") or "")
    saved_svc = cfg.get("service") or SERVICE_DEFAULT
    saved = _fill_from_accounts(saved_user, saved_pwd, saved_svc, accounts)

    custom_user = str(cfg.get("auto_reconnect_username") or "")
    custom_pwd = str(creds.get("reconnect_password") or "")
    custom_svc = cfg.get("auto_reconnect_service") or SERVICE_DEFAULT
    custom = _fill_from_accounts(custom_user, custom_pwd, custom_svc, accounts)

    use_saved = bool(cfg.get("auto_reconnect_use_saved_account", True))
    if reason == "startup":
        if saved[1]:
            return saved
        if custom[1]:
            return custom
    elif use_saved:
        if saved[1]:
            return saved
        if custom[1]:
            return custom
    elif custom[1]:
        return custom

    if reason == "startup" or use_saved:
        # 已保存账号列表回退：优先当前用户名 / 指定用户名，其次最近更新的可用账号
        for name in (saved_user, cfg.get("username"), custom_user, cfg.get("auto_reconnect_username")):
            acc = accounts.get(str(name or ""))
            if acc and acc.get("password"):
                return (str(acc["username"]), str(acc["password"]),
                        str(acc.get("service") or SERVICE_DEFAULT))
    # 兜底：即使“指定自动重连账号”被关闭或未填写（例如旧版本配置残留），
    # 只要账号库里存在可用凭据（如旧版本保存的账号密码），也使用最近保存的一项，
    # 避免升级后自动重连与守护读不到已有账号。
    candidates = [a for a in accounts.values() if a.get("password")]
    if candidates:
        try:
            acc = max(candidates, key=lambda a: float(a.get("updated_at") or 0))
        except Exception:
            acc = candidates[0]
        return (str(acc["username"]), str(acc["password"]),
                str(acc.get("service") or SERVICE_DEFAULT))

    if saved[0]:
        return saved
    if custom[0]:
        return custom
    return saved_user, saved_pwd, saved_svc


def check_and_recover(
    *,
    cfg: dict,
    creds: dict,
    proxies: dict | None = None,
    reason: str = "monitor",
    client_factory: Callable = RuijieClient,
    wifi_connect: Callable | None = None,
    log: Callable[[str, str], None] | None = None,
) -> dict:
    """执行一次「检测 → （掉线时）恢复 WiFi → 登录 → 复核」。

    返回 dict:
      reason, online_before, online_after, action(none|login|no_credentials),
      message, login_error, account
    """
    proxies = proxies or {}
    result = {
        "reason": reason,
        "online_before": None,
        "online_after": None,
        "action": "none",
        "message": "",
        "login_error": "",
        "account": "",
    }

    def emit(kind: str, msg: str) -> None:
        if log is not None:
            try:
                log(kind, msg)
            except Exception:
                pass

    # 1) 检测当前是否在线（门户会话确认，不要求本程序保存过账号）
    client = client_factory(proxies=proxies)
    online = False
    status_error = ""
    try:
        status = client.get_status()
        online = bool(isinstance(status, dict) and status.get("online"))
        if not online and isinstance(status, dict) and status.get("error"):
            status_error = str(status.get("error"))
    except Exception as exc:  # 网络不可达等
        status_error = str(exc) or type(exc).__name__

    result["online_before"] = online
    if online:
        result["online_after"] = True
        result["action"] = "none"
        result["message"] = "当前已在线，无需登录"
        return result

    # 2) 掉线 / 未登录：按需先恢复 WiFi
    if cfg.get("auto_wifi") and wifi_connect is not None:
        try:
            ok, msg = wifi_connect()
            emit("info", f"WiFi 恢复：{msg}")
        except Exception:
            emit("warning", "WiFi 恢复异常，将继续尝试登录")

    # 3) 选择账号
    user, pwd, svc = pick_account(cfg, creds, reason)
    result["account"] = mask_account(user)
    if not user or not pwd:
        result["action"] = "no_credentials"
        result["online_after"] = False
        result["message"] = "未配置可用的账号或密码，无法自动登录"
        return result

    result["action"] = "login"
    emit("info", f"正在自动登录（{mask_account(user)} · {svc}）…")

    # 4) 登录
    login_ok = False
    login_error = ""
    try:
        fresh = client_factory(proxies=proxies)
        raw = fresh.login(user, pwd, svc)
        if isinstance(raw, dict):
            login_ok = bool(raw.get("success"))
            login_error = str(raw.get("message") or "")
        else:
            login_ok = bool(raw)
    except Exception as exc:
        login_error = str(exc) or type(exc).__name__
    result["login_error"] = login_error

    # 5) 复核（以门户状态为准；查询失败时才退回登录调用结果）
    verified: bool | None = None
    try:
        check = client_factory(proxies=proxies).get_status()
        # 仅在门户明确返回在线/离线结论时采信；查询异常（带 error）视为未知，回退到登录结果
        if isinstance(check, dict) and "online" in check and not check.get("error"):
            verified = bool(check.get("online"))
    except Exception:
        verified = None
    final_online = verified if verified is not None else login_ok
    result["online_after"] = bool(final_online)

    if final_online:
        result["message"] = "自动登录成功，网络已恢复"
    else:
        detail = login_error[:120] if login_error else ("登录成功但门户复核仍未在线" if login_ok else "登录失败")
        result["message"] = f"自动登录失败：{detail}"
    return result
