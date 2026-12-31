"""无人值守守护进程（v1.2.0）：开机自启、三态探测、物理有线优先 / SSID 无关恢复、退避重试、看门狗。

- SYSTEM 计划任务常驻运行，周期内探测与恢复网络（支持有线优先、任意已保存 WiFi、失败分级退避、验证码暂停）；
- 计划任务失败自动重启 + 看门狗（心跳过期重启）；支持按掉线时间点列表前后窗口切换高频检测；
- 安装/卸载通过提权子进程执行并写回 daemon_action.json，卸载会校验任务删除并清理服务目录；
- 服务目录凭据使用机器作用域 DPAPI 加密，ACL 仅 SYSTEM / Administrators / 调用者用户 SID；
- 流量用量由 GUI 通过官方自助服务查询，守护不发起外部通知。
"""

from __future__ import annotations

import ctypes
import json
import os
import random
import re
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

from . import network, schedule, storage
from .automation import (AUTH_BACKOFF, CAPTCHA_HOLD, CAPTCHA_PAUSE, CAPTCHA_PAUSE_AFTER,
                         check_and_recover, is_auth_rejected, mask_account, pick_account)

DAEMON_TASK = "YSUNetLogin-Daemon"
WATCHDOG_TASK = "YSUNetLogin-Watchdog"
VERSION = "1.2.0"
BACKOFF = [5, 30, 120, 600]
NO_CRED_DELAY = 600               # 无可用凭据：10 分钟后再试，保存凭据后可手动触发
CYCLE_BUDGET = 90
HEARTBEAT_STALE = 90
_JSON_LOCK = threading.Lock()
_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0
_MUTEX_NAME = "Global\\YSUNetLoginDaemon_v11"


# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------
def is_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def _sd() -> Path:
    return storage.service_dir()


def _logs_dir() -> Path:
    d = _sd() / "logs"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _read_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _write_json(path: Path, data: dict) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        with _JSON_LOCK:
            tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
            os.replace(tmp, path)
    except Exception:
        pass


def _append_log(level: str, message: str, extra: dict | None = None) -> None:
    entry = {"ts": datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "level": level, "msg": str(message)}
    if extra:
        entry.update(extra)
    try:
        d = _logs_dir()
        day = datetime.now().strftime("%Y%m%d")
        path = d / f"daemon-{day}.jsonl"
        # 单文件超过 5MB 切分
        try:
            if path.exists() and path.stat().st_size > 5 * 1024 * 1024:
                path.replace(d / f"daemon-{day}-{int(time.time())}.jsonl")
        except Exception:
            pass
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
        for old in sorted(d.glob("daemon-*.jsonl"))[:-20]:
            try:
                old.unlink()
            except Exception:
                pass
    except Exception:
        pass


def _decode(data: bytes) -> str:
    for enc in ("gbk", "utf-8"):
        try:
            return data.decode(enc)
        except Exception:
            pass
    return data.decode("utf-8", "ignore")


def _task_exists(name: str) -> bool:
    try:
        res = subprocess.run(["schtasks", "/Query", "/TN", name], capture_output=True, timeout=12,
                             creationflags=_NO_WINDOW)
        return res.returncode == 0
    except Exception:
        return False


def _run_schtasks(args: list[str], timeout: float = 25) -> tuple[bool, str]:
    try:
        res = subprocess.run(["schtasks", *args], capture_output=True, timeout=timeout, creationflags=_NO_WINDOW)
        return res.returncode == 0, _decode((res.stdout or b"") + b"\n" + (res.stderr or b"")).strip()[:300]
    except Exception as exc:
        return False, str(exc)


def _powershell_exe() -> str:
    ps = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32",
                      "WindowsPowerShell", "v1.0", "powershell.exe")
    return ps if os.path.exists(ps) else "powershell"


def _run_powershell(script: str, timeout: float = 90) -> tuple[bool, str]:
    path = Path(os.environ.get("TEMP", str(Path.home()))) / f"ysunet_task_{os.getpid()}_{int(time.time())}.ps1"
    try:
        path.write_text(script, encoding="utf-8-sig")
        res = subprocess.run([_powershell_exe(), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                              "-File", str(path)], capture_output=True, timeout=timeout, creationflags=_NO_WINDOW)
        out = _decode((res.stdout or b"") + b"\n" + (res.stderr or b"")).strip()
        return res.returncode == 0, out[-400:]
    except Exception as exc:
        return False, f"{type(exc).__name__}: {exc}"
    finally:
        try:
            path.unlink()
        except Exception:
            pass


# ---------------------------------------------------------------------------
# 提权子进程执行结果回传（GUI 轮询，解决“点击卸载后不知道是否成功”）
# ---------------------------------------------------------------------------
def _action_file() -> Path:
    return storage.user_data_dir() / "daemon_action.json"


def write_action_result(action: str, job_id: str, ok: bool, message: str,
                        path: str | Path | None = None) -> bool:
    """提权子进程把安装/卸载的最终结果写回调用者配置目录。"""
    target = Path(path) if path else _action_file()
    payload = {
        "job_id": str(job_id or ""),
        "action": str(action or ""),
        "ok": bool(ok),
        "message": str(message or ""),
        "ts": time.time(),
        "pid": os.getpid(),
        "version": VERSION,
    }
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, target)
        return True
    except Exception:
        return False


