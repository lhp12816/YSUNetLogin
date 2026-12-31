"""配置存储、凭据加密（DPAPI + 附加熵）、开机自启与网络辅助函数。

敏感信息（登录密码、自动重连密码）不再写入 gui_config.json：
- gui_config.json 仅保存非敏感偏好（学号、运营商、开关、外观等）；
- credentials.dat 保存经 Windows DPAPI（当前用户 + 应用附加熵）加密的凭据 JSON；
- 旧版 gui_config.json 中残留的明文密码会在首次加载时自动迁移并清除。
"""

from __future__ import annotations

import ctypes
import json
import os
import re
import subprocess
import sys
import threading
import time
import winreg
from ctypes import wintypes
from pathlib import Path

import requests

from . import network, schedule

PROJECT_ROOT = Path(__file__).resolve().parent.parent

DEFAULT_CONFIG = {
    "username": "",
    "save_password": False,
    "service": "校园网",
    "auto_login": False,
    "auto_wifi": False,
    "wifi_preferred_ssid": "",
    "wifi_last_ssid": "",
    "proxy": "",
    "auto_reconnect_enabled": False,
    "auto_reconnect_interval": 5,
    "auto_reconnect_use_saved_account": True,
    "auto_reconnect_username": "",
    "auto_reconnect_service": "校园网",
    "startup_enabled": False,
    "appearance": "dark",
    "accent": "ysu",
    "daemon_enabled": False,
    "daemon_probe_interval": 60,
    # v1.1.3：掉线时间点高频检测（默认预置常见掉线时刻，可自定义）
    "drop_points": schedule.DEFAULT_DROP_POINTS_TEXT,
    "drop_window_minutes": schedule.DEFAULT_WINDOW_MINUTES,
    "drop_fast_seconds": schedule.DEFAULT_FAST_SECONDS,
    # v1.1.3：最小化/关闭到系统托盘
    "minimize_to_tray": False,
    # 流量用量（官方自助服务查询）与阶梯预警
    "traffic_alert_enabled": False,
    "traffic_alert_tiers": "20%,10%,5%",
    "traffic_check_interval": 600,
}

# 旧版配置文件中可能出现的明文字段（只读入内存，不再写回文件）
_LEGACY_SECRET_KEYS = ("password", "auto_reconnect_password")

SERVICES = ["校园网", "中国联通", "中国电信", "中国移动"]
CAMPUS_WIFI = "iYanDa"  # 兼容旧版常量；v1.1 起支持任意已保存的 WiFi
CRED_MAGIC = b"YSC1"
CRED_MAGIC_MACHINE = b"YSM1"
class _CredentialLock:
    """线程可重入 + 跨进程互斥（Windows 命名互斥量），保护凭据文件的读取-修改-写入。"""

    _MUTEX_NAME = "Local\\YSUNetLogin-CredentialStore"

    def __init__(self) -> None:
        self._rlock = threading.RLock()
        self._depth = 0
        self._handle = None

    def __enter__(self):
        self._rlock.acquire()
        if self._depth == 0 and sys.platform == "win32":
            try:
                kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
                kernel32.CreateMutexW.restype = wintypes.HANDLE
                handle = kernel32.CreateMutexW(None, False, self._MUTEX_NAME)
                if handle:
                    kernel32.WaitForSingleObject(handle, 8000)
                    self._handle = handle
            except Exception:
                self._handle = None
        self._depth += 1
        return self

    def __exit__(self, *exc):
        self._depth -= 1
        if self._depth == 0 and self._handle:
            try:
                kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
                kernel32.ReleaseMutex(self._handle)
                kernel32.CloseHandle(self._handle)
            except Exception:
                pass
            self._handle = None
        self._rlock.release()
        return False


_CRED_LOCK = _CredentialLock()
_TITLE = "YSUNetLogin"
_ENTROPY = b"YSUNetLogin::GuiCredentials::v1::7f3a"

_NO_WINDOW = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0


def user_data_dir() -> Path:
    """当前用户配置目录；提权子进程可用 YSUNET_USER_DIR 固定为调用者目录。"""
    override = os.environ.get("YSUNET_USER_DIR")
    if override:
        return Path(override)
    return Path.home() / ".ysunetlogin"


def resource_path(rel: str) -> str:
    """兼容源码运行与 PyInstaller 单文件解包后的资源路径。"""
    base = getattr(sys, "_MEIPASS", None)
    if base:
        return os.path.join(base, rel)
    return str(PROJECT_ROOT / rel)


