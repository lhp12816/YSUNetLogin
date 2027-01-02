"""WebView2 (pywebview) 版 YSUNetLogin：应用后端、JS 桥接与后台自动重连监控。"""

from __future__ import annotations

import json
import os
import socket
import sys
import threading
import time
import uuid
import webbrowser
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FuturesTimeout
from datetime import datetime
from pathlib import Path

import webview

from vendor.ysu_net_login.ruijie_client import RuijieClient

from . import schedule, storage, traffic, tray
from .automation import (AUTH_BACKOFF, CAPTCHA_HOLD, CAPTCHA_PAUSE, CAPTCHA_PAUSE_AFTER,
                         check_and_recover, is_auth_rejected, mask_account)


def _daemon_info() -> dict:
    try:
        from . import daemon
        return daemon.service_status()
    except Exception as exc:
        return {"installed": False, "running": False, "alive": False, "orphan_running": False,
                "task_installed": False, "message": str(exc)}


def _launch_elevated(flag: str, job_id: str = "", user_dir: str = "") -> bool:
    """以管理员身份启动本程序的维护模式（--install-service / --uninstall-service）。

    通过 --job-id / --user-dir 让提权子进程把执行结果写回调用者的配置目录，彻底区分
    “UAC 被取消 / 执行失败 / 执行成功”，而不是只凭 ShellExecute 返回值猜测。
    """
    try:
        import ctypes

        def _q(value: str) -> str:
            text = str(value)
            return '"' + text.replace('"', '\\"') + '"' if (" " in text or "\t" in text or not text) else text

        parts = [flag]
        if job_id:
            parts += ["--job-id", job_id]
        if user_dir:
            parts += ["--user-dir", user_dir]
        # 提权进程可能以另一个管理员账户运行：把发起者日常用户 SID 传给安装器用于服务目录 ACL
        try:
            from . import daemon as _daemon
            sid = _daemon._current_user_sid()
        except Exception:
            sid = ""
        if sid:
            parts += ["--user-sid", sid]
        if getattr(sys, "frozen", False):
            exe, params = sys.executable, " ".join(_q(p) for p in parts)
        else:
            root = Path(__file__).resolve().parent.parent
            pyw = Path(sys.executable).with_name("pythonw.exe")
            exe = str(pyw) if pyw.exists() else sys.executable
            params = _q(str(root / "run_web.py")) + " " + " ".join(_q(p) for p in parts)
        rc = ctypes.windll.shell32.ShellExecuteW(None, "runas", exe, params, None, 1)
        return int(rc) > 32
    except Exception:
        return False

APP_VERSION = "1.2.2"
TRAFFIC_REFRESH_SECONDS = 300  # 校园网剩余流量刷新间隔（秒）
WINDOW_TITLE = "YSUNetLogin"
LOGIN_TYPE_MAP = {"1": "Web 认证", "2": "客户端", "3": "微信", "4": "短信"}

ACCENTS = {
    "ysu": {"label": "燕大蓝", "dark": "#3AA7EA", "light": "#1B87C9",
            "pair_dark": "#22D3EE", "pair_light": "#3FC7D9"},
    "indigo": {"label": "靛蓝", "dark": "#6C8CFF", "light": "#3B6EF5",
               "pair_dark": "#A78BFA", "pair_light": "#7C6CF5"},
    "teal": {"label": "青绿", "dark": "#2DD4BF", "light": "#0D9488",
             "pair_dark": "#34D399", "pair_light": "#10B981"},
    "violet": {"label": "紫罗兰", "dark": "#A78BFA", "light": "#7C3AED",
               "pair_dark": "#F472B6", "pair_light": "#EC4899"},
    "amber": {"label": "琥珀", "dark": "#F5B454", "light": "#D97706",
              "pair_dark": "#FB923C", "pair_light": "#F97316"},
    "rose": {"label": "玫红", "dark": "#FB7185", "light": "#E11D48",
             "pair_dark": "#F59E0B", "pair_light": "#E11D48"},
}