def read_action_result(job_id: str, path: str | Path | None = None) -> dict | None:
    """读取与 job_id 匹配的执行结果；不匹配（尚未完成或旧结果）返回 None。"""
    target = Path(path) if path else _action_file()
    data = _read_json(target)
    if not data:
        return None
    expected = str(job_id or "").strip()
    if expected and str(data.get("job_id") or "") != expected:
        return None
    return data


# ---------------------------------------------------------------------------
# 进程 / 互斥体探测
# ---------------------------------------------------------------------------
def _pid_alive(pid: int) -> bool:
    if sys.platform != "win32" or int(pid or 0) <= 0:
        return False
    try:
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.OpenProcess.restype = ctypes.c_void_p
        k32.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
        handle = k32.OpenProcess(0x1000, 0, int(pid))  # PROCESS_QUERY_LIMITED_INFORMATION
        if handle:
            code = ctypes.c_uint32(0)
            k32.GetExitCodeProcess.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
            k32.GetExitCodeProcess(ctypes.c_void_p(handle), ctypes.byref(code))
            k32.CloseHandle.argtypes = [ctypes.c_void_p]
            k32.CloseHandle(ctypes.c_void_p(handle))
            return int(code.value) == 259  # STILL_ACTIVE
        # 拒绝访问（5）说明进程存在但权限不足；找不到（87）才是不存在
        return ctypes.get_last_error() == 5
    except Exception:
        return False


def _mutex_held() -> bool:
    """检测守护单实例互斥体是否存在（不依赖权限，SYSTEM 进程创建时也能识别）。"""
    if sys.platform != "win32":
        return False
    try:
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.OpenMutexW.restype = ctypes.c_void_p
        k32.OpenMutexW.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_wchar_p]
        handle = k32.OpenMutexW(0x00100000, 0, _MUTEX_NAME)  # SYNCHRONIZE
        if handle:
            k32.CloseHandle.argtypes = [ctypes.c_void_p]
            k32.CloseHandle(ctypes.c_void_p(handle))
            return True
        return ctypes.get_last_error() == 5  # 存在但拒绝访问
    except Exception:
        return False


def _find_daemon_pids(include_watchdog: bool = False) -> list[int]:
    """查找本程序遗留的守护/看门狗进程（含心跳记录中的 PID）。"""
    pids: set[int] = set()
    hb = _read_json(_sd() / "heartbeat.json")
    try:
        pid = int(hb.get("pid") or 0)
        if pid > 0:
            pids.add(pid)
    except Exception:
        pass
    pattern = "(--daemon|--watchdog)" if include_watchdog else r"--daemon\b"
    script = (
        "$ErrorActionPreference='SilentlyContinue'\n"
        "Get-CimInstance Win32_Process | Where-Object { "
        "$_.Name -match '^(YSUNetLogin|pythonw|python)\\.exe$' -and "
        "$_.CommandLine -match 'YSUNetLogin|run_web' -and "
        f"$_.CommandLine -match '{pattern}' }} | "
        "ForEach-Object { Write-Output ('PID:' + $_.ProcessId) }\n"
    )
    ok, out = _run_powershell(script, timeout=20)
    if ok and out:
        for token in re.findall(r"PID:(\d+)", out):
            pids.add(int(token))
    pids.discard(os.getpid())
    return sorted(p for p in pids if p > 0)


def _kill_pid(pid: int) -> bool:
    try:
        res = subprocess.run(["taskkill", "/F", "/T", "/PID", str(int(pid))],
                             capture_output=True, timeout=15, creationflags=_NO_WINDOW)
        return res.returncode == 0
    except Exception:
        return False


def _stop_daemon_processes(include_watchdog: bool = True,
                           wait_seconds: float = 6.0) -> tuple[bool, list[int]]:
    """结束残留守护/看门狗进程并等待单实例互斥体释放。"""
    pids = _find_daemon_pids(include_watchdog=include_watchdog)
    for pid in pids:
        _kill_pid(pid)
    deadline = time.time() + max(0.5, wait_seconds)
    while time.time() < deadline:
        if not _mutex_held() and all(not _pid_alive(p) for p in pids):
            return True, pids
        time.sleep(0.25)
    leftovers = [p for p in _find_daemon_pids(include_watchdog=include_watchdog) if _pid_alive(p)]
    for pid in leftovers:
        _kill_pid(pid)
    time.sleep(0.6)
    return (not _mutex_held() and not any(_pid_alive(p) for p in leftovers)), sorted(set(pids + leftovers))


