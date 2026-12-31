"""YSUNetLogin WebView2 版启动入口（源码运行与 PyInstaller 打包共用）。

启动前会做一次可移植性预检：
1. 检查 .NET Framework 4.7.2+（pythonnet / WinForms 后端依赖）；
2. 检查 WebView2 运行时；缺失时调用随程序打包的微软官方引导安装器静默安装，
   安装失败或无法联网时给出中文提示并引导到官方下载页。
"""

import ctypes
import os
import subprocess
import sys
import tempfile
import traceback
import webbrowser

ROOT = os.path.dirname(os.path.abspath(__file__))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

WINDOW_TITLE = "YSUNetLogin"
WEBVIEW2_CLIENT = "{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
WEBVIEW2_DOWNLOAD_URL = "https://developer.microsoft.com/zh-cn/microsoft-edge/webview2/"
DOTNET_DOWNLOAD_URL = "https://dotnet.microsoft.com/zh-cn/download/dotnet-framework/net472"
MIN_DOTNET_RELEASE = 461808  # .NET Framework 4.7.2
_WEBVIEW2_INSTALLER = "redist/MicrosoftEdgeWebview2Setup.exe"


def _resource_file(rel: str) -> str:
    base = getattr(sys, "_MEIPASS", None) or ROOT
    return os.path.join(base, rel.replace("/", os.sep))


def _message_box(text: str, flags: int = 0x10) -> int:
    """显示中文消息框；非 Windows 或失败时退回标准输出。"""
    try:
        return int(ctypes.windll.user32.MessageBoxW(None, text, WINDOW_TITLE, flags))
    except Exception:
        try:
            print(text)
        except Exception:
            pass
        return 1


def _ask_yes_no(text: str) -> bool:
    # MB_YESNO (0x4) | MB_ICONQUESTION (0x20)；返回 IDYES=6
    return _message_box(text, 0x4 | 0x20) == 6


def detect_webview2_version() -> str:
    """读取注册表判断 WebView2 运行时是否已安装，返回版本号或空串。"""
    try:
        import winreg
    except Exception:
        return ""
    locations = (
        (winreg.HKEY_LOCAL_MACHINE, rf"SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{WEBVIEW2_CLIENT}"),
        (winreg.HKEY_LOCAL_MACHINE, rf"SOFTWARE\Microsoft\EdgeUpdate\Clients\{WEBVIEW2_CLIENT}"),
        (winreg.HKEY_CURRENT_USER, rf"Software\Microsoft\EdgeUpdate\Clients\{WEBVIEW2_CLIENT}"),
    )
    for root, path in locations:
        try:
            with winreg.OpenKey(root, path) as key:
                value, _ = winreg.QueryValueEx(key, "pv")
                version = str(value or "").strip()
                if version and version != "0.0.0.0":
                    return version
        except Exception:
            continue
    return ""


def detect_dotnet_release() -> int:
    """读取 .NET Framework 4.x 的 Release 值（4.7.2 = 461808，4.8 = 528040）。"""
    try:
        import winreg
    except Exception:
        return 0
    for path in (r"SOFTWARE\Microsoft\NET Framework Setup\NDP\v4\Full",
                 r"SOFTWARE\WOW6432Node\Microsoft\NET Framework Setup\NDP\v4\Full"):
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path) as key:
                value, _ = winreg.QueryValueEx(key, "Release")
                return int(value)
        except Exception:
            continue
    return 0


def install_webview2_runtime(timeout: float = 300.0) -> bool:
    """调用随程序打包的微软官方引导安装器静默安装 WebView2 运行时。"""
    installer = _resource_file(_WEBVIEW2_INSTALLER)
    if not os.path.exists(installer):
        return False
    try:
        subprocess.run(
            [installer, "/silent", "/install"],
            timeout=timeout,
            creationflags=0x08000000,  # CREATE_NO_WINDOW
        )
    except Exception:
        pass
    return bool(detect_webview2_version())