class WebApp:
    def __init__(self):
        self.store = storage.ConfigStore()
        self.cfg = self.store.load()
        if self.cfg.get("accent") not in ACCENTS:
            self.cfg["accent"] = "ysu"
        self.window = None
        self.online: bool | None = None
        self.status_error = ""
        self.status_data: dict = {}
        self.internet: dict | None = None
        self.wifi = ""
        self.logs: deque[dict] = deque(maxlen=300)
        self._ready = False
        self._lock = threading.RLock()
        self._poll_guard = threading.RLock()
        self._poll_cv = threading.Condition(self._poll_guard)
        self._poll_running = False
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._monitor_running = False
        self._next_check = 0.0
        self._last_poll = 0.0
        self._titlebar_dark: bool | None = None
        self._action_logged_job = ""
        self.service_sync_enabled = True  # 测试使用临时配置目录时置 False，避免写入真实 ProgramData
        self._tray = None
        self._tray_notified = False
        self._hidden_in_tray = False
        self._window_events_bound = False
        self._really_quit = False
        self.account_names: dict[str, str] = {}
        self.account_traffic: dict[str, str] = {}
        self._account_info_at: dict[str, float] = {}
        self._name_fetching: set[str] = set()
        self._auth_reject_streak = 0
        self._captcha_streak = 0
        self._daemon_watch_at = 0.0
        self.traffic_state: dict = {}
        self.traffic_error = ""
        self._traffic_at = 0.0
        self._traffic_try_at = 0.0
        self._traffic_fetching = False
        self._traffic_pending = False
        self._view_user = ""            # 手动选择查看的已保存账号（仅影响流量查询与展示）
        self._active_creds: tuple[str, str, str] | None = None
        self._pkg_busy = False
        self._traffic_alert_state: dict = {}
        try:
            self._traffic_alert_state = json.loads(
                (self.store.data_dir / "traffic_alert_state.json").read_text(encoding="utf-8"))
        except Exception:
            self._traffic_alert_state = {}

    # ------------------------------------------------------------------ 基础
    def _creds(self) -> dict:
        try:
            raw = self.store.creds.load()
        except Exception:
            raw = {}
        return {
            "username": raw.get("username") or str(self.cfg.get("username") or ""),
            "password": raw.get("password") or (str(self.cfg.get("password") or "") if self.cfg.get("save_password") else ""),
            "reconnect_password": raw.get("reconnect_password") or str(self.cfg.get("auto_reconnect_password") or ""),
            "accounts": raw.get("accounts") or [],
        }

    def _public_config(self) -> dict:
        data = {}
        for key, value in self.cfg.items():
            if key in ("password", "auto_reconnect_password"):
                continue
            data[key] = value
        return data

    def _state_payload(self) -> dict:
        # 状态快照与 _poll_status 写入共用一把锁，保证前端永远拿到一致的一组 online/data/error
        with self._poll_guard:
            return {
                "online": self.online,
                "data": dict(self.status_data or {}),
                "error": self.status_error,
                "wifi": self.wifi,
                "internet": self.internet,
            }

    def _monitor_payload(self) -> dict:
        in_fast, until_end, next_start = schedule.window_state(self.cfg)
        return {
            "enabled": bool(self.cfg.get("auto_reconnect_enabled")),
            "interval": int(self.cfg.get("auto_reconnect_interval", 5)),
            "next_check_at": float(self._next_check or 0.0),
            "running": bool(self._monitor_running),
            "auto_login": bool(self.cfg.get("auto_login")),
            "drop_points": schedule.points_text(self.cfg.get("drop_points")),
            "drop_window_minutes": schedule.window_minutes(self.cfg),
            "drop_fast_seconds": schedule.fast_seconds(self.cfg),
            "in_fast_window": bool(in_fast),
            "fast_window_remaining": int(max(0.0, until_end)),
            "next_fast_window_in": int(max(0.0, next_start)),
        }

    def _schedule_next_check(self, now_ts: float | None = None) -> tuple[float, bool]:
        """按常规间隔 + 掉线时间点窗口计算下次检测等待秒数。"""
        try:
            interval = max(1, int(self.cfg.get("auto_reconnect_interval", 5) or 5))
        except Exception:
            interval = 5
        return schedule.next_delay(self.cfg, interval * 60, now_ts)

    def _emit_event(self, etype: str, data) -> None:
        if not self._ready or self.window is None:
            return
        try:
            payload = json.dumps({"type": etype, "data": data}, ensure_ascii=False)
            self.window.evaluate_js(
                "window.APP && window.APP.onEvent && window.APP.onEvent(" + payload + ");")
        except Exception:
            pass

    def _emit_state(self) -> None:
        self._emit_event("state", self._state_payload())

    def _emit_monitor(self) -> None:
        self._emit_event("monitor", self._monitor_payload())

    def _emit_toast(self, message: str, kind: str = "info") -> None:
        self._emit_event("toast", {"message": message, "kind": kind})

    def _log(self, message: str, kind: str = "info") -> None:
        entry = {"t": datetime.now().strftime("%H:%M:%S"), "msg": str(message), "kind": kind}
        self.logs.append(entry)
        self._emit_event("log", entry)
        try:
            print(f"[{entry['t']}] {message}")
        except Exception:
            pass

    # ------------------------------------------------------------------ 流量用量
    def _traffic_creds(self) -> tuple[str, str, str]:
        """当前用于流量查询的账号凭据。

        优先：界面手动选中的已保存账号（_view_user）→ 本会话刚登录成功的账号（_active_creds）
        → 配置用户名对应的已保存账号 / 最近保存账号。切换后绝不回退到上一个账号顶替。
        """
        cfg_user = str(self.cfg.get("username") or "").strip()
        default_svc = str(self.cfg.get("service") or "校园网")
        try:
            view = str(self._view_user or "").strip()
            if view:
                active = self._active_creds
                if active and active[0] == view:
                    return active
                acc = self.store.get_account(view)
                if acc and acc.get("password"):
                    return view, str(acc["password"]), str(acc.get("service") or default_svc)
                return view, "", str(acc.get("service") if acc else default_svc)
            active = self._active_creds
            if active and active[0] and (not cfg_user or active[0] == cfg_user):
                return active
            user, pwd, svc = self.store.resolved_account(self.cfg, "monitor")
            if cfg_user and user and user != cfg_user:
                # 当前账号没有可用密码时，不要拿其他已保存账号的凭据冒充当前账号查流量
                return "", "", default_svc
            return user, pwd, svc
        except Exception:
            return "", "", default_svc

    def _reset_traffic_for_account(self, username: str | None = None) -> bool:
        """当前活动账号变化时清空旧账号流量快照并重置刷新节流，避免串号显示。"""
        target = str(username if username is not None else self._traffic_creds()[0] or "").strip()
        snap_user = str((self.traffic_state or {}).get("username") or "").strip()
        if target and snap_user and target != snap_user:
            self.traffic_state = {}
            self.traffic_error = ""
            self._traffic_at = 0.0
            self._traffic_try_at = 0.0
            self._traffic_pending = True
            # 切换账号后旧账号的托盘剩余流量不再沿用，等新账号官方数据返回
            self.account_traffic.clear()
            return True
        return False

    def _traffic_service(self, cred_service: str = "") -> str:
        """流量口径对应的运营商：手动查看账号用该账号保存的运营商，否则以当前配置为准。"""
        if self._view_user:
            return str(cred_service or self.cfg.get("service") or "校园网")
        return str(self.cfg.get("service") or cred_service or "校园网")

    def _official_traffic_fresh(self, username: str) -> bool:
        """官方自助服务快照是否已提供该账号的剩余流量（是则托盘与门户账户信息均以它为准）。"""
        snap = self.traffic_state or {}
        return bool(snap.get("ok") and str(snap.get("username") or "") == str(username or "")
                    and snap.get("left_mb") is not None)

    def _traffic_payload(self) -> dict:
        # 活动账号已切换但尚未刷新：丢弃上一个账号的缓存快照，避免显示串号数据
        self._reset_traffic_for_account()
        snap = dict(self.traffic_state or {})
        alert_state = dict(self._traffic_alert_state or {})
        user, _pwd, svc = self._traffic_creds()
        return {
            "ok": bool(snap.get("ok")),
            "snapshot": snap,
            "usage": dict(snap.get("usage") or {}) if isinstance(snap.get("usage"), dict) else {},
            "error": self.traffic_error,
            "settings": {
                "alert_enabled": bool(self.cfg.get("traffic_alert_enabled")),
                "tiers": str(self.cfg.get("traffic_alert_tiers") or traffic.DEFAULT_TIERS),
                "interval": int(self.cfg.get("traffic_check_interval", traffic.DEFAULT_CHECK_INTERVAL)
                                or traffic.DEFAULT_CHECK_INTERVAL),
                "tiers_list": [t["raw"] for t in traffic.parse_tiers(self.cfg.get("traffic_alert_tiers") or traffic.DEFAULT_TIERS)],
            },
            "alert_state": {"cycle": alert_state.get("cycle") or "",
                            "alerted": sorted((alert_state.get("alerted") or {}).keys()),
                            "last": list(alert_state.get("last") or [])[-3:]},
            "account": {"username": user, "service": self._traffic_service(svc)},
        }

    def _handle_traffic_alerts(self, snap: dict, now: float) -> None:
        """流量阶梯预警（仅本地提醒：日志 + 界面通知/托盘气泡，不对外发送）。"""
        if not self.cfg.get("traffic_alert_enabled"):
            return
        with self._lock:
            state = dict(self._traffic_alert_state or {})
        fired, state = traffic.check_tiers(self.cfg, snap, state, now)
        last = list(state.get("last") or [])
        for item in fired:
            msg = (f"流量预警：{snap.get('scope_label') or '校园网流量'}剩余 "
                   f"{traffic.fmt_size(snap.get('left_mb'))}（已用 {snap.get('used_percent')}%），"
                   f"触发阈值 {item['tier']}；可在「流量用量」页查看可用加油包")
            self._log(msg, "warning")
            try:
                self._notify(msg, "warning")
            except Exception:
                pass
            last.append({"tier": item["tier"], "ok": True, "message": "本地提醒", "at": now})
        state["last"] = last[-5:]
        with self._lock:
            self._traffic_alert_state = state
        try:
            (self.store.data_dir / "traffic_alert_state.json").write_text(
                json.dumps(state, ensure_ascii=False), encoding="utf-8")
        except Exception:
            pass

    def _refresh_traffic(self, wait: bool = False) -> dict:
        now = time.time()
        if wait:
            # 手动刷新：若上一轮（可能是切换前账号的请求）仍在进行，等它结束再做新请求
            deadline = time.time() + traffic.FETCH_DEADLINE_SECONDS + 3.0
            while self._traffic_fetching and time.time() < deadline:
                time.sleep(0.2)
        with self._lock:
            if self._traffic_fetching:
                self._traffic_pending = True
                return self._traffic_payload()
            self._traffic_fetching = True
        try:
            user, pwd, svc = self._traffic_creds()
            if not user or not pwd:
                self.traffic_error = "未保存可用账号或密码，无法查询官方流量数据"
                return self._traffic_payload()
            cfg_run = dict(self.cfg)
            cfg_run["service"] = self._traffic_service(svc)
            try:
                snap = traffic.fetch_snapshot(cfg_run, user, pwd, now=now)
                cur_user = self._traffic_creds()[0]
                if cur_user and cur_user != user:
                    # 请求期间已切换账号：丢弃旧账号结果并标记补查，避免把上一个账号的数据写回页面
                    self.traffic_state = {}
                    self.traffic_error = ""
                    self._traffic_at = 0.0
                    self._traffic_try_at = 0.0
                    self._traffic_pending = True
                else:
                    self.traffic_state = snap
                    self.traffic_error = ""
                    self._traffic_at = now
                    # 托盘「剩余流量」统一以官方自助服务总览为准，避免与流量页数字不一致
                    if snap.get("ok") and snap.get("left_mb") is not None:
                        self._cache_account_traffic(user, traffic.fmt_size(snap.get("left_mb")))
                    self._handle_traffic_alerts(snap, now)
            except Exception as exc:
                self.traffic_error = str(exc) or type(exc).__name__
            payload = self._traffic_payload()
            self._emit_event("traffic", payload)
            return payload
        finally:
            with self._lock:
                self._traffic_fetching = False
                pending = self._traffic_pending
                self._traffic_pending = False
            if pending and self.online is True:
                self._traffic_at = 0.0
                self._traffic_try_at = 0.0
                self._maybe_refresh_traffic_bg(force=True)

    def _traffic_interval(self) -> int:
        try:
            value = int(self.cfg.get("traffic_check_interval") or traffic.DEFAULT_CHECK_INTERVAL)
        except Exception:
            value = traffic.DEFAULT_CHECK_INTERVAL
        return max(traffic.MIN_CHECK_INTERVAL, min(traffic.MAX_CHECK_INTERVAL, value))

    def _maybe_refresh_traffic_bg(self, force: bool = False) -> None:
        if self.online is not True:
            return
        with self._lock:
            if self._traffic_fetching:
                self._traffic_pending = True
                return
        now = time.time()
        interval = self._traffic_interval()
        if self.traffic_error:
            interval = min(60, interval)  # 失败后尽快重试，不放大小间隔
        if not force and now - max(self._traffic_at, self._traffic_try_at) < interval:
            return
        self._traffic_try_at = now
        threading.Thread(target=self._refresh_traffic, daemon=True, name="YSUNetTraffic").start()

    def _save_cfg(self) -> bool:
        info: dict = {}
        if self.service_sync_enabled:
            try:
                info = _daemon_info()
            except Exception:
                info = {}
            if not self.cfg.get("daemon_enabled") and info.get("installed"):
                # 守护可能刚由提权子进程安装完成（GUI 内存尚未刷新）：以计划任务为准补上标记
                self.cfg["daemon_enabled"] = True
        ok = self.store.save(self.cfg)
        if not ok:
            self._log(f"保存失败：{self.store.last_error or '未知错误'}", "error")
        elif self.service_sync_enabled and self.cfg.get("daemon_enabled") and info.get("installed"):
            # 仅在守护计划任务真实存在时镜像：用与安装/守护相同的账号解析（含已保存账号列表）
            storage.sync_service_store(self.cfg, self.store)
        return ok

    def _touch_trigger(self) -> bool:
        try:
            sd = storage.service_dir()
            sd.mkdir(parents=True, exist_ok=True)
            (sd / "trigger").write_text(str(time.time()), encoding="utf-8")
            return True
        except Exception:
            return False

    def _friendly(self, raw: str) -> str:
        """把底层异常/英文错误统一转换为中文提示，避免界面出现英文或乱码。"""
        text = str(raw or "").strip()
        low = text.lower()
        if not text:
            return "操作失败，请稍后重试"
        if "captcha" in low or "验证码" in text:
            return "本次登录需要验证码，请输入验证码后重试"
        if "portal access failed" in low or "portal redirection failed" in low or "portal redirect" in low:
            return "无法打开学校登录页面，请确认已连接校园网（WiFi 或网线）后重试"
        if "authentication failed" in low:
            return "登录失败：账号或密码不正确，或所选运营商与套餐不匹配"
        if "cas-sso login failed" in low or "login failed" in low or "cas redirection failed" in low:
            return "学校统一身份认证未通过：请检查学号、密码与运营商"
        if ("timed out" in low or "timeout" in low or "max retries" in low or "connection" in low
                or "ssl" in low or "proxy" in low or "name or service" in low or "getaddrinfo" in low):
            return "网络连接失败，请检查网络后重试"
        if "api error" in low:
            return "服务器返回异常，请稍后重试"
        if "json" in low and ("decode" in low or "expect" in low):
            return "服务器返回数据格式异常，请稍后重试"
        if "keyerror" in low or "nonetype" in low or "indexerror" in low or "attributeerror" in low:
            return "学校登录页面返回的数据异常，请稍后重试"
        # 已经包含中文（如系统命令输出）则直接使用，限制长度
        if any("\u4e00" <= ch <= "\u9fff" for ch in text):
            return text[:150]
        return "操作失败，请稍后重试"

    # ------------------------------------------------------------------ 状态轮询
    @staticmethod
    def _status_data_complete(data: dict) -> bool:
        """在线状态必须带有实际用户/IP 信息，避免出现“已连接但账号 IP 运营商全为 —”的空壳态。"""
        return bool(data.get("username") or data.get("ip"))

    def _poll_status(self, force: bool = False) -> dict:
        """同步查询门户状态并广播；并发调用会合并为一次查询并复用结果。

        启动时启动流程、后台监控与前端首次刷新会同时触发状态查询；若不串行化，
        一次失败查询清空 status_data 可能插在另一次成功查询写入 online=True 之后，
        产生“已连接 + 全空字段”的临时错态（直到下一次轮询才恢复）。
        force=True（登录、下线、手动刷新、自动重连后）会等待在途查询结束后再发起一次新查询，
        避免复用到操作前已开始的旧结果。
        """
        with self._poll_guard:
            if self._poll_running:
                if force:
                    deadline = time.time() + 8.0
                    while self._poll_running and time.time() < deadline:
                        self._poll_cv.wait(timeout=max(0.05, deadline - time.time()))
                    if self._poll_running:
                        return {"online": self.online, "error": self.status_error}
                else:
                    self._poll_cv.wait(timeout=8.0)
                    return {"online": self.online, "error": self.status_error}
            self._poll_running = True
        try:
            try:
                status = RuijieClient().get_status()
            except Exception as exc:
                err = self._friendly(str(exc))
                with self._poll_guard:
                    self.status_error = err
                    if self.online is None:
                        self.online = False
                self._emit_state()
                return {"online": self.online, "error": err}

            status = status if isinstance(status, dict) else {}
            data = dict(status.get("data") or {})
            online_ok = bool(status.get("online"))
            if online_ok and self._status_data_complete(data):
                with self._poll_guard:
                    self.online = True
                    self.status_data = data
                    self.status_error = ""
                self._maybe_fetch_account_name(str(data.get("username") or ""))
            elif online_ok:
                # 门户声称在线但信息不完整：有旧的有效在线数据则保留，否则回到“检测中”，绝不显示全 —
                with self._poll_guard:
                    has_prev = bool(self.online is True and self._status_data_complete(self.status_data))
                    if not has_prev:
                        self.online = None
                        self.status_data = {}
                    self.status_error = ""
            else:
                with self._poll_guard:
                    self.online = False
                    self.status_data = {}
                    raw_err = str(status.get("error") or "")
                    self.status_error = self._friendly(raw_err) if raw_err else ""
            self._sync_tray_tooltip()
            self._emit_state()
            return {"online": self.online, "error": self.status_error}
        finally:
            with self._poll_guard:
                self._poll_running = False
                self._poll_cv.notify_all()

    # ------------------------------------------------------------------ 后台监控
    def _monitor_loop(self) -> None:
        while not self._stop.is_set():
            try:
                now = time.time()
                if now - self._last_poll >= 60 and not self._monitor_running:
                    self._last_poll = now
                    threading.Thread(target=self._poll_status, daemon=True).start()
                with self._lock:
                    running = self._monitor_running
                    enabled = bool(self.cfg.get("auto_reconnect_enabled"))
                    due = enabled and self._next_check > 0 and now >= self._next_check
                    arm = enabled and not running and self._next_check <= 0
                if arm and now - self._daemon_watch_at >= 30:
                    # 后台守护托管期间 next_check=0；若守护停止/被卸载，GUI 需自动接管定时检测
                    self._daemon_watch_at = now
                    if not self._daemon_active():
                        delay, _fast = self._schedule_next_check(now)
                        with self._lock:
                            if not self._monitor_running and self._next_check <= 0:
                                self._next_check = now + delay
                        self._emit_monitor()
                if not running and due:
                    self._start_auto_check("monitor")
                if self.online:
                    self._maybe_refresh_traffic_bg()
            except Exception:
                pass
            self._wake.wait(0.35)
            self._wake.clear()

    def _daemon_active(self) -> bool:
        try:
            return bool(_daemon_info().get("running"))
        except Exception:
            return False

    def _start_auto_check(self, reason: str) -> bool:
        if self._daemon_active():
            self._touch_trigger()
            with self._lock:
                self._next_check = 0.0
            return False
        with self._lock:
            if self._monitor_running:
                return False
            self._monitor_running = True
        self._emit_monitor()
        threading.Thread(target=self._auto_check_worker, args=(reason,), daemon=True).start()
        return True

    def _auto_check_worker(self, reason: str) -> None:
        label = {"startup": "启动自动登录", "monitor": "定时检测", "manual": "手动检测"}.get(reason, reason)
        self._log(f"自动任务开始：{label}", "info")
        try:
            result = check_and_recover(
                cfg=self.cfg,
                creds=self._creds(),
                reason=reason,
                log=lambda kind, msg: self._log(msg, kind),
                wifi_connect=(lambda: storage.auto_wifi_connect(str(self.cfg.get("wifi_preferred_ssid") or ""), str(self.cfg.get("wifi_last_ssid") or ""))) if self.cfg.get("auto_wifi") else None,
            )
            detail_text = str(result.get("login_error") or "") + "\n" + str(result.get("message") or "")
            captcha = (result.get("action") == "login" and not result.get("online_after")
                       and ("captcha" in detail_text.lower() or "验证码" in detail_text))
            if result.get("online_after"):
                self._auth_reject_streak = 0
                self._captcha_streak = 0
            elif captcha:
                self._captcha_streak += 1
                self._auth_reject_streak = 0
            elif result.get("action") == "login" and is_auth_rejected(detail_text):
                self._auth_reject_streak += 1
                self._captcha_streak = 0
            else:
                self._auth_reject_streak = 0
                self._captcha_streak = 0
            if result.get("action") == "none" and result.get("online_before"):
                if reason == "startup":
                    self._log("自动登录：当前已在线，无需重复输入账号登录", "success")
                elif reason == "manual":
                    self._log("检测完成：当前已在线，无需登录", "success")
                    self._notify("当前已在线，无需登录", "success")
                else:
                    self._log("检测完成：当前已在线，无需登录", "info")
            elif result.get("action") == "no_credentials":
                self._log("自动任务：" + result.get("message", "未配置可用账号"), "warning")
                if reason in ("manual", "startup"):
                    self._notify(result.get("message", "未配置可用账号"), "warning")
            elif result.get("online_after"):
                self._log("自动登录成功，网络已恢复", "success")
                self._notify("自动重连成功，网络已恢复", "success")
            else:
                self._log(result.get("message") or "自动登录失败", "error")
                self._notify(result.get("message") or "自动登录失败", "error")
            # 同步最新门户状态（必须用操作后的新结果，不能复用在途的旧查询）
            self._poll_status(force=True)
        except Exception as exc:
            self._log("自动任务异常，已跳过本次检测：" + self._friendly(str(exc)), "error")
        finally:
            with self._lock:
                self._monitor_running = False
                if self.cfg.get("auto_reconnect_enabled"):
                    if self._captcha_streak:
                        # 需要验证码：与守护一致暂停 30 / 60 分钟，避免高频重试继续触发风控
                        delay = float(CAPTCHA_PAUSE if self._captcha_streak >= CAPTCHA_PAUSE_AFTER else CAPTCHA_HOLD)
                    elif self._auth_reject_streak:
                        # 凭据被拒：与守护一致使用 10/30/60 分钟退避，不受掉线高频窗口加速
                        delay = float(AUTH_BACKOFF[min(self._auth_reject_streak - 1, len(AUTH_BACKOFF) - 1)])
                    else:
                        delay, _fast = self._schedule_next_check()
                    self._next_check = time.time() + delay
                elif reason == "startup":
                    self._next_check = 0.0
            self._emit_monitor()
            self._emit_state()
            self._sync_tray_tooltip()

    def _wake_monitor_for_credentials(self, immediate: bool = True) -> None:
        """凭据变更后重新排期：守护运行则触发立即检测；GUI 本地监控则提前/重置下次检测时间。"""
        if not self.cfg.get("auto_reconnect_enabled"):
            return
        if self._daemon_active():
            if immediate:
                self._touch_trigger()
            with self._lock:
                self._next_check = 0.0
        elif not self._monitor_running:
            if immediate:
                next_at = time.time() + 1.0
            else:
                delay, _fast = self._schedule_next_check()
                next_at = time.time() + delay
            with self._lock:
                self._next_check = next_at
        self._wake.set()
        self._emit_monitor()

    def _run_startup(self) -> None:
        self._apply_titlebar_theme()
        self._bind_window_events()
        if self.cfg.get("minimize_to_tray"):
            self._start_tray()
        self._log("应用已启动", "info")
        threading.Thread(target=self._startup_worker, daemon=True).start()
        page = os.environ.get("YSUNET_START_PAGE", "")
        if page in ("status", "device", "account", "settings", "about"):
            def jump():
                time.sleep(1.2)
                try:
                    self.window.evaluate_js(f"window.APP && window.APP.go && window.APP.go('{page}')")
                except Exception:
                    pass
            threading.Thread(target=jump, daemon=True).start()

    def _startup_worker(self) -> None:
        info = _daemon_info()
        if info.get("running"):
            # 守护已运行：GUI 不并发执行 WiFi 连接/续租，只同步状态供界面展示
            self._log("后台自动重连服务正在运行：由后台负责检查网络并自动恢复", "success")
            with self._lock:
                self._next_check = 0.0
            self._emit_monitor()
            try:
                self.wifi = storage.wifi_current_ssid()
                self._emit_state()
                self._poll_status()
            except Exception:
                pass
            return
        try:
            if self.cfg.get("auto_wifi") and not self.cfg.get("auto_login"):
                ok, msg = storage.auto_wifi_connect(str(self.cfg.get("wifi_preferred_ssid") or ""), str(self.cfg.get("wifi_last_ssid") or ""))
                self._log(("WiFi：" if ok else "WiFi 连接失败：") + msg, "success" if ok else "warning")
            self.wifi = storage.wifi_current_ssid()
            self._emit_state()
            self._poll_status()
        except Exception:
            pass
        if self.cfg.get("auto_login"):
            if not self._start_auto_check("startup"):
                pass
        else:
            with self._lock:
                if self.cfg.get("auto_reconnect_enabled") and not self._monitor_running:
                    delay, _fast = self._schedule_next_check()
                    self._next_check = time.time() + delay
            self._emit_monitor()

    # ------------------------------------------------------------------ 标题栏主题
    def _is_dark_effective(self) -> bool:
        mode = self.cfg.get("appearance", "dark")
        if mode == "dark":
            return True
        if mode == "light":
            return False
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as key:
                value, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
                return int(value) == 0
        except Exception:
            return True

    def _apply_titlebar_theme(self) -> None:
        if sys.platform != "win32":
            return
        try:
            import ctypes
            dark = self._is_dark_effective()
            hwnd = ctypes.windll.user32.FindWindowW(None, WINDOW_TITLE)
            if not hwnd:
                return
            value = ctypes.c_int(1 if dark else 0)
            ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(value), ctypes.sizeof(value))
            self._titlebar_dark = dark
        except Exception:
            pass

    def shutdown(self) -> None:
        self._really_quit = True
        self._stop.set()
        self._wake.set()
        self._stop_tray()

    # ------------------------------------------------------------------ 系统托盘（最小化到托盘）
    def _tray_info(self) -> tuple[str, list[str]]:
        """托盘提示与右键菜单顶部信息：当前连接账号（姓名）、运营商；校园网账号追加剩余流量。"""
        online = self.online is True
        if online:
            username = str(self.status_data.get("username") or "").strip()
            service = str(self.status_data.get("service_name") or "").strip()
        else:
            username = str(self.cfg.get("username") or "").strip()
            service = str(self.cfg.get("service") or "校园网").strip()
        name = self.account_names.get(username, "")
        who = f"{name}（{username}）" if name and username else (name or username or "未设置")
        state = "已连接" if online else ("未登录" if self.online is False else "检测中")
        traffic = ""
        if "校园网" in (service or ""):
            traffic = str(self.account_traffic.get(username) or "").strip()
        header = [f"{state}：{who}", f"运营商：{service or '—'}"]
        if traffic:
            header.append(f"剩余流量：{traffic}")
        tip = f"YSUNetLogin · {state} · {who} · {service or '—'}"
        if traffic:
            tip += f" · 剩余流量 {traffic}"
        return tip[:127], header

    def _tray_tip(self) -> str:
        return self._tray_info()[0]

    def _cache_account_name(self, username: str, name: str) -> None:
        username, name = str(username or "").strip(), str(name or "").strip()
        if username and name and self.account_names.get(username) != name:
            self.account_names[username] = name
            self._sync_tray_tooltip()

    def _cache_account_traffic(self, username: str, traffic: str) -> None:
        username, traffic = str(username or "").strip(), str(traffic or "").strip()
        if username and traffic and self.account_traffic.get(username) != traffic:
            self.account_traffic[username] = traffic
            self._sync_tray_tooltip()

    @staticmethod
    def _parse_traffic(data: dict) -> str:
        """从门户账户信息中提取剩余流量（校园网自助服务返回的 accountInfo 列表）。"""
        if not isinstance(data, dict):
            return ""
        items = data.get("accountInfo")
        if isinstance(items, list):
            for item in items:
                if not isinstance(item, dict):
                    continue
                title = str(item.get("title") or "")
                if "剩余流量" in title or ("剩余" in title and "流量" in title):
                    val = str(item.get("content") or "").strip()
                    if val:
                        return val[:40]
        for key in ("remainingTraffic", "remainTraffic", "remainingFlow"):
            val = str(data.get(key) or "").strip()
            if val:
                return val[:40]
        return ""

    def _active_service(self) -> str:
        if self.online is True:
            return str(self.status_data.get("service_name") or self.cfg.get("service") or "").strip()
        return str(self.cfg.get("service") or "").strip()

    def _maybe_fetch_account_name(self, username: str) -> None:
        """在线时后台补查门户账户姓名与校园网剩余流量（不阻塞状态轮询）。

        姓名每个账号只查一次；剩余流量仅对「校园网」账号查询，并每 5 分钟刷新一次。
        """
        username = str(username or "").strip()
        if not username or username in self._name_fetching:
            return
        now = time.time()
        need_name = username not in self.account_names
        is_campus = "校园网" in self._active_service()
        last_at = float(self._account_info_at.get(username) or 0.0)
        # 剩余流量：官方流量快照是主数据源；eportal 账户信息仅在官方数据尚未就绪时兜底
        need_traffic = bool(is_campus and not self._official_traffic_fresh(username)
                            and (username not in self.account_traffic
                                 or now - last_at >= TRAFFIC_REFRESH_SECONDS))
        if not (need_name or need_traffic):
            return
        self._name_fetching.add(username)

        def worker() -> None:
            ok = False
            try:
                data = RuijieClient().get_account_info()
                if isinstance(data, dict):
                    ok = True
                    self._cache_account_name(username, str(data.get("name") or ""))
                    traffic = self._parse_traffic(data)
                    if traffic and not self._official_traffic_fresh(username):
                        self._cache_account_traffic(username, traffic)
            except Exception:
                ok = False
            finally:
                now_done = time.time()
                # 成功按正常 5 分钟周期刷新；失败后 60 秒即可重试，不因一次异常等满 5 分钟
                self._account_info_at[username] = (
                    now_done if ok else now_done - max(0.0, TRAFFIC_REFRESH_SECONDS - 60.0))
                self._name_fetching.discard(username)

        threading.Thread(target=worker, daemon=True, name="YSUNetAccountInfo").start()

    def _notify(self, message: str, kind: str = "info") -> None:
        """反馈提示：界面可见时弹 Toast；已隐藏到托盘时同时发托盘气泡，确保用户能看到结果。"""
        self._emit_toast(message, kind)
        if self._hidden_in_tray and self._tray is not None:
            try:
                self._tray.notify("YSUNetLogin", message)
            except Exception:
                pass

    def _bind_window_events(self) -> None:
        if self._window_events_bound or self.window is None:
            return
        try:
            self.window.events.closing += self._on_window_closing
            self.window.events.minimized += self._on_window_minimized
            self._window_events_bound = True
        except Exception:
            pass

    def _on_window_closing(self):
        """开启“最小化到托盘”时，关闭窗口仅隐藏到托盘；真正退出由托盘菜单触发。"""
        if self._really_quit or not self.cfg.get("minimize_to_tray") or self._tray is None:
            return None
        threading.Thread(target=self._hide_to_tray, kwargs={"from_close": True}, daemon=True).start()
        return False  # 取消关闭

    def _on_window_minimized(self):
        if self._really_quit or not self.cfg.get("minimize_to_tray") or self._tray is None:
            return None
        threading.Thread(target=self._hide_to_tray, kwargs={"from_close": False}, daemon=True).start()
        return None

    def _hide_to_tray(self, from_close: bool = False) -> None:
        try:
            w = self.window
            if w is None:
                return
            try:
                w.restore()
            except Exception:
                pass
            w.hide()
            self._hidden_in_tray = True
            if not self._tray_notified and self._tray is not None:
                self._tray_notified = True
                self._tray.notify("YSUNetLogin", "已隐藏到系统托盘：左键点击托盘图标恢复主界面，右键可立即检测或退出。")
            self._log("窗口已隐藏到系统托盘（后台检测与自动重连继续运行）", "info")
        except Exception as exc:
            self._log(f"隐藏到系统托盘失败：{exc}", "warning")

    def _show_from_tray(self) -> None:
        try:
            w = self.window
            if w is None:
                return
            w.show()
            try:
                w.restore()
            except Exception:
                pass
            self._hidden_in_tray = False
            self._sync_tray_tooltip()
            self._log("左键/菜单恢复：已显示主窗口", "info")
            self._emit_toast("已从系统托盘恢复主界面", "success")
        except Exception as exc:
            self._log(f"从系统托盘恢复窗口失败：{exc}", "warning")

    def _tray_check_now(self) -> None:
        self._log("托盘菜单：立即检测并重连", "info")
        if self._daemon_active():
            self._touch_trigger()
            self._log("已通知后台服务立即检测", "info")
            self._emit_monitor()
            self._notify("已通知后台服务立即检测并重连", "info")
            return
        if self._start_auto_check("manual"):
            self._notify("已从托盘发起检测：正在检测网络状态并尝试重连…", "info")
        else:
            self._notify("当前已有自动检测正在进行", "info")

    def _quit_from_tray(self) -> None:
        self._really_quit = True
        self._log("从系统托盘退出程序", "info")
        try:
            if self.window is not None:
                self.window.destroy()
            else:
                self.shutdown()
        except Exception:
            self.shutdown()

    def _start_tray(self) -> bool:
        if self._tray is not None:
            return True
        try:
            icon_path = storage.resource_path("assets/icon.ico")
            t = tray.TrayIcon(icon_path=icon_path, tooltip=self._tray_tip(),
                              on_show=self._show_from_tray, on_check=self._tray_check_now,
                              on_quit=self._quit_from_tray)
            if t.start():
                self._tray = t
                self._tray_notified = False
                self._sync_tray_tooltip()
                return True
            self._log(f"创建系统托盘图标失败：{t.error or '未知原因'}", "warning")
        except Exception as exc:
            self._log(f"创建系统托盘图标失败：{exc}", "warning")
        return False

    def _stop_tray(self) -> None:
        t = self._tray
        self._tray = None
        if t is not None:
            try:
                t.stop()
            except Exception:
                pass

    def _sync_tray_tooltip(self) -> None:
        t = self._tray
        if t is None:
            return
        try:
            tip, header = self._tray_info()
            t.set_tooltip(tip)
            t.set_menu_header(header)
        except Exception:
            pass