# ---------------------------------------------------------------------------
# 状态读取（GUI 调用）
# ---------------------------------------------------------------------------
def service_status() -> dict:
    """真实状态：installed 只由计划任务决定，running 由互斥体 + 心跳共同判定。"""
    sd = _sd()
    now = time.time()
    hb = _read_json(sd / "heartbeat.json")
    st = _read_json(sd / "status.json")
    try:
        hb_ts = float(hb.get("ts") or 0) if hb else 0.0
    except Exception:
        hb_ts = 0.0
    hb_age = (now - hb_ts) if hb_ts else 1e9
    try:
        hb_pid = int(hb.get("pid") or 0) if hb else 0
    except Exception:
        hb_pid = 0
    task_ok = _task_exists(DAEMON_TASK)
    watchdog_ok = _task_exists(WATCHDOG_TASK)
    alive = _mutex_held()
    healthy_hb = bool(hb) and hb_age < HEARTBEAT_STALE
    running = bool(alive and task_ok and healthy_hb)
    orphan_running = bool(alive and not (task_ok or watchdog_ok))
    creds_ok = False
    if sd.exists() and (sd / "gui_config.json").exists():
        try:
            svc_store = storage.ConfigStore(sd, machine_credentials=True)
            svc_cfg = svc_store.load()
            user, pwd, _svc = svc_store.resolved_account(svc_cfg, "monitor")
            creds_ok = bool(user and pwd)
        except Exception:
            creds_ok = False
    cfg_ok = bool((sd / "gui_config.json").exists() and creds_ok)
    return {
        "installed": bool(task_ok or watchdog_ok),
        "task_installed": bool(task_ok),
        "watchdog_installed": bool(watchdog_ok),
        "partial": bool(watchdog_ok and not task_ok),
        "running": running,
        "alive": bool(alive),
        "orphan_running": orphan_running,
        "last_seen": hb_ts,
        "pid": hb_pid,
        "service_dir": str(sd),
        "config_ok": bool(cfg_ok),
        "status": st or {},
    }


def _touch_heartbeat(pid: int | None = None) -> None:
    _write_json(_sd() / "heartbeat.json", {"ts": time.time(), "pid": pid or os.getpid(), "version": VERSION})


# ---------------------------------------------------------------------------
# 单周期：探测 → 链路/WiFi 恢复 → 登录 → 三态探针最终裁决
# ---------------------------------------------------------------------------
def _wifi_exclude_list(failed_ssids: list, profiles: list) -> list:
    """修正排除列表：不得覆盖全部已保存 WiFi，否则只能反复重试首选/上次 SSID，其它热点永不轮换。"""
    exclude = [str(x) for x in (failed_ssids or []) if x]
    names = {str(p).lower() for p in (profiles or []) if p}
    while exclude and names:
        blocked = {x.lower() for x in exclude}
        if not names.issubset(blocked):
            break
        exclude.pop(0)  # 丢弃最早失败的 SSID，让下一轮从它开始轮换
    return exclude


def _run_cycle(store: storage.ConfigStore, attempt: int, failed_ssids: list | None = None) -> dict:
    failed_ssids = failed_ssids if failed_ssids is not None else []
    _touch_heartbeat()
    cfg = store.load()
    try:
        raw_creds = store.creds.load()
    except Exception:
        raw_creds = {}
    account_user, account_pwd, account_svc = store.resolved_account(cfg, "monitor")
    creds = {
        "username": account_user,
        "password": account_pwd,
        "reconnect_password": str(raw_creds.get("reconnect_password") or cfg.get("auto_reconnect_password") or ""),
        "accounts": raw_creds.get("accounts") or [],
    }
    login_cfg = dict(cfg)
    login_cfg["username"] = account_user
    login_cfg["service"] = account_svc
    proxies = storage.build_proxies(str(cfg.get("proxy") or ""))
    probe = network.probe_state()
    link = probe.get("link") or {}
    probe_state = probe.get("state") or "unknown"
    action = "none"
    message = ""
    captcha = False
    login_msg = ""
    raw_err = ""
    online = probe_state == "authenticated"

    def emit(kind: str, msg: str) -> None:
        _append_log(kind if kind in ("error", "warning", "info", "success") else "info", msg)

    if online:
        message = "三态探测通过：已认证可出网"
    else:
        # 1) 无有效链路：守护模式始终尝试恢复 WiFi（物理有线优先）
        if probe_state == "no_link" or not link.get("link_ok"):
            pref = str(cfg.get("wifi_preferred_ssid") or "")
            last = str(cfg.get("wifi_last_ssid") or "")
            profiles: list = []
            try:
                profiles = storage.wifi_profiles()
                cur = storage.wifi_current_ssid()
                exclude = _wifi_exclude_list(failed_ssids, profiles)
                if exclude != failed_ssids:
                    failed_ssids[:] = exclude
                tried = storage.choose_wifi_target(pref, profiles, cur, last, exclude=exclude)
            except Exception:
                exclude = list(failed_ssids)
                tried = ""
            okw, msgw = storage.auto_wifi_connect(pref, last, exclude=exclude)
            action = "wifi_connect"
            emit("success" if okw else "warning", f"WiFi 恢复：{msgw}")
            message = msgw
            if okw:
                failed_ssids.clear()
                new_ssid = storage.wifi_current_ssid()
                if new_ssid and cfg.get("wifi_last_ssid") != new_ssid:
                    cfg["wifi_last_ssid"] = new_ssid
                    try:
                        store.save(cfg)
                    except Exception:
                        pass
            elif tried:
                if tried not in failed_ssids:
                    failed_ssids.append(tried)
                while len(failed_ssids) > 4:
                    failed_ssids.pop(0)
            _touch_heartbeat()
            probe = network.probe_state()
            link = probe.get("link") or {}
            probe_state = probe.get("state") or "unknown"
            online = probe_state == "authenticated"
        # 2) 链路可用但未认证：走门户登录（客户端已统一超时）
        if not online and link.get("link_ok"):
            _touch_heartbeat()
            result = check_and_recover(
                cfg=login_cfg, creds=creds, proxies=proxies, reason="monitor",
                log=emit, wifi_connect=None,
            )
            action = "login" if result.get("action") == "login" else (result.get("action") or action)
            login_msg = str(result.get("message") or "")
            raw_err = str(result.get("login_error") or "")
            if "captcha" in raw_err.lower() or "验证码" in raw_err or "验证码" in login_msg:
                captcha = True
            # 3) 最终以三态探针裁决；门户在线但外网探针失败时不再误报在线
            _touch_heartbeat()
            confirm = network.probe_state()
            link = confirm.get("link") or link
            if confirm.get("state") == "authenticated":
                online = True
                probe_state = "authenticated"
                message = "自动登录成功，外网探测已通过" if action == "login" else "三态探测通过：已认证可出网"
            else:
                online = False
                probe_state = confirm.get("state") or "unknown"
                portal_said_online = bool(result.get("online_after"))
                if portal_said_online:
                    message = f"门户显示在线但外网探针未通过（{confirm.get('detail') or probe_state}），继续恢复"
                elif action == "no_credentials":
                    message = login_msg or "未配置可用的账号或密码，无法自动登录"
                elif login_msg:
                    message = login_msg
                else:
                    message = probe.get("detail") or "未检测到已认证外网连接"
            probe = confirm
        elif not online and not message:
            message = probe.get("detail") or "无可用网络链路"

    failure_kind = ""
    if not online:
        if action == "no_credentials":
            failure_kind = "no_credentials"
        elif captcha:
            failure_kind = "captcha"
        elif is_auth_rejected((raw_err or "") + "\n" + (login_msg or "")):
            failure_kind = "auth_rejected"
        else:
            failure_kind = "network"

    try:
        wifi_ssid = storage.wifi_current_ssid()
    except Exception:
        wifi_ssid = ""
    return {
        "ts": time.time(), "online": bool(online), "probe_state": probe_state,
        "action": action, "message": message, "detail": probe.get("detail") or "",
        "portal_url": probe.get("portal_url") or "",
        "egress": link.get("egress") or "none", "iface_kind": link.get("iface_kind") or "none",
        "is_wifi": bool(link.get("is_wifi")), "iface_ip": link.get("ip") or "",
        "gateway": link.get("gateway") or "", "wired_ok": bool(link.get("wired_ok")),
        "wifi_ssid": wifi_ssid, "account": mask_account(account_user or creds.get("username") or ""),
        "probes": [{"url": p.get("url"), "state": p.get("state"), "status": p.get("status"),
                    "error": p.get("error")} for p in (probe.get("probes") or [])],
        "attempt": attempt, "captcha_required": captcha, "failure_kind": failure_kind,
    }