# ---------------------------------------------------------------------------
# DPAPI（Windows 当前用户范围 + 附加熵）
# ---------------------------------------------------------------------------
class _DATA_BLOB(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]


def _make_blob(data: bytes):
    buf = ctypes.create_string_buffer(data, len(data))
    return _DATA_BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), buf


def _dpapi_protect_bytes(data: bytes, machine: bool = False) -> bytes | None:
    if sys.platform != "win32" or not data:
        return None
    try:
        crypt32 = ctypes.windll.crypt32
        kernel32 = ctypes.windll.kernel32
        crypt32.CryptProtectData.argtypes = [
            ctypes.POINTER(_DATA_BLOB), wintypes.LPCWSTR, ctypes.POINTER(_DATA_BLOB),
            ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_DATA_BLOB),
        ]
        crypt32.CryptProtectData.restype = wintypes.BOOL
        kernel32.LocalFree.argtypes = [ctypes.c_void_p]
        kernel32.LocalFree.restype = ctypes.c_void_p

        in_blob, _k1 = _make_blob(data)
        entropy_blob, _k2 = _make_blob(_ENTROPY)
        out_blob = _DATA_BLOB()
        flags = 0x4 if machine else 0  # CRYPTPROTECT_LOCAL_MACHINE
        ok = crypt32.CryptProtectData(ctypes.byref(in_blob), _TITLE, ctypes.byref(entropy_blob),
                                      None, None, flags, ctypes.byref(out_blob))
        if not ok:
            return None
        raw = ctypes.string_at(out_blob.pbData, out_blob.cbData)
        kernel32.LocalFree(ctypes.cast(out_blob.pbData, ctypes.c_void_p))
        return raw
    except Exception:
        return None


def _dpapi_unprotect_bytes(raw: bytes, machine: bool = False) -> bytes | None:
    if sys.platform != "win32" or not raw:
        return None
    try:
        crypt32 = ctypes.windll.crypt32
        kernel32 = ctypes.windll.kernel32
        crypt32.CryptUnprotectData.argtypes = [
            ctypes.POINTER(_DATA_BLOB), ctypes.c_void_p, ctypes.POINTER(_DATA_BLOB),
            ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_DATA_BLOB),
        ]
        crypt32.CryptUnprotectData.restype = wintypes.BOOL
        kernel32.LocalFree.argtypes = [ctypes.c_void_p]
        kernel32.LocalFree.restype = ctypes.c_void_p

        in_blob, _k1 = _make_blob(raw)
        entropy_blob, _k2 = _make_blob(_ENTROPY)
        out_blob = _DATA_BLOB()
        flags = 0x4 if machine else 0  # CRYPTPROTECT_LOCAL_MACHINE
        ok = crypt32.CryptUnprotectData(ctypes.byref(in_blob), None, ctypes.byref(entropy_blob),
                                        None, None, flags, ctypes.byref(out_blob))
        if not ok:
            return None
        data = ctypes.string_at(out_blob.pbData, out_blob.cbData)
        kernel32.LocalFree(ctypes.cast(out_blob.pbData, ctypes.c_void_p))
        return data
    except Exception:
        return None