def ensure_runtime_environment() -> bool:
    """启动前预检系统组件；全部满足返回 True，否则给出中文提示并返回 False。"""
    if detect_dotnet_release() < MIN_DOTNET_RELEASE:
        text = (
            "YSUNetLogin 需要 .NET Framework 4.7.2 或更高版本才能显示界面。\n\n"
            "Windows 10（1809 及以上）与 Windows 11 已自带该组件；当前系统可能版本过低或组件缺失。\n\n"
            "是否打开微软官方下载页面？"
        )
        if _ask_yes_no(text):
            try:
                webbrowser.open(DOTNET_DOWNLOAD_URL)
            except Exception:
                pass
        return False

    if detect_webview2_version():
        return True

    text = (
        "YSUNetLogin 需要 Microsoft Edge WebView2 运行时来显示界面，当前电脑尚未安装。\n\n"
        "是否立即自动安装？\n"
        "安装包已随程序内置（微软官方组件），约需 1-2 分钟，期间请保持联网。"
    )
    if _ask_yes_no(text):
        if install_webview2_runtime():
            return True
        text = (
            "未能自动安装 Microsoft Edge WebView2 运行时。\n\n"
            "请确认电脑已联网（校园网未登录时可用手机热点），或手动下载安装：\n"
            "https://developer.microsoft.com/zh-cn/microsoft-edge/webview2/\n\n"
            "是否打开官方下载页面？"
        )
        if _ask_yes_no(text):
            try:
                webbrowser.open(WEBVIEW2_DOWNLOAD_URL)
            except Exception:
                pass
    return False


def _report_fatal():
    detail = traceback.format_exc()
    log_path = os.path.join(tempfile.gettempdir(), "YSUNetLogin_crash.log")
    try:
        with open(log_path, "w", encoding="utf-8") as fh:
            fh.write(detail)
    except Exception:
        pass
    try:
        last_line = [ln for ln in detail.strip().splitlines() if ln.strip()][-1]
    except Exception:
        last_line = "未知错误"
    message = ("YSUNetLogin 启动失败。\n\n请确认系统已安装 WebView2 运行时（Windows 11 自带），"
               "或将以下信息反馈给开发者：\n" + last_line[:300] + "\n\n日志：" + log_path)
    _message_box(message, 0x10)


def _arg_value(argv: list[str], flag: str) -> str:
    if flag in argv:
        idx = argv.index(flag)
        if idx + 1 < len(argv):
            return argv[idx + 1]
    return ""


def _run_cli_mode() -> int | None:
    """无界面维护模式：--daemon / --watchdog / --install-service / --uninstall-service。"""
    argv = list(sys.argv[1:])
    args = set(argv)
    if "--daemon" in args:
        from app import daemon
        return daemon.run_daemon(once="--once" in args)
    if "--watchdog" in args:
        from app import daemon
        return daemon.run_watchdog()
    action = "install" if "--install-service" in args else ("uninstall" if "--uninstall-service" in args else "")
    if action:
        user_dir = _arg_value(argv, "--user-dir")
        if user_dir:
            # 提权子进程沿用调用者的配置目录（即使 UAC 使用了其他管理员账户也不串目录）
            os.environ["YSUNET_USER_DIR"] = user_dir
        job_id = "".join(ch for ch in _arg_value(argv, "--job-id") if ch.isalnum() or ch in "-_")[:64]
        user_sid = _arg_value(argv, "--user-sid")
        from app import daemon
        try:
            if action == "install":
                ok, msg = daemon.install_service(user_sid)
            else:
                ok, msg = daemon.uninstall_service()
        except Exception as exc:
            ok, msg = False, f"执行异常：{type(exc).__name__}: {exc}"
        daemon.write_action_result(action, job_id, ok, msg)
        return 0 if ok else 1
    return None


if __name__ == "__main__":
    try:
        cli_code = _run_cli_mode()
        if cli_code is not None:
            sys.exit(cli_code)
        if not ensure_runtime_environment():
            sys.exit(2)
        from app.web_app import main

        main()
    except SystemExit:
        pass
    except BaseException:
        _report_fatal()
        sys.exit(1)