def _run_cycle_budget(store: storage.ConfigStore, attempt: int, failed_ssids: list,
                      budget: float = CYCLE_BUDGET) -> dict:
    """在独立线程中运行单周期；超时返回 timeout 标记（调用方强制退出交给任务计划重启）。

    周期内由心跳线程每 5 秒刷新 heartbeat.json，避免 WiFi 关联/DHCP 续租/登录耗时较长时
    GUI 或看门狗误判守护进程已停止（仅超时预算用尽退出后心跳才会过期）。
    """
    box: dict = {}
    stop_beat = threading.Event()

    def worker():
        try:
            box["result"] = _run_cycle(store, attempt, failed_ssids)
        except Exception as exc:
            box["error"] = f"{type(exc).__name__}: {exc}"

    def beat():
        while not stop_beat.wait(5.0):
            _touch_heartbeat()

    th = threading.Thread(target=worker, daemon=True)
    th.start()
    beater = threading.Thread(target=beat, daemon=True)
    beater.start()
    try:
        th.join(budget)
    finally:
        stop_beat.set()
    if th.is_alive():
        return {"ts": time.time(), "online": False, "probe_state": "timeout", "action": "timeout",
                "message": f"单周期超过 {int(budget)} 秒预算，强制退出并由任务计划重启", "timeout": True,
                "captcha_required": False, "failure_kind": "network", "egress": "none", "attempt": attempt}
    if "error" in box:
        return {"ts": time.time(), "online": False, "probe_state": "error", "action": "error",
                "message": f"内部异常：{box['error']}", "captcha_required": False,
                "failure_kind": "network", "egress": "none", "attempt": attempt}
    return box.get("result") or {"ts": time.time(), "online": False, "probe_state": "error",
                                 "action": "error", "message": "空结果", "captcha_required": False}


# ---------------------------------------------------------------------------
# 主循环
# ---------------------------------------------------------------------------
def _acquire_mutex():
    if sys.platform != "win32":
        return "ok", None
    try:
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateMutexW.restype = ctypes.c_void_p
        k32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p]
        handle = k32.CreateMutexW(None, 0, _MUTEX_NAME)
        if not handle:
            return "error", None
        if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
            k32.CloseHandle.argtypes = [ctypes.c_void_p]
            k32.CloseHandle(ctypes.c_void_p(handle))
            return "exists", None
        return "ok", handle
    except Exception:
        return "error", None


