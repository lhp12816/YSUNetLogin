"""Windows 系统托盘图标（纯 ctypes 实现，不引入 Pillow / pystray，避免增大 exe）。

- 支持「最小化到托盘」：隐藏窗口后驻留通知区域，左键恢复主窗口，右键弹出菜单；
- 右键菜单顶部显示当前连接账号（姓名）与运营商（由 App.set_menu_header 更新）；
- 资源管理器重启后自动重新注册托盘图标。
"""

from __future__ import annotations

import ctypes
import os
import sys
import threading
import time
from ctypes import wintypes
from typing import Callable

WM_APP = 0x8000
WM_TRAY_CALLBACK = WM_APP + 1
WM_TRAY_TIP = WM_APP + 2
WM_TRAY_BALLOON = WM_APP + 3
WM_COMMAND = 0x0111
WM_CLOSE = 0x0010
WM_DESTROY = 0x0002
WM_NULL = 0x0000
WM_LBUTTONUP = 0x0202
WM_LBUTTONDBLCLK = 0x0203
WM_RBUTTONUP = 0x0205

NIM_ADD = 0
NIM_MODIFY = 1
NIM_DELETE = 2
NIF_MESSAGE = 0x00000001
NIF_ICON = 0x00000002
NIF_TIP = 0x00000004
NIF_INFO = 0x00000010
NIIF_INFO = 0x00000001

MF_STRING = 0x00000000
MF_SEPARATOR = 0x00000800
TPM_RIGHTBUTTON = 0x0002
TPM_LEFTALIGN = 0x0000
TPM_RETURNCMD = 0x0100

IMAGE_ICON = 1
LR_LOADFROMFILE = 0x0010
SM_CXSMICON = 49
SM_CYSMICON = 50

CMD_SHOW = 1001
CMD_CHECK = 1002
CMD_QUIT = 1003

TRAY_CLASS_NAME = "YSUNetLoginTrayWnd"
TRAY_TITLE = "YSUNetLoginTray"
TRAY_UID = 1


if sys.platform == "win32":
    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
else:  # pragma: no cover - 仅 Windows 实现
    _user32 = _shell32 = _kernel32 = None


class GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]


class NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("hWnd", ctypes.c_void_p),
        ("uID", wintypes.UINT),
        ("uFlags", wintypes.UINT),
        ("uCallbackMessage", wintypes.UINT),
        ("hIcon", ctypes.c_void_p),
        ("szTip", wintypes.WCHAR * 128),
        ("dwState", wintypes.DWORD),
        ("dwStateMask", wintypes.DWORD),
        ("szInfo", wintypes.WCHAR * 256),
        ("uTimeoutOrVersion", wintypes.UINT),
        ("szInfoTitle", wintypes.WCHAR * 64),
        ("dwInfoFlags", wintypes.DWORD),
        ("guidItem", GUID),
        ("hBalloonIcon", ctypes.c_void_p),
    ]


WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t)


class WNDCLASSW(ctypes.Structure):
    _fields_ = [
        ("style", wintypes.UINT),
        ("lpfnWndProc", WNDPROC),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", ctypes.c_void_p),
        ("hIcon", ctypes.c_void_p),
        ("hCursor", ctypes.c_void_p),
        ("hbrBackground", ctypes.c_void_p),
        ("lpszMenuName", ctypes.c_wchar_p),
        ("lpszClassName", ctypes.c_wchar_p),
    ]


class POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


class MSG(ctypes.Structure):
    _fields_ = [
        ("hwnd", ctypes.c_void_p),
        ("message", wintypes.UINT),
        ("wParam", ctypes.c_size_t),
        ("lParam", ctypes.c_ssize_t),
        ("time", wintypes.DWORD),
        ("pt", POINT),
    ]