class CredentialStore:
    """凭据文件：``credentials.dat`` = 魔数 + DPAPI 加密后的 JSON。"""

    def __init__(self, data_dir: Path, machine: bool = False):
        self.path = Path(data_dir) / "credentials.dat"
        self.machine = bool(machine)
        self.magic = CRED_MAGIC_MACHINE if self.machine else CRED_MAGIC

    @staticmethod
    def _clean_accounts(items) -> list[dict]:
        out: list[dict] = []
        seen: set[str] = set()
        if not isinstance(items, list):
            return out
        for item in items:
            if not isinstance(item, dict):
                continue
            uname = str(item.get("username") or "").strip()
            if not uname or uname in seen:
                continue
            seen.add(uname)
            try:
                updated = float(item.get("updated_at") or 0)
            except Exception:
                updated = 0.0
            out.append({
                "username": uname,
                "password": str(item.get("password") or ""),
                "service": str(item.get("service") or "校园网"),
                "updated_at": updated,
            })
            if len(out) >= 20:
                break
        return out

    @property
    def backup_path(self) -> Path:
        return Path(str(self.path) + ".bak")

    def _decode(self, path: Path) -> tuple[dict | None, str]:
        """读取并解密单个凭据文件；返回 (数据或 None, 错误标记)，missing 表示文件不存在。"""
        try:
            if not path.exists():
                return None, "missing"
            blob = path.read_bytes()
            if not blob.startswith(self.magic):
                return None, "magic"
            raw = _dpapi_unprotect_bytes(blob[len(self.magic):], machine=self.machine)
            if not raw:
                return None, "dpapi"
            data = json.loads(raw.decode("utf-8"))
            if not isinstance(data, dict):
                return None, "json"
            out = {"username": "", "password": "", "reconnect_password": "", "accounts": []}
            for key in ("username", "password", "reconnect_password"):
                out[key] = str(data.get(key) or "")
            out["accounts"] = self._clean_accounts(data.get("accounts"))
            return out, ""
        except Exception as exc:
            return None, type(exc).__name__

    def load(self) -> dict:
        data, err = self._decode(self.path)
        if data is not None:
            return data
        if err != "missing":
            # 主文件损坏或暂时无法解密：尝试上一次成功保存的备份
            backup, _berr = self._decode(self.backup_path)
            if backup is not None:
                return backup
        return {"username": "", "password": "", "reconnect_password": "", "accounts": []}

    def save(self, data: dict) -> bool:
        payload = {
            "username": str(data.get("username") or ""),
            "password": str(data.get("password") or ""),
            "reconnect_password": str(data.get("reconnect_password") or ""),
            "accounts": self._clean_accounts(data.get("accounts") or []),
        }
        if not any(payload.values()):
            return self.clear()
        # 主文件存在但无法读取（损坏 / 解密失败），且没有可用备份时拒绝覆盖，避免把仍可能恢复的凭据清空
        _cur, err = self._decode(self.path)
        if err and err != "missing":
            backup, _berr = self._decode(self.backup_path)
            if backup is None:
                return False
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        blob = _dpapi_protect_bytes(raw, machine=self.machine)
        if blob is None:
            return False
        try:
            tmp = self.path.with_suffix(".dat.tmp")
            tmp.write_bytes(self.magic + blob)
            # 覆盖前把上一份可解密内容留作备份，供读取失败时回退
            try:
                if self.path.exists() and _cur is not None:
                    self.backup_path.write_bytes(self.path.read_bytes())
            except Exception:
                pass
            os.replace(tmp, self.path)
            return True
        except Exception:
            return False

    def clear(self) -> bool:
        try:
            if self.path.exists():
                self.path.unlink()
            return True
        except Exception:
            return False