def _load_runtime_state(sd: Path) -> dict:
    data = _read_json(sd / "state.json")
    out = {"attempt": 0, "fail_since": 0.0, "captcha_streak": 0, "failed_ssids": []}
    try:
        out["attempt"] = max(0, int(data.get("attempt") or 0))
        out["fail_since"] = float(data.get("fail_since") or 0.0)
        out["captcha_streak"] = max(0, int(data.get("captcha_streak") or 0))
        out["failed_ssids"] = [str(x) for x in (data.get("failed_ssids") or []) if x][:4]
    except Exception:
        pass
    return out


def compute_delay(cfg: dict, online: bool, attempt: int, captcha_required: bool,
                  captcha_streak: int, now: float | None = None,
                  failure_kind: str = "") -> tuple[float, bool]:
    """计算下次守护周期等待时间；返回 (秒, 是否处于掉线时间点高频窗口)。

    - 在线：常规间隔取 daemon_probe_interval，进入掉线时间点前后窗口后切换为高频间隔，
      并在下一个窗口开始前提前唤醒；
    - 离线（链路/门户不可达）：退避 5s→30s→2min→10min；窗口外会在下一个窗口开始前提前唤醒
      （避免退避跳过高频窗口起点），处于高频窗口内时把退避上限压到高频间隔；
    - 凭据被拒（密码错误、运营商不匹配等）：10→30→60 分钟退避，不参与高频加速，避免触发验证码/锁号；
    - 验证码按 30/60 分钟暂停，优先级最高；无可用凭据 10 分钟后再试。
    """
    now_ts = time.time() if now is None else float(now)
    if online:
        normal = max(15, min(600, int(cfg.get("daemon_probe_interval", 60) or 60)))
        return schedule.next_delay(cfg, normal, now_ts)
    if captcha_required or failure_kind == "captcha":
        delay = CAPTCHA_PAUSE if captcha_streak >= CAPTCHA_PAUSE_AFTER else CAPTCHA_HOLD
        return float(delay), False
    if failure_kind == "auth_rejected":
        delay = AUTH_BACKOFF[min(max(0, int(attempt) - 1), len(AUTH_BACKOFF) - 1)]
        return float(delay), False
    if failure_kind == "no_credentials":
        return float(NO_CRED_DELAY), False
    delay = BACKOFF[min(max(0, int(attempt) - 1), len(BACKOFF) - 1)]
    in_fast, _until_end, next_start = schedule.window_state(cfg, now_ts)
    if in_fast:
        return float(max(5, min(delay, schedule.fast_seconds(cfg)))), True
    if delay >= 30:
        delay = int(delay * random.uniform(0.9, 1.1))
    if next_start > 0:
        # 与在线路径一致：在下一个高频窗口开始前唤醒，防止 10 分钟退避跨过整个短窗口
        delay = min(delay, max(1.0, next_start))
    return float(delay), False


def run_daemon(once: bool = False, max_cycles: int | None = None, budget: float = CYCLE_BUDGET) -> int:
    sd = _sd()
    sd.mkdir(parents=True, exist_ok=True)
    status, mutex = _acquire_mutex()
    if status == "exists":
        return 0
    if not once and status != "ok":
        # fail-closed：无法创建单实例互斥锁时不运行，避免双实例并发登录
        _append_log("error", "创建单实例互斥锁失败，守护进程拒绝启动")
        return 2
    store = storage.ConfigStore(sd, machine_credentials=True)
    if not (sd / "credentials.dat").exists():
        try:
            user_store0 = storage.ConfigStore()
            user_cfg = user_store0.load()
            user0, pwd0, svc0 = user_store0.resolved_account(user_cfg, "monitor")
            if user0 and pwd0:
                user_cfg.update({"username": user0, "service": svc0, "save_password": True, "password": pwd0})
                store.save(user_cfg)
                _append_log("info", "已从用户配置同步凭据到守护服务目录")
        except Exception:
            pass
    rt = {"attempt": 0, "fail_since": 0.0, "captcha_streak": 0, "failed_ssids": []} if once else _load_runtime_state(sd)
    attempt = int(rt["attempt"])
    fail_since = float(rt["fail_since"])
    captcha_streak = int(rt["captcha_streak"])
    failed_ssids: list = list(rt["failed_ssids"])
    _append_log("info", f"守护进程启动 pid={os.getpid()} once={once} version={VERSION} attempt={attempt}")
    cycles = 0
    try:
        while True:
            _touch_heartbeat()
            started = time.time()
            summary = _run_cycle_budget(store, attempt, failed_ssids, budget=budget)
            now = time.time()
            if summary.get("timeout"):
                _write_json(sd / "status.json", {**summary, "ts": now, "next_check_at": now + 60,
                                                 "consecutive_failures": attempt + 1, "fail_since": fail_since or now})
                _append_log("error", summary.get("message") or "周期超时")
                if once:
                    break
                # 强制退出：任务计划 RestartOnFailure 1 分钟后重启；看门狗也会兜底
                os._exit(3)
            cfg = store.load()
            was_online = bool(summary.get("online"))
            prev_fail_since = fail_since
            if was_online:
                attempt = 0
                fail_since = 0.0
                captcha_streak = 0
                failed_ssids.clear()
            else:
                attempt += 1
                if not fail_since:
                    fail_since = now
                if summary.get("captcha_required"):
                    captcha_streak += 1
                else:
                    captcha_streak = 0
            delay, in_fast = compute_delay(cfg, was_online, attempt,
                                           bool(summary.get("captcha_required")), captcha_streak, now,
                                           failure_kind=str(summary.get("failure_kind") or ""))
            next_at = now + delay
            summary.update({
                "ts": now, "duration_ms": int((now - started) * 1000),
                "consecutive_failures": 0 if was_online else attempt,
                "next_check_at": next_at, "fail_since": fail_since,
                "captcha_streak": captcha_streak, "high_freq_window": bool(in_fast),
            })
            _write_json(sd / "status.json", summary)
            _write_json(sd / "state.json", {"attempt": attempt, "fail_since": fail_since,
                                           "captcha_streak": captcha_streak,
                                           "failed_ssids": failed_ssids,
                                           "updated_at": now})
            _touch_heartbeat()
            _append_log("info", f"cycle state={summary.get('probe_state')} online={summary.get('online')} action={summary.get('action')} msg={summary.get('message')}", {
                "action": summary.get("action"), "delay": delay, "next_at": next_at,
                "egress": summary.get("egress"), "ssid": summary.get("wifi_ssid"),
                "attempt": attempt, "failed_ssids": failed_ssids,
                "failure_kind": summary.get("failure_kind") or "",
            })
            cycles += 1
            if once or (max_cycles is not None and cycles >= max_cycles):
                break
            while time.time() < next_at:
                _touch_heartbeat()
                trig = sd / "trigger"
                if trig.exists():
                    try:
                        trig.unlink()
                    except Exception:
                        pass
                    _append_log("info", "收到手动触发，立即执行检测")
                    break
                time.sleep(1.5)
    finally:
        _append_log("info", "守护进程退出")
        if mutex:
            try:
                k32 = ctypes.WinDLL("kernel32", use_last_error=True)
                k32.CloseHandle.argtypes = [ctypes.c_void_p]
                k32.CloseHandle(ctypes.c_void_p(mutex))
            except Exception:
                pass
    return 0