class Api:
    """暴露给前端 JS 的接口（window.pywebview.api.*）。"""

    def __init__(self, app: WebApp):
        self._app = app

    # ---- 初始化 -----------------------------------------------------
    def bootstrap(self) -> dict:
        app = self._app
        app._ready = True
        return {
            "version": APP_VERSION,
            "config": app._public_config(),
            "has_password": bool(app.cfg.get("save_password") and app.cfg.get("password")),
            "has_reconnect_password": bool(app.cfg.get("auto_reconnect_password")),
            "saved_accounts": app.store.list_accounts(),
            "state": app._state_payload(),
            "monitor": app._monitor_payload(),
            "traffic": app._traffic_payload(),
            "logs": list(app.logs),
            "config_dir": str(app.store.data_dir),
            "startup_enabled": storage.is_startup_enabled(),
            "daemon": _daemon_info(),
            "accents": [{"id": k, "label": v["label"], "dark": v["dark"], "light": v["light"],
                         "pair_dark": v["pair_dark"], "pair_light": v["pair_light"]}
                        for k, v in ACCENTS.items()],
        }

    # ---- 登录 / 下线 ------------------------------------------------
    def login(self, username: str, password: str, service: str, save_password: bool,
              auto_login: bool, captcha: str | None = None) -> dict:
        app = self._app
        username = str(username or "").strip()
        password = str(password or "")
        service = service if service in storage.SERVICES else "校园网"
        if not username:
            return {"ok": False, "message": "请输入学号或工号"}
        if not password:
            if (app.cfg.get("save_password") and app.cfg.get("password")
                    and username == str(app.cfg.get("username") or "")):
                password = str(app.cfg["password"])
            else:
                saved_pwd = app.store.get_account_password(username)
                if saved_pwd:
                    password = saved_pwd
                else:
                    return {"ok": False, "message": "请输入密码"}
        app.cfg["username"] = username
        app.cfg["service"] = service
        app.cfg["save_password"] = bool(save_password)
        app.cfg["auto_login"] = bool(auto_login)
        app.cfg["password"] = password if save_password else ""
        app._save_cfg()
        if save_password:
            # 勾选记住密码时立即写入账号列表：即使当前未联网/登录失败，账号密码也已安全保存
            app.store.upsert_account(username, password, service)
        # 切换账号：清掉上一个账号的流量缓存，登录成功后立即按新账号重新查询官方流量
        app._reset_traffic_for_account(username)
        app._log(f"正在登录「{service}」· 账号 {mask_account(username)}", "info")
        try:
            client = RuijieClient()
            raw = client.login(username, password, service, captcha=captcha)
            ok = bool(raw.get("success")) if isinstance(raw, dict) else bool(raw)
            if not ok:
                raise RuntimeError("登录失败")
        except Exception as exc:
            raw = str(exc) or type(exc).__name__
            if ("captcha" in raw.lower() or "验证码" in raw) and not captcha:
                app._log("本次登录需要验证码，等待输入", "warning")
                return {"ok": False, "captcha": True, "message": "本次登录触发了安全验证，请输入验证码"}
            msg = app._friendly(raw)
            app._log(f"登录失败：{msg}", "error")
            return {"ok": False, "message": msg, "state": app._state_payload(),
                    "has_password": bool(app.cfg.get("save_password") and app.cfg.get("password")),
                    "saved_accounts": app.store.list_accounts()}
        app.online = True
        app.status_error = ""
        app._auth_reject_streak = 0
        app._captcha_streak = 0
        # 记录本次登录成功账号的凭据（仅内存），未勾选“记住密码”时流量查询仍用新账号
        app._active_creds = (username, password, service)
        app._view_user = ""
        app._reset_traffic_for_account(username)
        app._maybe_refresh_traffic_bg(force=True)
        saved_accounts = app.store.list_accounts()
        app._log(f"登录成功 · {username}（{service}）" + ("，已保存到账号列表" if save_password else ""), "success")
        app._poll_status(force=True)
        # 解除之前的凭据退避后，从当前时刻重新按正常节奏排期（不额外触发一次立即检测）
        app._wake_monitor_for_credentials(immediate=False)
        return {"ok": True, "message": "登录成功，已接入校园网", "state": app._state_payload(),
                "has_password": bool(app.cfg.get("save_password") and app.cfg.get("password")),
                "saved_accounts": saved_accounts}

    def logout(self) -> dict:
        app = self._app
        app._log("正在退出登录…", "info")
        ok, msg = False, ""
        try:
            res = RuijieClient().logout()
            ok = bool(res.get("success")) if isinstance(res, dict) else bool(res)
            msg = str(res.get("message") or "") if isinstance(res, dict) else ""
        except Exception as exc:
            msg = str(exc) or type(exc).__name__
        if ok:
            app.online = False
            app.status_data = {}
            app.status_error = ""
            app._log("已退出校园网登录", "success")
            app._poll_status(force=True)
            return {"ok": True, "message": "已退出校园网登录", "state": app._state_payload()}
        friendly = app._friendly(msg)
        app._log(f"下线失败：{friendly}", "error")
        return {"ok": False, "message": friendly, "state": app._state_payload()}

    # ---- 状态 / 外网 -------------------------------------------------
    def refresh_status(self, quiet: bool = False) -> dict:
        app = self._app
        if not quiet:
            app._log("正在刷新网络状态…", "info")
        res = app._poll_status(force=not quiet)
        if quiet:
            return {"ok": not res.get("error"), "state": app._state_payload()}
        if res.get("online"):
            app._log("状态已更新：已连接", "success")
        elif res.get("error"):
            app._log(f"状态查询失败：{res.get('error')}", "warning")
        else:
            app._log("状态已更新：未登录", "info")
        return {"ok": not res.get("error"), "state": app._state_payload()}

    def check_internet(self) -> dict:
        app = self._app
        app.internet = None
        app._emit_state()
        app._log("正在检测外网连通性…", "info")
        res = storage.check_internet()
        app.internet = res
        if res.get("ok"):
            app._log(f"外网连通正常 · {res['latency_ms']} ms（{res['detail']}）", "success")
        else:
            app._log(f"外网不可达（{res.get('detail')}）", "warning")
        app._emit_state()
        return {"ok": bool(res.get("ok")), "latency_ms": res.get("latency_ms", 0),
                "detail": res.get("detail", ""), "state": app._state_payload()}

    # ---- 设备 / 账户 -------------------------------------------------
    def _parse_device(self, raw: dict) -> dict:
        portal = raw.get("portalOnlineUserInfo", {}) if isinstance(raw, dict) else {}
        online = raw.get("onlineUser", {}) if isinstance(raw, dict) else {}
        if not portal or portal.get("redirectUrl"):
            return {"提示": "当前未登录，无设备信息"}
        d: dict[str, str] = {}
        d["用户名"] = str(portal.get("userName") or portal.get("userId") or "—")
        d["IP 地址"] = str(portal.get("userIp") or "—")
        if portal.get("userIpv6"):
            d["IPv6 地址"] = str(portal["userIpv6"])
        d["MAC 地址"] = str(portal.get("userMac") or "—")
        d["服务"] = str(portal.get("service") or "—")
        if online.get("nodePhysicalLocation"):
            d["接入位置"] = str(online["nodePhysicalLocation"])
        if online.get("authenticationTime"):
            d["登录时间"] = str(online["authenticationTime"])
        if online.get("nodeMac"):
            d["接入设备 MAC"] = str(online["nodeMac"])
        if online.get("isGuest") is not None:
            d["访客用户"] = "是" if online.get("isGuest") else "否"
        if portal.get("loginType"):
            d["登录方式"] = LOGIN_TYPE_MAP.get(str(portal["loginType"]), f"类型 {portal['loginType']}")
        if portal.get("vlanId"):
            d["VLAN ID"] = str(portal["vlanId"])
        if portal.get("ssid"):
            d["WiFi 名称"] = str(portal["ssid"])
        if portal.get("apMac"):
            d["无线接入点 MAC"] = str(portal["apMac"])
        if portal.get("portalIp") and str(portal.get("portalIp")) != "0.0.0.0":
            d["登录服务器 IP"] = str(portal["portalIp"])
        if portal.get("welcomeTip"):
            d["欢迎语"] = str(portal["welcomeTip"])
        return d

    def refresh_device(self) -> dict:
        app = self._app
        app._log("正在获取在线设备信息…", "info")
        try:
            client = RuijieClient()
            ok, info = client.check_login_status()
            raw = info if ok and isinstance(info, dict) else None
        except Exception as exc:
            msg = app._friendly(str(exc))
            app._log(f"设备信息获取失败：{msg}", "error")
            return {"ok": False, "data": {"提示": "获取失败：" + msg}, "message": msg}
        data = self._parse_device(raw) if raw else {"提示": "当前未登录，无设备信息"}
        if "提示" in data:
            app._log(data["提示"], "warning")
        else:
            app._log("设备信息已更新", "success")
        return {"ok": "提示" not in data, "data": data}

    @staticmethod
    def _parse_online_devices(result: dict) -> dict:
        devices = []
        for d in (result.get("devices") or []):
            if not isinstance(d, dict):
                continue
            devices.append({
                "uuid": str(d.get("onlineUserUuid") or ""),
                "name": str(d.get("deviceName") or "未知设备"),
                "type": str(d.get("deviceType") or "设备"),
                "ip": str(d.get("userIpv4") or d.get("userIpv6") or "—"),
                "mac": str(d.get("userMac") or "—"),
                "access_time": str(d.get("accessTime") or "—"),
                "duration": str(d.get("onlineDuration") or "—"),
                "is_current": bool(d.get("is_current")),
            })
        return {"devices": devices, "current_ip": str(result.get("current_ip") or "")}

    def refresh_other_devices(self) -> dict:
        app = self._app
        app._log("正在查询在线设备列表…", "info")
        try:
            res = RuijieClient().get_online_devices()
        except Exception as exc:
            msg = app._friendly(str(exc))
            app._log(f"在线设备列表获取失败：{msg}", "error")
            return {"ok": False, "devices": [], "message": msg}
        if not res.get("ok"):
            msg = app._friendly(res.get("message") or "获取失败")
            app._log(f"在线设备列表获取失败：{msg}", "warning")
            return {"ok": False, "devices": [], "message": msg}
        parsed = self._parse_online_devices(res)
        others = [d for d in parsed["devices"] if not d["is_current"]]
        app._log(f"在线设备：本机 1 台，其他 {len(others)} 台", "success")
        return {"ok": True, **parsed, "message": ""}

    def _kick_devices(self, uuids=None, others_only: bool = True) -> dict:
        app = self._app
        app._log("正在下线其他设备…" if others_only else "正在下线指定设备…", "info")
        try:
            res = RuijieClient().kick_online_devices(uuids)
        except Exception as exc:
            msg = app._friendly(str(exc))
            app._log(f"下线失败：{msg}", "error")
            return {"ok": False, "devices": [], "message": msg}
        if not res.get("ok"):
            msg = app._friendly(res.get("message") or "下线失败")
            app._log(f"下线失败：{msg}", "warning")
            return {"ok": False, "devices": [], "message": msg}
        parsed = self._parse_online_devices(res)
        app._log(res.get("message") or "已下线其他设备", "success")
        return {"ok": True, **parsed, "message": res.get("message") or "已下线其他设备"}

    def kick_device(self, uuid: str) -> dict:
        uuid = str(uuid or "").strip()
        if not uuid:
            return {"ok": False, "devices": [], "message": "缺少设备标识"}
        return self._kick_devices([uuid], others_only=False)

    def kick_other_devices(self) -> dict:
        return self._kick_devices(None, others_only=True)

    def refresh_account(self) -> dict:
        app = self._app
        app._log("正在获取账户信息…", "info")
        info, err, timeout = None, "", False
        executor = ThreadPoolExecutor(max_workers=1)
        try:
            fut = executor.submit(lambda: RuijieClient().get_account_info())
            info = fut.result(timeout=15)
        except FuturesTimeout:
            timeout = True
        except Exception as exc:
            err = str(exc) or type(exc).__name__
        finally:
            executor.shutdown(wait=False)
        if timeout:
            msg = "获取超时，请检查网络连接"
            app._log("账户信息获取超时", "warning")
            return {"ok": False, "data": {"提示": msg}, "message": msg}
        if err:
            msg = app._friendly(err)
            app._log(f"账户信息获取失败：{msg}", "error")
            return {"ok": False, "data": {"提示": "获取失败：" + msg}, "message": msg}
        data = info if isinstance(info, dict) else {"提示": "暂无账户信息"}
        if "提示" not in data and data.get("name"):
            uname = str(app.status_data.get("username") or app.cfg.get("username") or "")
            app._cache_account_name(uname, str(data.get("name") or ""))
        app._log("账户信息已更新", "success" if "提示" not in data else "warning")
        return {"ok": "提示" not in data, "data": data}

    # ---- WiFi（不限 SSID） -------------------------------------------
    def get_wifi(self) -> dict:
        app = self._app
        snap = storage.wifi_snapshot(str(app.cfg.get("wifi_preferred_ssid") or ""))
        app.wifi = snap.get("ssid") or ""
        if app.wifi and app.cfg.get("wifi_last_ssid") != app.wifi:
            app.cfg["wifi_last_ssid"] = app.wifi
            app._save_cfg()
        app._emit_state()
        return {"ok": True, **snap}

    def connect_wifi(self, ssid: str | None = None) -> dict:
        app = self._app
        target = str(ssid or "").strip()
        if not target:
            target = storage.choose_wifi_target(str(app.cfg.get("wifi_preferred_ssid") or ""),
                                                storage.wifi_profiles(), app.wifi)
        if not target:
            return {"ok": False, "message": "请选择要连接的 WiFi（系统尚未保存任何 WiFi 配置）", "ssid": app.wifi}
        app._log(f"正在连接 WiFi：{target}…", "info")
        ok, msg = storage.wifi_connect(target)
        app._log(("WiFi：" if ok else "WiFi 连接失败：") + msg, "success" if ok else "error")
        if ok:
            app.cfg["wifi_preferred_ssid"] = target
            app.cfg["wifi_last_ssid"] = target
            app._save_cfg()
        app.wifi = storage.wifi_current_ssid()
        app._emit_state()
        snap = storage.wifi_snapshot(str(app.cfg.get("wifi_preferred_ssid") or ""))
        return {"ok": ok, "message": msg, "ssid": app.wifi, **snap}

    def set_wifi_preferred(self, ssid: str) -> dict:
        app = self._app
        ssid = str(ssid or "").strip()
        if ssid and ssid.lower() not in [p.lower() for p in storage.wifi_profiles()]:
            return {"ok": False, "message": f"系统未保存 WiFi 配置：{ssid}"}
        app.cfg["wifi_preferred_ssid"] = ssid
        ok = app._save_cfg()
        app._log("首选 WiFi 已设置为：" + (ssid or "自动选择（当前或已保存的最优网络）"))
        return {"ok": ok, "preferred": ssid, "config": app._public_config()}

    # ---- 设置 --------------------------------------------------------
    def set_appearance(self, value: str) -> dict:
        app = self._app
        if value not in ("dark", "light", "system"):
            return {"ok": False}
        app.cfg["appearance"] = value
        app._save_cfg()
        app._apply_titlebar_theme()
        return {"ok": True, "appearance": value}

    def set_accent(self, accent_id: str) -> dict:
        app = self._app
        if accent_id not in ACCENTS:
            return {"ok": False}
        app.cfg["accent"] = accent_id
        app._save_cfg()
        return {"ok": True, "accent": accent_id}

    def set_auto_wifi(self, enabled: bool) -> dict:
        app = self._app
        app.cfg["auto_wifi"] = bool(enabled)
        ok = app._save_cfg()
        app._log("掉线时自动恢复 WiFi（有线优先，不限热点名称）：" + ("已启用" if app.cfg["auto_wifi"] else "已关闭"))
        return {"ok": ok, "auto_wifi": app.cfg["auto_wifi"]}

    def save_reconnect(self, payload: dict) -> dict:
        app = self._app
        app._auth_reject_streak = 0
        app._captcha_streak = 0
        payload = payload if isinstance(payload, dict) else {}
        try:
            interval = int(float(payload.get("interval", 5)))
        except Exception:
            interval = 5
        interval = max(1, min(60, interval))
        app.cfg["auto_reconnect_enabled"] = bool(payload.get("enabled"))
        app.cfg["auto_reconnect_interval"] = interval
        app.cfg["auto_reconnect_use_saved_account"] = bool(payload.get("use_saved", True))
        app.cfg["auto_reconnect_username"] = str(payload.get("username") or "").strip()
        if payload.get("password"):
            app.cfg["auto_reconnect_password"] = str(payload.get("password"))
        app.cfg["auto_reconnect_service"] = (payload.get("service")
                                             if payload.get("service") in storage.SERVICES else "校园网")
        # v1.1.3：掉线时间点高频检测配置
        if "drop_points" in payload:
            app.cfg["drop_points"] = schedule.points_text(payload.get("drop_points"))
        try:
            wmin = int(float(payload.get("drop_window_minutes", app.cfg.get("drop_window_minutes", schedule.DEFAULT_WINDOW_MINUTES))))
        except Exception:
            wmin = schedule.DEFAULT_WINDOW_MINUTES
        app.cfg["drop_window_minutes"] = max(schedule.MIN_WINDOW_MINUTES, min(schedule.MAX_WINDOW_MINUTES, wmin))
        try:
            fast = int(float(payload.get("drop_fast_seconds", app.cfg.get("drop_fast_seconds", schedule.DEFAULT_FAST_SECONDS))))
        except Exception:
            fast = schedule.DEFAULT_FAST_SECONDS
        app.cfg["drop_fast_seconds"] = max(schedule.MIN_FAST_SECONDS, min(schedule.MAX_FAST_SECONDS, fast))
        ok = app._save_cfg()
        daemon_active = app._daemon_active()
        with app._lock:
            if app.cfg["auto_reconnect_enabled"]:
                if not app._monitor_running and not daemon_active:
                    delay, _fast = app._schedule_next_check()
                    app._next_check = time.time() + delay
                elif daemon_active:
                    app._next_check = 0.0
            else:
                if not app._monitor_running:
                    app._next_check = 0.0
        if daemon_active:
            app._touch_trigger()
        app._wake.set()
        state = "已启用" if app.cfg["auto_reconnect_enabled"] else "已关闭"
        pts = schedule.parse_time_points(app.cfg.get("drop_points"))
        drop_note = (f" · 掉线前后加密检测 {len(pts)} 个时间点（前后 ±{app.cfg['drop_window_minutes']} 分钟，每 "
                     f"{app.cfg['drop_fast_seconds']} 秒检查一次）") if pts and app.cfg["drop_window_minutes"] > 0 else " · 掉线前后加密检测未启用"
        app._log(f"自动重连{state} · 检测间隔 {interval} 分钟 · 运营商 {app.cfg['auto_reconnect_service']}{drop_note}")
        app._emit_monitor()
        return {"ok": ok, "monitor": app._monitor_payload(),
                "has_reconnect_password": bool(app.cfg.get("auto_reconnect_password")),
                "config": app._public_config()}

    def run_monitor_now(self) -> dict:
        app = self._app
        if app._daemon_active():
            app._touch_trigger()
            app._log("已通知后台服务立即检测并重连", "info")
            return {"ok": True, "started": True, "message": "已通知后台服务立即检测"}
        if app._monitor_running:
            return {"ok": False, "started": False, "message": "已有自动检测正在进行"}
        started = app._start_auto_check("manual")
        return {"ok": started, "started": started,
                "message": "已开始检测" if started else "无法启动检测"}

    # ---- 无人值守守护 -------------------------------------------------
    def daemon_status(self) -> dict:
        app = self._app
        info = _daemon_info()
        if app.service_sync_enabled:
            if info.get("installed"):
                if not app.cfg.get("daemon_enabled"):
                    # 守护可能刚由提权子进程安装：重新读取磁盘配置（daemon_enabled/auto_wifi 已由安装器写回）
                    try:
                        fresh = app.store.load()
                        if fresh.get("daemon_enabled"):
                            app.cfg = fresh
                    except Exception:
                        pass
            elif app.cfg.get("daemon_enabled"):
                # 卸载后清除内存与磁盘上的旧标记，避免下次保存又把凭据镜像回服务目录
                app.cfg["daemon_enabled"] = False
                try:
                    app.store.save(app.cfg)
                except Exception:
                    pass
        return {"ok": True, "daemon": info}

    def install_daemon(self) -> dict:
        app = self._app
        info = _daemon_info()
        if info.get("installed") and info.get("running") and info.get("config_ok", True):
            return {"ok": True, "pending": False, "message": "后台自动重连服务已安装并正在运行", "daemon": info}
        job_id = uuid.uuid4().hex
        if not _launch_elevated("--install-service", job_id, str(app.store.data_dir)):
            msg = "未获得管理员权限（可能取消了系统确认窗口），安装未执行"
            app._log(msg, "warning")
            return {"ok": False, "message": msg, "daemon": info}
        app._log("正在请求管理员权限安装后台自动重连，请在系统弹出的确认窗口中点击“是”，执行结果会自动反馈", "info")
        return {"ok": True, "pending": True, "job_id": job_id, "action": "install",
                "message": "请在系统弹出的确认窗口中点击“是”；完成后会自动显示安装结果并刷新状态",
                "daemon": info}

    def uninstall_daemon(self) -> dict:
        app = self._app
        info = _daemon_info()
        if not info.get("installed") and not info.get("orphan_running"):
            return {"ok": True, "pending": False, "message": "后台自动重连当前未安装，无需卸载",
                    "daemon": info}
        job_id = uuid.uuid4().hex
        if not _launch_elevated("--uninstall-service", job_id, str(app.store.data_dir)):
            msg = "未获得管理员权限（可能取消了系统确认窗口），卸载未执行"
            app._log(msg, "warning")
            return {"ok": False, "message": msg, "daemon": info}
        app._log("正在请求管理员权限卸载后台自动重连，请在系统弹出的确认窗口中点击“是”，执行结果会自动反馈", "info")
        return {"ok": True, "pending": True, "job_id": job_id, "action": "uninstall",
                "message": "请在系统弹出的确认窗口中点击“是”；完成后会自动显示卸载结果并刷新状态",
                "daemon": info}

    def daemon_action(self, job_id: str) -> dict:
        """轮询提权子进程回传的安装/卸载结果（按 job_id 匹配，忽略历史结果）。"""
        app = self._app
        job_id = str(job_id or "").strip()
        try:
            from . import daemon
            res = daemon.read_action_result(job_id)
        except Exception:
            res = None
        if not res:
            return {"state": "pending"}
        ok = bool(res.get("ok"))
        action = str(res.get("action") or "")
        message = str(res.get("message") or "")
        if job_id and getattr(app, "_action_logged_job", "") != job_id:
            app._action_logged_job = job_id
            label = "安装后台自动重连" if action == "install" else "卸载后台自动重连"
            app._log(f"{label}{'成功' if ok else '失败'}：{message}", "success" if ok else "error")
            if action == "uninstall" and ok:
                try:
                    app.cfg["daemon_enabled"] = False
                    app.store.save(app.cfg)
                except Exception:
                    pass
            elif action == "install" and ok and app.service_sync_enabled:
                try:
                    fresh = app.store.load()
                    if fresh.get("daemon_enabled"):
                        app.cfg = fresh
                except Exception:
                    pass
        return {"state": "done", "ok": ok, "action": action, "message": message}

    def set_startup(self, enabled: bool) -> dict:
        app = self._app
        ok, msg = storage.set_startup_enabled(bool(enabled))
        if ok:
            app.cfg["startup_enabled"] = bool(enabled)
            app._save_cfg()
            text = "开机自动启动已" + ("启用" if enabled else "关闭")
            app._log(text, "success")
            return {"ok": True, "enabled": bool(enabled), "message": text}
        app._log(f"设置开机自启失败：{msg}", "error")
        return {"ok": False, "enabled": storage.is_startup_enabled(), "message": "无法写入开机启动项"}

    def set_minimize_to_tray(self, enabled: bool) -> dict:
        app = self._app
        enabled = bool(enabled)
        if enabled:
            if app._tray is None:
                app.cfg["minimize_to_tray"] = True
                if not app._start_tray():
                    app.cfg["minimize_to_tray"] = False
                    msg = "无法创建系统托盘图标，已保持关闭"
                    app._log(msg, "error")
                    return {"ok": False, "enabled": False, "config": app._public_config(), "message": msg}
            app.cfg["minimize_to_tray"] = True
            ok = app._save_cfg()
            app._log("最小化到系统托盘：已启用（最小化或关闭窗口时隐藏到托盘）", "success")
            return {"ok": ok, "enabled": True, "config": app._public_config(),
                    "message": "已启用：最小化或关闭窗口时将隐藏到系统托盘，可从托盘图标恢复或退出"}
        app.cfg["minimize_to_tray"] = False
        ok = app._save_cfg()
        app._stop_tray()
        app._log("最小化到系统托盘：已关闭", "info")
        return {"ok": ok, "enabled": False, "config": app._public_config(),
                "message": "已关闭：最小化与关闭窗口恢复正常行为"}

    def get_saved_account(self, reveal: bool = False) -> dict:
        app = self._app
        has_pwd = bool(app.cfg.get("save_password") and app.cfg.get("password"))
        return {
            "username": str(app.cfg.get("username") or ""),
            "service": str(app.cfg.get("service") or "校园网"),
            "has_password": has_pwd,
            "save_password": bool(app.cfg.get("save_password")),
            "auto_login": bool(app.cfg.get("auto_login")),
            "password": str(app.cfg.get("password") or "") if (reveal and has_pwd) else "",
            "accounts": app.store.list_accounts(),
        }

    def list_saved_accounts(self) -> dict:
        app = self._app
        return {"ok": True, "accounts": app.store.list_accounts()}

    def save_account(self, username: str, password: str, service: str = "校园网") -> dict:
        """添加/更新已保存账号（纯本地加密保存，不联网、不要求当前已连接校园网）。"""
        app = self._app
        uname = str(username or "").strip()
        pwd = str(password or "")
        svc = service if service in storage.SERVICES else "校园网"
        if not uname:
            return {"ok": False, "message": "请输入学号或工号", "accounts": app.store.list_accounts()}
        existing = app.store.get_account(uname)
        if not pwd:
            if existing and existing.get("password"):
                pwd = str(existing["password"])
            else:
                return {"ok": False, "message": "请输入密码", "accounts": app.store.list_accounts()}
        if not app.store.upsert_account(uname, pwd, svc):
            return {"ok": False, "message": "保存失败：账号密码加密保存时出错", "accounts": app.store.list_accounts()}
        if app.cfg.get("save_password") and str(app.cfg.get("username") or "") == uname:
            app.cfg["password"] = pwd
            app.cfg["service"] = svc
            app._save_cfg()
        app._log(f"已保存账号 {mask_account(uname)}（{svc}），无需连接校园网即可保存", "success")
        app._auth_reject_streak = 0
        app._captcha_streak = 0
        app._wake_monitor_for_credentials()
        return {"ok": True, "message": f"已保存账号 {uname}（{svc}），可在登录中心直接切换使用",
                "accounts": app.store.list_accounts(),
                "has_password": bool(app.cfg.get("save_password") and app.cfg.get("password"))}

    def delete_saved_account(self, username: str) -> dict:
        app = self._app
        uname = str(username or "").strip()
        if not uname:
            return {"ok": False, "message": "缺少要删除的账号", "accounts": app.store.list_accounts()}
        existed = app.store.get_account(uname) is not None
        ok = app.store.delete_account(uname)
        if ok and app.cfg.get("save_password") and str(app.cfg.get("username") or "") == uname:
            app.cfg["save_password"] = False
            app.cfg["password"] = ""
            app._save_cfg()
        if ok:
            app._log(f"已从保存的账号中移除 {mask_account(uname)}", "success")
            if existed:
                # 删除账号后立即解除“凭据被拒”退避并通知守护/本地监控换号重试，避免继续等 60 分钟
                app._auth_reject_streak = 0
                app._captcha_streak = 0
                if app._view_user == uname:
                    app._view_user = ""
                app._wake_monitor_for_credentials()
        return {"ok": bool(ok), "message": "已删除保存的账号" if ok else "删除失败",
                "accounts": app.store.list_accounts(),
                "has_password": bool(app.cfg.get("save_password") and app.cfg.get("password")),
                "config": app._public_config()}

    def clear_saved(self) -> dict:
        app = self._app
        # 先清空账号列表再保存配置，确保凭据同步解析不到旧账号、不会把已删除凭据写回服务目录
        app.store.clear_accounts()
        app._view_user = ""
        app._active_creds = None
        for key in ("username", "password", "save_password", "auto_login"):
            app.cfg[key] = "" if key in ("username", "password") else False
        ok = app._save_cfg()
        app._log("已清除保存的账号与密码", "success")
        app._auth_reject_streak = 0
        app._captcha_streak = 0
        app._wake_monitor_for_credentials()
        return {"ok": ok, "config": app._public_config(), "has_password": False, "accounts": []}

    # ---- 流量用量（官方自助服务 + 本机采样 + 加油包） -----------------
    def get_traffic(self) -> dict:
        app = self._app
        data = app._traffic_payload()
        if not data["snapshot"].get("ok") and app.online is not False and not app.traffic_error:
            app._maybe_refresh_traffic_bg()
        data["ok"] = True
        return data

    def select_account(self, username: str) -> dict:
        """切换流量查询与展示账号：立即用该已保存账号的凭据查询官方流量，不需要先重新登录网络。"""
        app = self._app
        uname = str(username or "").strip()
        acc = app.store.get_account(uname)
        if not acc or not acc.get("password"):
            data = app._traffic_payload()
            data.update({"ok": False, "message": "该账号未保存密码，无法查询官方流量"})
            return data
        app._view_user = uname
        app.traffic_state = {}
        app.traffic_error = ""
        app._traffic_at = 0.0
        app._traffic_try_at = 0.0
        app._traffic_pending = False
        app.account_traffic.clear()
        data = dict(app._refresh_traffic(wait=True))
        ok = bool(data.get("snapshot", {}).get("ok")) and not data.get("error")
        data["ok"] = ok
        data["message"] = (f"流量用量已切换为账号 {uname} 的官方数据" if ok
                           else (data.get("error") or "查询新账号流量失败"))
        app._log(f"切换流量查询账号为 {mask_account(uname)}：" + ("成功" if ok else data["message"]),
                 "success" if ok else "warning")
        return data

    def refresh_traffic(self) -> dict:
        app = self._app
        data = app._refresh_traffic(wait=True)
        data = dict(data)
        ok = bool(data.get("snapshot", {}).get("ok")) and not data.get("error")
        data["ok"] = ok
        data["message"] = "官方流量数据已更新" if ok else (data.get("error") or "查询官方流量失败")
        if ok:
            app._log("官方流量数据已更新：" + str(data["snapshot"].get("scope_label") or ""), "success")
        else:
            app._log("官方流量查询失败：" + str(data.get("message") or ""), "warning")
        return data

    def save_traffic_settings(self, payload: dict) -> dict:
        app = self._app
        payload = payload if isinstance(payload, dict) else {}
        tiers = traffic.parse_tiers(payload.get("tiers") or traffic.DEFAULT_TIERS)
        if not tiers:
            data = app._traffic_payload()
            data.update({"ok": False, "message": "阈值格式无效：请填写如 20%,10%,5% 或 10GB,5GB,1GB"})
            return data
        app.cfg["traffic_alert_enabled"] = bool(payload.get("enabled"))
        app.cfg["traffic_alert_tiers"] = ",".join(t["raw"] for t in tiers)
        try:
            val = float(payload.get("interval", traffic.DEFAULT_CHECK_INTERVAL))
        except Exception:
            val = float(traffic.DEFAULT_CHECK_INTERVAL)
        # 兼容前端传分钟（3–60）或秒（180–3600）：>120 视为秒
        seconds = val if val > 120 else val * 60
        app.cfg["traffic_check_interval"] = int(max(traffic.MIN_CHECK_INTERVAL,
                                                    min(traffic.MAX_CHECK_INTERVAL, round(seconds))))
        ok = app._save_cfg()
        # 新间隔立即生效：清零上次尝试时间，让下一轮监控按新间隔决定是否查询
        app._traffic_try_at = 0.0
        app._log("流量阶梯预警设置已保存：" + ("已启用" if app.cfg["traffic_alert_enabled"] else "已关闭")
                 + f"（阈值 {app.cfg['traffic_alert_tiers']}，每 {app.cfg['traffic_check_interval'] // 60} 分钟查询）",
                 "success" if ok else "error")
        data = app._traffic_payload()
        data.update({"ok": bool(ok), "message": "流量预警设置已保存" if ok else "流量预警设置保存失败"})
        return data

    def use_traffic_package(self, uuid: str) -> dict:
        app = self._app
        with app._lock:
            if app._pkg_busy:
                data = app._traffic_payload()
                data.update({"ok": False, "message": "正在处理上一次加油包请求，请稍候"})
                return data
            app._pkg_busy = True
        try:
            user, pwd, _svc = app._traffic_creds()
            ok, msg, detail = traffic.use_package(dict(app.cfg), user, pwd, str(uuid or ""))
            app._log(f"流量加油包：{msg}", "success" if ok else "warning")
            # 成功或结果不确定（已调用官方写接口）都强制刷新总览，便于确认是否到账
            if ok or (isinstance(detail, dict) and detail.get("submitted")):
                app._traffic_at = 0.0
                app._refresh_traffic()
        finally:
            with app._lock:
                app._pkg_busy = False
        data = app._traffic_payload()
        data.update({"ok": bool(ok), "message": msg})
        return data

    def open_path(self, kind: str, target: str = "") -> dict:
        app = self._app
        try:
            if kind == "config":
                os.startfile(str(app.store.data_dir))
                return {"ok": True}
            if kind == "url" and str(target).startswith(("http://", "https://")):
                webbrowser.open(str(target))
                return {"ok": True}
        except Exception as exc:
            return {"ok": False, "message": str(exc)}
        return {"ok": False}

    def clear_logs(self) -> dict:
        self._app.logs.clear()
        return {"ok": True}