# ---------------------------------------------------------------------------
# 配置存取
# ---------------------------------------------------------------------------
class ConfigStore:
    def __init__(self, data_dir: Path | None = None, machine_credentials: bool = False):
        self.data_dir = Path(data_dir) if data_dir else user_data_dir()
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.config_file = self.data_dir / "gui_config.json"
        self.creds = CredentialStore(self.data_dir, machine=machine_credentials)
        self.last_error = ""

    def _read_raw(self) -> dict:
        if not self.config_file.exists():
            return {}
        try:
            with open(self.config_file, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def load(self) -> dict:
        raw = self._read_raw()
        cfg = dict(DEFAULT_CONFIG)
        for key in DEFAULT_CONFIG:
            if key in raw and raw[key] is not None:
                cfg[key] = raw[key]

        # 凭据读取与迁移必须与其它写操作串行（否则并发读改写会用旧快照覆盖刚保存的账号）
        with _CRED_LOCK:
            creds = self.creds.load()
            migrated = False
            # 旧版明文密码迁移到 DPAPI 凭据文件
            legacy_pwd = str(raw.get("password") or "")
            if legacy_pwd and not creds.get("password"):
                creds["password"] = legacy_pwd
                if not creds.get("username"):
                    creds["username"] = str(cfg.get("username") or "")
                cfg["save_password"] = True
                migrated = True
            legacy_rpwd = str(raw.get("auto_reconnect_password") or "")
            if legacy_rpwd and not creds.get("reconnect_password"):
                creds["reconnect_password"] = legacy_rpwd
                migrated = True
            # 旧版单一“记住密码”自动迁移为多账号列表中的一项（不丢失已有保存）；仅用户凭据库需要
            if (not self.creds.machine and cfg.get("save_password")
                    and creds.get("username") and creds.get("password")):
                accounts = list(creds.get("accounts") or [])
                if not any(a.get("username") == creds.get("username") for a in accounts):
                    accounts.insert(0, {
                        "username": str(creds.get("username") or ""),
                        "password": str(creds.get("password") or ""),
                        "service": cfg.get("service") or "校园网",
                        "updated_at": time.time(),
                    })
                    creds["accounts"] = accounts[:20]
                    migrated = True
            if migrated:
                try:
                    self.creds.save(creds)
                except Exception:
                    pass
        if any(k in raw for k in _LEGACY_SECRET_KEYS):
            # 重写配置文件，移除历史明文
            try:
                self._write_config(cfg)
            except Exception:
                pass

        if cfg.get("save_password") and creds.get("password"):
            cfg["password"] = creds["password"]
            if not cfg.get("username"):
                cfg["username"] = creds.get("username") or ""
        else:
            cfg["password"] = ""
        cfg["auto_reconnect_password"] = creds.get("reconnect_password") or ""

        cfg["drop_points"] = schedule.points_text(cfg.get("drop_points"))
        cfg["drop_window_minutes"] = schedule.window_minutes(cfg)
        cfg["drop_fast_seconds"] = schedule.fast_seconds(cfg)
        cfg["minimize_to_tray"] = bool(cfg.get("minimize_to_tray"))
        cfg["traffic_alert_enabled"] = bool(cfg.get("traffic_alert_enabled"))
        try:
            from . import traffic as _traffic
            tiers = _traffic.parse_tiers(cfg.get("traffic_alert_tiers") or _traffic.DEFAULT_TIERS)
            cfg["traffic_alert_tiers"] = ",".join(t["raw"] for t in tiers) or _traffic.DEFAULT_TIERS
        except Exception:
            cfg["traffic_alert_tiers"] = "20%,10%,5%"
        try:
            cfg["traffic_check_interval"] = max(180, min(3600, int(cfg.get("traffic_check_interval", 600))))
        except Exception:
            cfg["traffic_check_interval"] = 600

        if cfg.get("appearance") not in ("dark", "light", "system"):
            cfg["appearance"] = "dark"
        if cfg.get("service") not in SERVICES:
            cfg["service"] = "校园网"
        if cfg.get("auto_reconnect_service") not in SERVICES:
            cfg["auto_reconnect_service"] = "校园网"
        try:
            cfg["auto_reconnect_interval"] = max(1, min(60, int(cfg.get("auto_reconnect_interval", 5))))
        except Exception:
            cfg["auto_reconnect_interval"] = 5
        try:
            cfg["daemon_probe_interval"] = max(15, min(600, int(cfg.get("daemon_probe_interval", 60))))
        except Exception:
            cfg["daemon_probe_interval"] = 60
        return cfg

    def _write_config(self, cfg: dict) -> None:
        data = {}
        for key in DEFAULT_CONFIG:
            data[key] = cfg.get(key, DEFAULT_CONFIG[key])
        data.pop("password", None)
        data.pop("auto_reconnect_password", None)
        tmp = self.config_file.with_suffix(".json.tmp")
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
        os.replace(tmp, self.config_file)

    def save(self, cfg: dict) -> bool:
        self.last_error = ""
        try:
            self._write_config(cfg)
        except Exception as exc:
            self.last_error = f"写入配置失败：{exc}"
            return False
        with _CRED_LOCK:
            raw, err = self.creds._decode(self.creds.path)
            if err and err != "missing" and raw is None:
                bak, _ = self.creds._decode(self.creds.backup_path)
                if bak is None:
                    self.last_error = "凭据文件无法读取，已取消写入以避免清空已保存账号"
                    return False
                creds = bak
            else:
                creds = raw if raw is not None else {"username": "", "password": "", "reconnect_password": "", "accounts": []}
            if cfg.get("save_password") and cfg.get("password"):
                creds["username"] = str(cfg.get("username") or "")
                creds["password"] = str(cfg.get("password") or "")
            else:
                creds["password"] = ""
                if not cfg.get("save_password"):
                    creds["username"] = ""
            if cfg.get("auto_reconnect_password"):
                creds["reconnect_password"] = str(cfg.get("auto_reconnect_password") or "")
            else:
                creds["reconnect_password"] = ""
            if not self.creds.save(creds):
                self.last_error = "凭据加密写入失败"
                return False
        return True

    # ---- 多账号凭据管理（v1.1.3） -------------------------------------
    def list_accounts(self) -> list[dict]:
        """已保存账号的安全视图（不含密码原文）。"""
        accounts = self.creds.load().get("accounts") or []
        out = []
        for acc in accounts:
            if not isinstance(acc, dict) or not acc.get("username"):
                continue
            out.append({
                "username": str(acc.get("username") or ""),
                "service": str(acc.get("service") or "校园网"),
                "has_password": bool(acc.get("password")),
                "updated_at": float(acc.get("updated_at") or 0),
            })
        out.sort(key=lambda a: -a["updated_at"])
        return out

    def get_account(self, username: str) -> dict | None:
        uname = str(username or "").strip()
        if not uname:
            return None
        for acc in self.creds.load().get("accounts") or []:
            if isinstance(acc, dict) and acc.get("username") == uname:
                return acc
        return None

    def get_account_password(self, username: str) -> str:
        acc = self.get_account(username)
        return str(acc.get("password") or "") if acc else ""

    def upsert_account(self, username: str, password: str, service: str = "校园网") -> bool:
        """新增或更新已保存账号（按用户名去重，最多保留最近 20 个）。"""
        uname = str(username or "").strip()
        if not uname:
            return False
        pwd = str(password or "")
        svc = service if service in SERVICES else "校园网"
        with _CRED_LOCK:
            creds = self.creds.load()
            accounts = [a for a in (creds.get("accounts") or []) if isinstance(a, dict) and a.get("username")]
            now = time.time()
            found = False
            for acc in accounts:
                if acc.get("username") == uname:
                    if pwd:
                        acc["password"] = pwd
                    acc["service"] = svc
                    acc["updated_at"] = now
                    found = True
                    break
            if not found:
                accounts.append({"username": uname, "password": pwd, "service": svc, "updated_at": now})
            accounts.sort(key=lambda a: -float(a.get("updated_at") or 0))
            creds["accounts"] = accounts[:20]
            return self.creds.save(creds)

    def delete_account(self, username: str) -> bool:
        uname = str(username or "").strip()
        if not uname:
            return False
        with _CRED_LOCK:
            creds = self.creds.load()
            before = creds.get("accounts") or []
            creds["accounts"] = [a for a in before if isinstance(a, dict) and a.get("username") != uname]
            if len(creds["accounts"]) == len(before):
                return True
            return self.creds.save(creds)

    def clear_accounts(self) -> bool:
        with _CRED_LOCK:
            creds = self.creds.load()
            creds["accounts"] = []
            return self.creds.save(creds)

    def resolved_account(self, cfg: dict | None = None, reason: str = "monitor") -> tuple[str, str, str]:
        """解析当前可用的登录凭据：记住的密码 → 指定账号 → 已保存账号列表回退。"""
        cfg = cfg if isinstance(cfg, dict) else self.load()
        try:
            raw = self.creds.load()
        except Exception:
            raw = {}
        creds = {
            "username": raw.get("username") or str(cfg.get("username") or ""),
            "password": raw.get("password") or (str(cfg.get("password") or "") if cfg.get("save_password") else ""),
            "reconnect_password": raw.get("reconnect_password") or str(cfg.get("auto_reconnect_password") or ""),
            "accounts": raw.get("accounts") or [],
        }
        try:
            from .automation import pick_account
            user, pwd, svc = pick_account(cfg, creds, reason)
        except Exception:
            user, pwd, svc = "", "", "校园网"
        return str(user or ""), str(pwd or ""), svc if svc in SERVICES else "校园网"


# ---------------------------------------------------------------------------
# 开机自启（HKCU Run）
# ---------------------------------------------------------------------------
_RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
_RUN_NAME = "YSUNetLogin"


def startup_command() -> str:
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}"'
    pyw = Path(sys.executable).with_name("pythonw.exe")
    exe = str(pyw) if pyw.exists() else sys.executable
    script = str(PROJECT_ROOT / "run_web.py")
    return f'"{exe}" "{script}"'