def run_watchdog() -> int:
    """计划任务每 5 分钟执行：心跳超过 150 秒未更新则重启守护进程。

    v1.1.2：若守护计划任务已不存在（例如刚被卸载）直接退出，绝不自行拉起无任务托管的孤儿守护；
    重启前结束卡死的旧守护进程，避免单实例互斥体阻止新实例启动。
    """
    if not _task_exists(DAEMON_TASK):
        return 0
    hb = _read_json(_sd() / "heartbeat.json")
    try:
        age = time.time() - float(hb.get("ts") or 0) if hb else 1e9
    except Exception:
        age = 1e9
    if age <= HEARTBEAT_STALE + 60:
        return 0
    _append_log("warning", f"看门狗检测到守护进程心跳过期（{int(age)}s），尝试重启")
    _run_schtasks(["/End", "/TN", DAEMON_TASK])
    if _mutex_held():
        for pid in _find_daemon_pids(include_watchdog=False):
            _kill_pid(pid)
        deadline = time.time() + 5
        while time.time() < deadline and _mutex_held():
            time.sleep(0.3)
    ok, text = _run_schtasks(["/Run", "/TN", DAEMON_TASK])
    if not ok:
        _append_log("error", f"看门狗重启守护失败：{text[-160:] or 'schtasks 返回错误'}")
    return 0


# ---------------------------------------------------------------------------
# 系统任务安装 / 卸载（需要管理员）
# ---------------------------------------------------------------------------
def _service_command(flag: str) -> tuple[str, list[str]]:
    if getattr(sys, "frozen", False):
        return sys.executable, [flag]
    root = Path(__file__).resolve().parent.parent
    pyw = Path(sys.executable).with_name("pythonw.exe")
    exe = str(pyw) if pyw.exists() else sys.executable
    return exe, [str(root / "run_web.py"), flag]


def _current_user_sid() -> str:
    try:
        res = subprocess.run(["whoami", "/user", "/fo", "csv", "/nh"], capture_output=True, timeout=10,
                             creationflags=_NO_WINDOW)
        text = _decode(res.stdout or b"").strip()
        for token in reversed(text.replace('"', ",").split(",")):
            token = token.strip()
            if token.upper().startswith("S-1-"):
                return token
    except Exception:
        pass
    return ""


def _clean_sid(value: str) -> str:
    text = str(value or "").strip()
    return text if re.match(r"^S-1-[0-9-]+$", text) else ""


def _acl_command(path: str | Path, user_sid: str | None = None) -> list[str]:
    sid = _clean_sid(user_sid) if user_sid is not None else _current_user_sid()
    args = ["icacls", str(path), "/inheritance:r",
            "/grant:r", "*S-1-5-18:(OI)(CI)F", "*S-1-5-32-544:(OI)(CI)F"]
    if sid:
        args += ["/grant:r", f"*{sid}:(OI)(CI)M"]
    args += ["/T", "/C", "/Q"]
    return args


def _set_acl(sd: Path, user_sid: str | None = None) -> tuple[bool, str]:
    try:
        res = subprocess.run(_acl_command(sd, user_sid=user_sid), capture_output=True, timeout=40,
                             creationflags=_NO_WINDOW)
        return res.returncode == 0, _decode((res.stdout or b"") + (res.stderr or b"")).strip()[:300]
    except Exception as exc:
        return False, str(exc)