def _pick_web_index() -> str:
    web_dir = Path(storage.resource_path("web"))
    return str(web_dir / "index.html")


def _fit_window_size(default_width: int = 1240, default_height: int = 820) -> tuple[int, int]:
    """按主屏工作区计算初始窗口尺寸（逻辑像素），避免在 1366×768 或高缩放屏上超出屏幕。"""
    try:
        import ctypes
        from ctypes import wintypes

        class _Rect(ctypes.Structure):
            _fields_ = [("left", wintypes.LONG), ("top", wintypes.LONG),
                        ("right", wintypes.LONG), ("bottom", wintypes.LONG)]

        user32 = ctypes.windll.user32
        user32.SetProcessDPIAware()
        rect = _Rect()
        if not user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(rect), 0):
            return default_width, default_height
        scale = 1.0
        try:
            dpi = int(ctypes.windll.user32.GetDpiForSystem())
            if dpi > 0:
                scale = dpi / 96.0
        except Exception:
            try:
                hdc = user32.GetDC(0)
                dpi = int(ctypes.windll.gdi32.GetDeviceCaps(hdc, 88))
                user32.ReleaseDC(0, hdc)
                if dpi > 0:
                    scale = dpi / 96.0
            except Exception:
                scale = 1.0
        avail_w = int((rect.right - rect.left) / scale)
        avail_h = int((rect.bottom - rect.top) / scale)
        if avail_w < 800 or avail_h < 560:
            return default_width, default_height
        width = max(900, min(default_width, avail_w - 32))
        height = max(600, min(default_height, avail_h - 32))
        return width, height
    except Exception:
        return default_width, default_height