def is_startup_enabled() -> bool:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY, 0, winreg.KEY_READ) as key:
            value, _ = winreg.QueryValueEx(key, _RUN_NAME)
            return bool(value)
    except FileNotFoundError:
        return False
    except Exception:
        return False


def set_startup_enabled(enable: bool) -> tuple[bool, str]:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
            if enable:
                winreg.SetValueEx(key, _RUN_NAME, 0, winreg.REG_SZ, startup_command())
            else:
                try:
                    winreg.DeleteValue(key, _RUN_NAME)
                except FileNotFoundError:
                    pass
        return True, "ok"
    except Exception as exc:  # pragma: no cover
        return False, str(exc)


# ---------------------------------------------------------------------------
# 网络辅助
# ---------------------------------------------------------------------------
def build_proxies(proxy: str) -> dict:
    proxy = (proxy or "").strip()
    if not proxy:
        return {}
    if "://" not in proxy:
        proxy = "http://" + proxy
    return {"http": proxy, "https": proxy}


def check_internet(timeout: float = 4.0) -> dict:
    """探测外网连通性（禁用代理），返回 ok / latency_ms / detail。"""
    targets = ["https://www.baidu.com/", "https://connectivitycheck.gstatic.com/generate_204"]
    session = requests.Session()
    session.trust_env = False
    last_err = ""
    for url in targets:
        started = time.perf_counter()
        try:
            resp = session.get(url, timeout=timeout, allow_redirects=True)
            elapsed = int((time.perf_counter() - started) * 1000)
            if 200 <= resp.status_code < 400:
                host = url.split("/")[2]
                return {"ok": True, "latency_ms": elapsed, "detail": host}
            last_err = f"服务器返回异常（HTTP {resp.status_code}）"
        except Exception as exc:
            last_err = "连接超时" if isinstance(exc, requests.Timeout) or "timeout" in type(exc).__name__.lower() else "网络不可达"
    return {"ok": False, "latency_ms": 0, "detail": last_err or "网络不可达"}