def prepare_service_config(cfg: dict, creds: dict) -> tuple[dict, str]:
    """校验凭据并生成守护配置：必须存在可用账号密码；强制开启掉线自动恢复 WiFi。"""
    user, pwd, _svc = pick_account(cfg, creds, "monitor")
    if not user or not pwd:
        return {}, "未保存可用的账号或密码：请先在登录中心登录并勾选「记住密码」保存成功，再安装后台守护"
    out = dict(cfg)
    out["auto_wifi"] = True
    out["daemon_enabled"] = True
    try:
        out["daemon_probe_interval"] = max(15, min(600, int(out.get("daemon_probe_interval", 60) or 60)))
    except Exception:
        out["daemon_probe_interval"] = 60
    return out, ""


def _ps(s: str) -> str:
    return "'" + str(s).replace("'", "''") + "'"


def _action_text(args: list[str]) -> str:
    return " ".join(f'"{a}"' if (" " in a or a == "") else a for a in args)


def _task_script(daemon_exe: str, daemon_args: str, watchdog_exe: str, watchdog_args: str) -> str:
    """生成注册两条 SYSTEM 计划任务的 PowerShell 脚本（无限运行时长、失败重启、允许电池）。"""
    return f"""$ErrorActionPreference = 'Stop'
Import-Module ScheduledTasks
foreach ($n in @({_ps(WATCHDOG_TASK)}, {_ps(DAEMON_TASK)})) {{
  Stop-ScheduledTask -TaskName $n -ErrorAction SilentlyContinue
  Unregister-ScheduledTask -TaskName $n -Confirm:$false -ErrorAction SilentlyContinue
}}
$principal = New-ScheduledTaskPrincipal -UserId 'SYSTEM' -LogonType ServiceAccount -RunLevel Highest
$settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -MultipleInstances IgnoreNew
$actionD = New-ScheduledTaskAction -Execute {_ps(daemon_exe)} -Argument {_ps(daemon_args)}
$triggerD = New-ScheduledTaskTrigger -AtStartup
Register-ScheduledTask -TaskName {_ps(DAEMON_TASK)} -Action $actionD -Trigger $triggerD -Principal $principal -Settings $settings -Description 'YSUNetLogin 无人值守守护（开机自启、断网自愈）' -Force | Out-Null
$actionW = New-ScheduledTaskAction -Execute {_ps(watchdog_exe)} -Argument {_ps(watchdog_args)}
$triggerW1 = New-ScheduledTaskTrigger -Once -At ((Get-Date).AddMinutes(2)) -RepetitionInterval (New-TimeSpan -Minutes 5) -RepetitionDuration (New-TimeSpan -Days 3650)
$triggerW2 = New-ScheduledTaskTrigger -AtStartup
$triggerW2.Delay = 'PT3M'
Register-ScheduledTask -TaskName {_ps(WATCHDOG_TASK)} -Action $actionW -Trigger @($triggerW1, $triggerW2) -Principal $principal -Settings $settings -Description 'YSUNetLogin 守护看门狗（每 5 分钟检查心跳）' -Force | Out-Null
Start-ScheduledTask -TaskName {_ps(DAEMON_TASK)}
"""


def _fresh_heartbeat(sd: Path, max_age: float = 15.0) -> bool:
    hb = _read_json(sd / "heartbeat.json")
    try:
        ts = float(hb.get("ts") or 0)
    except Exception:
        ts = 0.0
    return bool(ts and (time.time() - ts) < max_age)