def _ensure_utf8_stdio() -> None:
    """重定向日志时统一使用 UTF-8，避免中文提示写入日志出现乱码。"""
    for name in ("stdout", "stderr"):
        stream = getattr(sys, name, None)
        try:
            if stream is not None and hasattr(stream, "reconfigure"):
                stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def _free_http_port() -> int:
    """为本地静态页面服务选择空闲端口。

    pywebview 在 private_mode=False 时默认使用固定端口 42001；若旧版本实例仍在运行，
    Windows 的地址复用会让新窗口加载到旧实例的页面。改为每次启动前探测空闲端口，
    避免多实例 / 新旧版本并存时页面与后端版本错配。
    """
    try:
        import socket as _socket
        with _socket.socket(_socket.AF_INET, _socket.SOCK_STREAM) as sock:
            sock.bind(("127.0.0.1", 0))
            port = int(sock.getsockname()[1])
            if port > 0:
                return port
    except Exception:
        pass
    import random
    return random.randint(49152, 60000)


_GUI_MUTEX_HANDLE = None


def _acquire_gui_instance() -> bool:
    """GUI 单实例互斥：已有实例在运行时激活其窗口并返回 False。"""
    global _GUI_MUTEX_HANDLE
    if sys.platform != "win32":
        return True
    try:
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateMutexW.restype = wintypes.HANDLE
        handle = kernel32.CreateMutexW(None, False, "Local\\YSUNetLogin-GUI")
        if handle and ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
            kernel32.CloseHandle(handle)
            try:
                user32 = ctypes.windll.user32
                hwnd = user32.FindWindowW(None, WINDOW_TITLE)
                if hwnd:
                    user32.ShowWindow(hwnd, 9)  # SW_RESTORE
                    user32.SetForegroundWindow(hwnd)
            except Exception:
                pass
            return False
        _GUI_MUTEX_HANDLE = handle
        return True
    except Exception:
        return True