def _hidden_startupinfo():
    if sys.platform != "win32":
        return None
    si = subprocess.STARTUPINFO()
    si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    si.wShowWindow = subprocess.SW_HIDE
    return si


_decode_console = network._decode_console


def _netsh(*args: str, timeout: float = 8.0) -> subprocess.CompletedProcess:
    res = subprocess.run(
        ["netsh", *args], capture_output=True, timeout=timeout,
        creationflags=_NO_WINDOW, startupinfo=_hidden_startupinfo(),
    )
    return subprocess.CompletedProcess(
        res.args, res.returncode, _decode_console(res.stdout or b""), _decode_console(res.stderr or b""),
    )


def service_dir() -> Path:
    """无人值守守护服务的数据目录（默认 C:\\ProgramData\\YSUNetLogin）。"""
    override = os.environ.get("YSUNET_SERVICE_DIR")
    if override:
        return Path(override)
    base = os.environ.get("ProgramData") or r"C:\ProgramData"
    return Path(base) / "YSUNetLogin"


def sync_service_store(cfg: dict, store: ConfigStore | None = None) -> bool:
    """把配置与解析后的有效凭据镜像到守护服务目录（机器作用域 DPAPI）。

    传入用户 ConfigStore 时会先用与安装/守护相同的账号解析（含已保存账号列表）得到有效凭据；
    解析不到有效账号时清空服务目录的活动口令，避免守护带着无效/空口令空转。
    """
    try:
        payload = dict(cfg)
        if store is not None:
            user, pwd, svc = store.resolved_account(cfg, "monitor")
            if user and pwd:
                payload.update({"username": user, "service": svc,
                                "save_password": True, "password": pwd})
            else:
                payload.update({"save_password": False, "password": ""})
        svc_store = ConfigStore(service_dir(), machine_credentials=True)
        if not (payload.get("save_password") and payload.get("password")):
            # 显式清空服务凭据文件，避免服务库历史 accounts / 旧口令残留造成“幽灵账号”
            svc_store.creds.clear()
        return bool(svc_store.save(payload))
    except Exception:
        return False


def wifi_current_ssid() -> str:
    """返回当前已连接的 WiFi SSID（未连接或无法读取返回空串）。"""
    try:
        profiles = wifi_profiles()
    except Exception:
        profiles = []
    try:
        ssid = network.current_wifi_ssid(profiles)
        if ssid:
            return ssid
    except Exception:
        pass
    # 旧版 netsh 回退（兼容旧环境）
    try:
        out = _netsh("wlan", "show", "interfaces").stdout
    except Exception:
        return ""
    connected = False
    for line in out.splitlines():
        low = line.lower()
        if "状态" in line or "state" in low:
            if ("已连接" in line or "connected" in low) and "disconnected" not in low:
                connected = True
            elif "已断开" in line or "disconnected" in low:
                connected = False
    if not connected:
        return ""
    for line in out.splitlines():
        m = re.match(r"^\s*SSID\s*:\s*(.+?)\s*$", line, re.IGNORECASE)
        if m and not line.strip().lower().startswith("bssid"):
            return m.group(1)
    return ""