def install_service(user_sid: str = "") -> tuple[bool, str]:
    if not is_admin():
        return False, "安装无人值守后台服务需要管理员权限（请在 UAC 弹窗中点击“是”）"
    sd = _sd()
    caller_sid = _clean_sid(user_sid) or _clean_sid(os.environ.get("YSUNET_USER_SID") or "")
    try:
        user_store = storage.ConfigStore()
        cfg = user_store.load()
        user, pwd, svc = user_store.resolved_account(cfg, "monitor")
        if not user or not pwd:
            return False, "未保存可用的账号或密码：请先在登录中心保存账号（或勾选「记住密码」登录一次），再安装后台守护"
        cfg.update({"username": user, "service": svc, "save_password": True, "password": pwd})
        prepared, err = prepare_service_config(
            cfg, {"username": user, "password": pwd,
                  "reconnect_password": str(cfg.get("auto_reconnect_password") or "")})
        if err:
            return False, err
        sd.mkdir(parents=True, exist_ok=True)
        # 关键顺序：先断开继承并收紧 ACL，再写入任何凭据文件
        acl_ok, acl_text = _set_acl(sd, caller_sid or None)
        if not acl_ok:
            return False, "设置服务目录权限失败（需管理员）：" + (acl_text or "icacls 返回错误")
        # 先结束旧守护/看门狗进程并清除旧运行状态，避免互斥体冲突与残留心跳
        for task in (WATCHDOG_TASK, DAEMON_TASK):
            _run_schtasks(["/End", "/TN", task])
        _stop_daemon_processes(include_watchdog=True)
        for name in ("heartbeat.json", "status.json", "state.json", "trigger",
                     "external_heartbeat.json", "traffic.json", "traffic_state.json"):
            try:
                (sd / name).unlink()
            except Exception:
                pass
        if not storage.sync_service_store(prepared, user_store):
            return False, "凭据加密写入服务目录失败"
    except Exception as exc:
        return False, f"准备守护配置失败：{exc}"
    exe_d, args_d = _service_command("--daemon")
    exe_w, args_w = _service_command("--watchdog")
    script = _task_script(exe_d, _action_text(args_d), exe_w, _action_text(args_w))
    ok, text = _run_powershell(script)
    if not ok:
        return False, "注册系统计划任务失败：" + (text[-200:] or "PowerShell 返回错误")
    if not (_task_exists(DAEMON_TASK) and _task_exists(WATCHDOG_TASK)):
        return False, "计划任务注册后校验未通过：未找到 YSUNetLogin-Daemon / YSUNetLogin-Watchdog"
    try:
        user_store.save(prepared)  # 同步 auto_wifi=True / daemon_enabled=True 到用户配置
    except Exception:
        pass
    deadline = time.time() + 25
    running = False
    while time.time() < deadline:
        if _mutex_held() and _fresh_heartbeat(sd):
            running = True
            break
        time.sleep(0.6)
    if running:
        _append_log("info", f"无人值守守护服务已安装并启动（auto_wifi=True, probe_interval={prepared.get('daemon_probe_interval')}）")
        return True, "后台守护服务已安装并正在运行：开机自启、断网自愈与凭据同步均已生效。"
    _append_log("warning", "无人值守守护计划任务已安装，但等待守护心跳超时")
    return True, ("后台守护计划任务已安装，但守护进程尚未上报心跳（可能仍在启动）。"
                  "请稍后点击「刷新状态」；若持续未运行，请查看 ProgramData\\YSUNetLogin\\logs 日志。")


def uninstall_service() -> tuple[bool, str]:
    if not is_admin():
        return False, "卸载无人值守后台服务需要管理员权限（请在 UAC 弹窗中点击“是”）"
    sd = _sd()
    had_tasks = _task_exists(DAEMON_TASK) or _task_exists(WATCHDOG_TASK)
    had_proc = _mutex_held()
    script = f"""$ErrorActionPreference = 'SilentlyContinue'
foreach ($n in @({_ps(WATCHDOG_TASK)}, {_ps(DAEMON_TASK)})) {{
  Stop-ScheduledTask -TaskName $n -ErrorAction SilentlyContinue
  Unregister-ScheduledTask -TaskName $n -Confirm:$false -ErrorAction SilentlyContinue
}}
"""
    _run_powershell(script, timeout=60)
    for task in (WATCHDOG_TASK, DAEMON_TASK):
        _run_schtasks(["/End", "/TN", task])
        _run_schtasks(["/Delete", "/TN", task, "/F"])
    # 计划任务注销不保证子进程退出：强制结束残留守护/看门狗进程并等待互斥体释放
    _stop_daemon_processes(include_watchdog=True, wait_seconds=6.0)
    deadline = time.time() + 3
    while time.time() < deadline and any(_task_exists(t) for t in (DAEMON_TASK, WATCHDOG_TASK)):
        time.sleep(0.3)
    still_tasks = [t for t in (DAEMON_TASK, WATCHDOG_TASK) if _task_exists(t)]
    if still_tasks:
        msg = "卸载未完成：系统计划任务仍然存在（" + "、".join(still_tasks) + "），请确认管理员授权后重试"
        _append_log("error", msg)
        return False, msg
    if _mutex_held():
        extra_pids = _find_daemon_pids(include_watchdog=False)
        for pid in extra_pids:
            _kill_pid(pid)
        time.sleep(1.0)
    if _mutex_held():
        msg = "卸载未完成：后台守护进程仍在运行，请稍后重试或重启电脑后再试"
        _append_log("error", msg)
        return False, msg
    failed_files: list[str] = []
    for name in ("heartbeat.json", "status.json", "state.json", "trigger",
                 "external_heartbeat.json", "traffic.json", "traffic_state.json",
                 "gui_config.json", "credentials.dat", "credentials.dat.tmp"):
        p = sd / name
        if p.exists():
            try:
                p.unlink()
            except Exception:
                failed_files.append(name)
    cfg_ok = True
    try:
        user_store = storage.ConfigStore()
        cfg = user_store.load()
        if cfg.get("daemon_enabled"):
            cfg["daemon_enabled"] = False
            cfg_ok = bool(user_store.save(cfg))
    except Exception:
        cfg_ok = False
    if had_tasks or had_proc:
        msg = "后台守护已卸载：系统计划任务已移除，守护进程已停止，服务目录中的加密凭据与运行状态已清除。"
    else:
        msg = "后台守护当前未在运行；已清理残留状态文件与守护凭据。"
    if failed_files:
        msg += "（部分文件未能清除：" + "、".join(failed_files) + "）"
    if not cfg_ok:
        msg += "（用户配置中的守护标记未能更新，重新打开程序后会自动校正）"
    _append_log("info", "无人值守守护服务已卸载：计划任务已移除，残留进程已停止，服务凭据已清除")
    return True, msg