def _setup_prototypes() -> None:
    if _user32 is None:
        return
    u, k = _user32, _kernel32
    u.DefWindowProcW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t]
    u.DefWindowProcW.restype = ctypes.c_ssize_t
    u.RegisterClassW.argtypes = [ctypes.POINTER(WNDCLASSW)]
    u.RegisterClassW.restype = wintypes.ATOM
    u.UnregisterClassW.argtypes = [ctypes.c_wchar_p, ctypes.c_void_p]
    u.UnregisterClassW.restype = wintypes.BOOL
    u.CreateWindowExW.argtypes = [wintypes.DWORD, ctypes.c_wchar_p, ctypes.c_wchar_p, wintypes.DWORD,
                                  ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                  ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
    u.CreateWindowExW.restype = ctypes.c_void_p
    u.DestroyWindow.argtypes = [ctypes.c_void_p]
    u.DestroyWindow.restype = wintypes.BOOL
    u.PostMessageW.argtypes = [ctypes.c_void_p, wintypes.UINT, ctypes.c_size_t, ctypes.c_ssize_t]
    u.PostMessageW.restype = wintypes.BOOL
    u.PostQuitMessage.argtypes = [ctypes.c_int]
    u.GetMessageW.argtypes = [ctypes.POINTER(MSG), ctypes.c_void_p, wintypes.UINT, wintypes.UINT]
    u.GetMessageW.restype = ctypes.c_int
    u.TranslateMessage.argtypes = [ctypes.POINTER(MSG)]
    u.DispatchMessageW.argtypes = [ctypes.POINTER(MSG)]
    u.DispatchMessageW.restype = ctypes.c_ssize_t
    u.LoadImageW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, wintypes.UINT, ctypes.c_int, ctypes.c_int, wintypes.UINT]
    u.LoadImageW.restype = ctypes.c_void_p
    u.LoadIconW.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    u.LoadIconW.restype = ctypes.c_void_p
    u.DestroyIcon.argtypes = [ctypes.c_void_p]
    u.DestroyIcon.restype = wintypes.BOOL
    u.GetSystemMetrics.argtypes = [ctypes.c_int]
    u.GetSystemMetrics.restype = ctypes.c_int
    u.CreatePopupMenu.restype = ctypes.c_void_p
    u.AppendMenuW.argtypes = [ctypes.c_void_p, wintypes.UINT, ctypes.c_size_t, ctypes.c_wchar_p]
    u.AppendMenuW.restype = wintypes.BOOL
    u.TrackPopupMenu.argtypes = [ctypes.c_void_p, wintypes.UINT, ctypes.c_int, ctypes.c_int,
                                 ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p]
    u.TrackPopupMenu.restype = ctypes.c_size_t
    u.DestroyMenu.argtypes = [ctypes.c_void_p]
    u.DestroyMenu.restype = wintypes.BOOL
    u.GetCursorPos.argtypes = [ctypes.POINTER(POINT)]
    u.GetCursorPos.restype = wintypes.BOOL
    u.SetForegroundWindow.argtypes = [ctypes.c_void_p]
    u.SetForegroundWindow.restype = wintypes.BOOL
    u.RegisterWindowMessageW.argtypes = [ctypes.c_wchar_p]
    u.RegisterWindowMessageW.restype = wintypes.UINT
    k.GetModuleHandleW.argtypes = [ctypes.c_wchar_p]
    k.GetModuleHandleW.restype = ctypes.c_void_p
    _shell32.Shell_NotifyIconW.argtypes = [wintypes.DWORD, ctypes.POINTER(NOTIFYICONDATAW)]
    _shell32.Shell_NotifyIconW.restype = wintypes.BOOL


_setup_prototypes()