def main() -> None:
    _ensure_utf8_stdio()
    if not _acquire_gui_instance():
        try:
            import ctypes
            ctypes.windll.user32.MessageBoxW(
                None, "YSUNetLogin 已在运行，请切换到已打开的窗口（或从托盘图标打开）。\n"
                      "同一时间只允许运行一个程序，避免多个窗口同时修改账号与配置。",
                WINDOW_TITLE, 0x40)
        except Exception:
            pass
        return
    app = WebApp()
    icon = storage.resource_path("assets/icon.ico")
    win_w, win_h = _fit_window_size()
    window = webview.create_window(
        WINDOW_TITLE,
        url=_pick_web_index(),
        js_api=Api(app),
        width=win_w,
        height=win_h,
        min_size=(min(1080, win_w), min(680, win_h)),
        background_color="#070D1A",
        text_select=False,
    )
    app.window = window
    app._stop.clear()
    threading.Thread(target=app._monitor_loop, daemon=True).start()
    try:
        webview.start(func=app._run_startup, debug=bool(os.environ.get("YSUNET_DEBUG")), private_mode=False,
                      http_port=_free_http_port(),
                      storage_path=str(app.store.data_dir / "webview"),
                      icon=icon if os.path.exists(icon) else None)
    finally:
        app.shutdown()


if __name__ == "__main__":
    main()