def wifi_profiles() -> list[str]:
    try:
        out = _netsh("wlan", "show", "profiles").stdout
    except Exception:
        return []
    profiles = []
    for line in out.splitlines():
        m = re.match(r"^\s*(?:所有用户配置文件|All User Profile)\s*:\s*(.+?)\s*$", line, re.IGNORECASE)
        if m:
            profiles.append(m.group(1))
    return profiles


def _wifi_visible_saved(profiles: list[str]) -> list[str]:
    """扫描当前可见 WiFi，返回其中已保存的 SSID（按信号强度降序）。"""
    saved = {p.lower(): p for p in profiles}
    try:
        out = _netsh("wlan", "show", "networks", "mode=bssid", timeout=8).stdout
    except Exception:
        return []
    found: dict[str, int] = {}
    current = ""
    for line in out.splitlines():
        m = re.match(r"^\s*SSID\s+\d+\s*:\s*(.*?)\s*$", line, re.IGNORECASE)
        if m:
            current = m.group(1).strip()
            if current and current.lower() in saved and current not in found:
                found[current] = 0
            continue
        if current and current in found:
            ms = re.match(r"^\s*(?:信号|Signal)\s*:\s*(\d+)%", line, re.IGNORECASE)
            if ms:
                found[current] = max(found.get(current, 0), int(ms.group(1)))
    return [name for name, _sig in sorted(found.items(), key=lambda kv: -kv[1])]


def choose_wifi_target(preferred: str = "", profiles: list[str] | None = None, current: str = "",
                       last: str = "", exclude: list[str] | None = None) -> str:
    """选择要连接的已保存 WiFi：首选 → 当前 → 可见最强 → 上次成功 → iYanDa → 任一；可排除连续失败的 SSID。"""
    profiles = list(profiles or [])
    if not profiles:
        return ""
    lookup = {p.lower(): p for p in profiles}
    blocked = {str(x).lower() for x in (exclude or []) if x}
    if blocked:
        remaining = [p for p in profiles if p.lower() not in blocked]
        if remaining:
            profiles = remaining
            lookup = {p.lower(): p for p in profiles}

    def pick(name: str) -> str:
        return lookup.get(name.lower(), "") if name else ""

    pref = str(preferred or "").strip()
    if pick(pref):
        return pick(pref)
    if pick(current):
        return pick(current)
    visible = _wifi_visible_saved(profiles)
    if visible:
        return visible[0]
    if pick(last):
        return pick(last)
    legacy = str(CAMPUS_WIFI or "").strip()
    if pick(legacy):
        return pick(legacy)
    return profiles[0]


def dhcp_renew(interface: str = "", timeout: float = 12.0) -> tuple[bool, str]:
    """对指定接口（为空则全部接口）续租 DHCP；调用方随后用 link_state 验证是否拿到 IP/网关。"""
    args = ["ipconfig", "/renew"]
    if str(interface or "").strip():
        args.append(str(interface).strip())
    try:
        res = subprocess.run(args, capture_output=True, timeout=timeout,
                             creationflags=_NO_WINDOW, startupinfo=_hidden_startupinfo())
        text = _decode_console((res.stdout or b"") + b"\n" + (res.stderr or b"")).strip()
        last = " ".join(text.splitlines()[-1:])[:120] if text else ""
        return res.returncode == 0, ("DHCP 续租完成" + (f"：{last}" if last else ""))
    except Exception as exc:
        return False, f"DHCP 续租失败：{type(exc).__name__}"


def wifi_disconnect(timeout: float = 8.0) -> tuple[bool, str]:
    try:
        res = _netsh("wlan", "disconnect", timeout=timeout)
        return res.returncode == 0, (res.stdout or res.stderr or "").strip()[:100]
    except Exception as exc:
        return False, str(exc)


def _wifi_link_ready() -> bool:
    try:
        link = network.link_state()
        return bool(link.get("link_ok") and (link.get("is_wifi") or link.get("egress") == "wifi"))
    except Exception:
        return False