class TrayIcon:
    """在独立线程创建隐藏窗口并托管 Shell_NotifyIcon 托盘图标。"""

    def __init__(self, icon_path: str, tooltip: str = "YSUNetLogin",
                 on_show: Callable[[], None] | None = None,
                 on_check: Callable[[], None] | None = None,
                 on_quit: Callable[[], None] | None = None):
        self.icon_path = str(icon_path or "")
        self._tooltip = str(tooltip or "YSUNetLogin")[:127]
        self.on_show = on_show
        self.on_check = on_check
        self.on_quit = on_quit
        self.hwnd: int = 0
        self.error = ""
        self._ready = threading.Event()
        self._thread: threading.Thread | None = None
        self._wndproc = None
        self._icon_handle = 0
        self._nid: NOTIFYICONDATAW | None = None
        self._balloon: tuple[str, str] | None = None
        self._header: list[str] = []
        self._taskbar_created_msg = 0
        self._stop_requested = False
        self._hinst = 0
        self._last_left_click = 0.0
        self._lock = threading.Lock()

    # ---- 外部接口 -----------------------------------------------------
    def start(self, timeout: float = 4.0) -> bool:
        if sys.platform != "win32":
            self.error = "仅支持 Windows"
            return False
        if self._thread and self._thread.is_alive():
            return bool(self.hwnd)
        self._thread = threading.Thread(target=self._run, name="YSUNetLoginTray", daemon=True)
        self._thread.start()
        self._ready.wait(timeout)
        return bool(self.hwnd)

    def stop(self, timeout: float = 2.0) -> None:
        self._stop_requested = True
        hwnd = self.hwnd
        if hwnd:
            try:
                _user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
            except Exception:
                pass
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout)

    def set_tooltip(self, text: str) -> None:
        self._tooltip = str(text or "YSUNetLogin")[:127]
        hwnd = self.hwnd
        if hwnd:
            try:
                _user32.PostMessageW(hwnd, WM_TRAY_TIP, 0, 0)
            except Exception:
                pass

    def notify(self, title: str, text: str) -> None:
        self._balloon = (str(title or "YSUNetLogin")[:63], str(text or "")[:255])
        hwnd = self.hwnd
        if hwnd:
            try:
                _user32.PostMessageW(hwnd, WM_TRAY_BALLOON, 0, 0)
            except Exception:
                pass

    def set_menu_header(self, lines: list[str]) -> None:
        """更新右键菜单顶部信息行（如连接账号/姓名与运营商）。"""
        self._header = [str(x).strip()[:80] for x in (lines or []) if str(x).strip()][:3]

    def post_command(self, cmd: int) -> None:
        hwnd = self.hwnd
        if hwnd:
            _user32.PostMessageW(hwnd, WM_COMMAND, int(cmd), 0)

    # ---- 线程内部 -----------------------------------------------------
    def _base_nid(self) -> NOTIFYICONDATAW:
        nid = NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        nid.hWnd = self.hwnd
        nid.uID = TRAY_UID
        return nid

    def _load_icon(self) -> int:
        hicon = 0
        if self.icon_path and os.path.exists(self.icon_path):
            cx = _user32.GetSystemMetrics(SM_CXSMICON) or 16
            cy = _user32.GetSystemMetrics(SM_CYSMICON) or 16
            hicon = _user32.LoadImageW(None, self.icon_path, IMAGE_ICON, cx, cy, LR_LOADFROMFILE)
        if not hicon:
            hicon = _user32.LoadIconW(None, ctypes.c_void_p(32512))  # IDI_APPLICATION
        return int(hicon or 0)

    def _add_icon(self) -> bool:
        nid = self._base_nid()
        nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
        nid.uCallbackMessage = WM_TRAY_CALLBACK
        nid.hIcon = self._icon_handle or None
        nid.szTip = self._tooltip
        self._nid = nid
        ok = bool(_shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid)))
        if not ok:
            self.error = f"Shell_NotifyIconW(NIM_ADD) 失败，GetLastError={ctypes.get_last_error()}"
        return ok

    def _modify_tip(self) -> None:
        if not self.hwnd:
            return
        nid = self._base_nid()
        nid.uFlags = NIF_TIP
        nid.szTip = self._tooltip
        _shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(nid))

    def _show_balloon(self) -> None:
        if not self.hwnd or not self._balloon:
            return
        title, text = self._balloon
        self._balloon = None
        nid = self._base_nid()
        nid.uFlags = NIF_INFO
        nid.szInfoTitle = title
        nid.szInfo = text
        nid.dwInfoFlags = NIIF_INFO
        _shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(nid))

    def _dispatch(self, cmd: int) -> None:
        cb = {CMD_SHOW: self.on_show, CMD_CHECK: self.on_check, CMD_QUIT: self.on_quit}.get(int(cmd))
        if not cb:
            return

        def runner() -> None:
            try:
                cb()
            except Exception:
                pass

        threading.Thread(target=runner, daemon=True).start()

    def menu_labels(self) -> list[tuple[str, int]]:
        """右键菜单项目：(文本, 命令)；命令为 0 的顶部信息行只展示不可执行，-1 为分隔线。"""
        items = [(line, 0) for line in self._header]
        if items:
            items.append(("", -1))
        return items + [("显示主界面", CMD_SHOW), ("立即检测并重连", CMD_CHECK), ("", -1),
                        ("退出 YSUNetLogin", CMD_QUIT)]

    def _show_menu(self) -> None:
        hmenu = _user32.CreatePopupMenu()
        if not hmenu:
            return
        for text, cmd in self.menu_labels():
            if cmd < 0:
                _user32.AppendMenuW(hmenu, MF_SEPARATOR, 0, None)
            else:
                _user32.AppendMenuW(hmenu, MF_STRING, cmd, text)
        pt = POINT()
        _user32.GetCursorPos(ctypes.byref(pt))
        _user32.SetForegroundWindow(self.hwnd)
        cmd = _user32.TrackPopupMenu(hmenu, TPM_RIGHTBUTTON | TPM_RETURNCMD | TPM_LEFTALIGN,
                                     pt.x, pt.y, 0, self.hwnd, None)
        _user32.DestroyMenu(hmenu)
        _user32.PostMessageW(self.hwnd, WM_NULL, 0, 0)
        if cmd:
            self._dispatch(int(cmd))

    def _wndproc_impl(self, hwnd, msg, wparam, lparam):
        try:
            if msg == WM_TRAY_CALLBACK:
                event = int(lparam) & 0xFFFF
                if event in (WM_LBUTTONUP, WM_LBUTTONDBLCLK):
                    # 左键单击/双击：显示并唤起主窗口；250ms 内去重，避免双击触发两次反馈
                    now = time.time()
                    if now - self._last_left_click >= 0.25:
                        self._last_left_click = now
                        self._dispatch(CMD_SHOW)
                    return 0
                elif event == WM_RBUTTONUP:
                    self._show_menu()
                return 0
            if msg == WM_TRAY_TIP:
                self._modify_tip()
                return 0
            if msg == WM_TRAY_BALLOON:
                self._show_balloon()
                return 0
            if msg == WM_COMMAND:
                self._dispatch(int(wparam) & 0xFFFF)
                return 0
            if msg == WM_CLOSE:
                _user32.DestroyWindow(hwnd)
                return 0
            if msg == WM_DESTROY:
                _user32.PostQuitMessage(0)
                return 0
            if self._taskbar_created_msg and msg == self._taskbar_created_msg:
                self._add_icon()
                return 0
        except Exception:
            pass
        return _user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    def _run(self) -> None:
        try:
            hinst = _kernel32.GetModuleHandleW(None)
            self._hinst = int(hinst or 0)
            self._taskbar_created_msg = int(_user32.RegisterWindowMessageW("TaskbarCreated") or 0)
            self._wndproc = WNDPROC(self._wndproc_impl)
            wc = WNDCLASSW()
            wc.style = 0
            wc.lpfnWndProc = self._wndproc
            wc.cbClsExtra = 0
            wc.cbWndExtra = 0
            wc.hInstance = hinst
            wc.hIcon = 0
            wc.hCursor = 0
            wc.hbrBackground = 0
            wc.lpszMenuName = None
            wc.lpszClassName = TRAY_CLASS_NAME
            atom = _user32.RegisterClassW(ctypes.byref(wc))
            if not atom and ctypes.get_last_error() == 1410:
                # 同一进程内关闭后再次启用托盘：清理旧窗口类后重新注册（避免沿用旧 WNDPROC）
                _user32.UnregisterClassW(TRAY_CLASS_NAME, hinst)
                atom = _user32.RegisterClassW(ctypes.byref(wc))
            if not atom:
                self.error = f"RegisterClassW 失败，GetLastError={ctypes.get_last_error()}"
                self._ready.set()
                return
            hwnd = _user32.CreateWindowExW(0, TRAY_CLASS_NAME, TRAY_TITLE, 0, 0, 0, 0, 0,
                                           None, None, hinst, None)
            if not hwnd:
                self.error = f"CreateWindowExW 失败，GetLastError={ctypes.get_last_error()}"
                self._ready.set()
                return
            self.hwnd = int(hwnd)
            self._icon_handle = self._load_icon()
            ok = False
            for _ in range(5):
                if self._add_icon():
                    ok = True
                    break
                time.sleep(0.3)
            if not ok:
                self._ready.set()
                self.stop()
                return
            self._ready.set()
            msg = MSG()
            while True:
                ret = _user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
                if ret <= 0:
                    break
                _user32.TranslateMessage(ctypes.byref(msg))
                _user32.DispatchMessageW(ctypes.byref(msg))
        except Exception as exc:
            self.error = f"{type(exc).__name__}: {exc}"
            self._ready.set()
        finally:
            try:
                if self.hwnd:
                    nid = self._base_nid()
                    _shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(nid))
            except Exception:
                pass
            try:
                if self._icon_handle:
                    _user32.DestroyIcon(ctypes.c_void_p(self._icon_handle))
            except Exception:
                pass
            try:
                if self._hinst:
                    _user32.UnregisterClassW(TRAY_CLASS_NAME, ctypes.c_void_p(self._hinst))
            except Exception:
                pass
            self.hwnd = 0
            self._ready.set()