def wifi_connect(ssid: str | None = None, wait_seconds: float = 12.0, force: bool = False) -> tuple[bool, str]:
    """连接指定（或自动选择的）已保存 WiFi，并等待「已关联 + 拿到有效 IP/网关」。

    仅关联但无 IP/网关时不会误报成功：仅按接口续租一次 DHCP（12 秒上限），仍无效则断开重连。
    """
    profiles = wifi_profiles()
    current = wifi_current_ssid()
    target = str(ssid or "").strip()
    if not target:
        target = choose_wifi_target("", profiles, current)
    if not target:
        return False, "未找到可用的已保存 WiFi 配置，请先在系统 WiFi 列表中连接一次"
    lookup = {p.lower(): p for p in profiles}
    if profiles and target.lower() not in lookup:
        return False, f"系统未保存 {target} 的 WiFi 配置，请先在系统设置中手动连接一次"
    renewed = False

    def renew_once() -> tuple[bool, str]:
        nonlocal renewed
        if renewed:
            return False, "本轮已执行过 DHCP 续租"
        renewed = True
        try:
            alias = network.wifi_interface_alias(profiles)
        except Exception:
            alias = ""
        return dhcp_renew(alias, timeout=12.0)

    if current and current.lower() == target.lower() and not force:
        if _wifi_link_ready():
            return True, f"当前已连接 {current}"
        # 已关联但无 IP/网关：L2 恢复 —— 按接口续租一次 DHCP，仍无效则断开重连
        ok_dhcp, msg_dhcp = renew_once()
        if _wifi_link_ready():
            return True, f"已连接 {target}（{msg_dhcp}）"
        wifi_disconnect()
        time.sleep(0.8)
    profile_name = lookup.get(target.lower(), target)
    try:
        res = _netsh("wlan", "connect", f"name={profile_name}", f"ssid={profile_name}", timeout=15)
    except Exception:
        return False, "调用系统网络命令失败，请稍后重试"
    if res.returncode != 0:
        detail = (res.stdout or res.stderr or "netsh 返回错误").strip().splitlines()
        return False, (detail[-1] if detail else "netsh 返回错误")[:120]
    deadline = time.time() + wait_seconds
    associated = False
    while time.time() < deadline:
        cur = wifi_current_ssid()
        if cur and cur.lower() == target.lower():
            associated = True
            if _wifi_link_ready():
                return True, f"已连接到 {target}"
        time.sleep(0.8)
    if associated:
        # 本轮尚未续租时再续租一次；已续租过则直接判定失败，避免超出单周期预算
        ok_dhcp, msg_dhcp = renew_once()
        if _wifi_link_ready():
            return True, f"已连接到 {target}（{msg_dhcp or 'DHCP 续租成功'}）"
        return False, f"已关联 {target} 但未获取到 IP 或默认网关，请检查 DHCP 或稍后重试"
    return False, f"已发送连接请求，但未能确认连接到 {target}（当前：{wifi_current_ssid() or '未连接'}）"


def auto_wifi_connect(preferred: str = "", last: str = "", wait_seconds: float = 12.0,
                      exclude: list[str] | None = None) -> tuple[bool, str]:
    """掉线时的 WiFi 恢复：仅物理有线优先；无有效链路时连接候选已保存 WiFi（可排除连续失败项）。"""
    try:
        link = network.link_state()
    except Exception:
        link = {}
    if link.get("wired_ok"):
        return True, "物理有线网络已连接，保持有线，不切换 WiFi"
    current = wifi_current_ssid()
    if link.get("link_ok") and link.get("egress") == "wifi" and _wifi_link_ready():
        # 链路、IP、网关齐全时，认证问题应通过登录解决，不切换 WiFi
        return True, f"当前已连接 WiFi：{current or '未知'}"
    profiles = wifi_profiles()
    target = choose_wifi_target(preferred, profiles, current, last, exclude=exclude)
    if not target:
        return False, "未找到可用的已保存 WiFi 配置，请先在系统 WiFi 列表中连接一次"
    return wifi_connect(target, wait_seconds=wait_seconds)


def wifi_snapshot(preferred: str = "") -> dict:
    """给界面使用的 WiFi 快照：当前 SSID、已保存网络、首选设置与链路摘要。"""
    current = wifi_current_ssid()
    profiles = wifi_profiles()
    try:
        link = network.link_state()
    except Exception:
        link = {}
    return {
        "ssid": current,
        "profiles": profiles,
        "preferred": str(preferred or ""),
        "link": {k: link.get(k) for k in ("link_ok", "wired_ok", "wifi_ok", "egress", "ip", "gateway", "is_wifi")},
    }
