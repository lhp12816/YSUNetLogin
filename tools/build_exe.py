"""打包脚本：WebView2 (pywebview) + PyInstaller 单文件，优化体积与启动速度。

用法： .venv\\Scripts\\python.exe tools\\build_exe.py
输出： dist\\YSUNetLogin.exe
"""
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

EXCLUDES = [
    # 旧版 CustomTkinter 界面与 Tk 运行时不再需要（WebView2 界面）
    "customtkinter", "tkinter", "_tkinter", "darkdetect",
    # 科学计算 / 其他 GUI 框架
    "numpy", "pandas", "matplotlib", "scipy", "PyQt5", "PyQt6", "PySide2", "PySide6",
    "IPython", "notebook", "jupyter", "pytest", "unittest", "pydoc", "doctest",
    # pywebview 非 Windows 平台后端
    "webview.platforms.gtk", "webview.platforms.qt", "webview.platforms.cocoa",
    "webview.platforms.cef", "webview.platforms.mshtml", "webview.platforms.edgehtml",
    "webview.platforms.android",
    # 打包工具自身、未使用的 PIL（旧版验证码模块已移除）与遗留认证模块
    "setuptools", "pip", "wheel", "pkg_resources",
    "PIL", "PIL.ImageTk", "PIL.ImageQt", "PIL.ImageShow", "PIL.ImageGrab", "PIL.PdfParser",
]


def main() -> int:
    entry = ROOT / "run_web.py"
    out_dir = ROOT / "dist"
    work_dir = ROOT / "build_pyinstaller"
    cmd = [
        sys.executable, "-m", "PyInstaller",
        "--name", "YSUNetLogin",
        "--onefile", "--windowed", "--noconfirm", "--clean",
        "--optimize", "2",
        "--disable-windowed-traceback",
        "--icon", str(ROOT / "assets" / "icon.ico"),
        "--version-file", str(ROOT / "version_info.txt"),
        "--distpath", str(out_dir),
        "--workpath", str(work_dir),
        "--specpath", str(work_dir),
        "--paths", str(ROOT),
        "--add-data", f"{ROOT / 'web'}{os.pathsep}web",
        "--add-data", f"{ROOT / 'assets' / 'icon.ico'}{os.pathsep}assets",
    ]
    # 微软官方 WebView2 引导安装器（约 1.9 MB）：目标电脑缺少运行时时由启动预检自动调用
    bootstrapper = ROOT / "redist" / "MicrosoftEdgeWebview2Setup.exe"
    if bootstrapper.exists():
        cmd += ["--add-data", f"{bootstrapper}{os.pathsep}redist"]
    else:
        print("警告：缺少 redist/MicrosoftEdgeWebview2Setup.exe，打出的 exe 将无法自动安装 WebView2 运行时")
    # conda 发行版中 _ctypes.pyd 运行时加载的 libffi（ffi-8.dll）不会被自动分析到，需显式打包；
    # 同时优先打包 conda 自带的 OpenSSL，避免误用 PATH 中其他来源的 DLL。
    conda_bin = Path(sys.base_prefix) / "Library" / "bin"
    for dll_name in ("ffi-8.dll", "libssl-3-x64.dll", "libcrypto-3-x64.dll", "libexpat.dll", "liblzma.dll"):
        dll = conda_bin / dll_name
        if dll.exists():
            cmd += ["--add-binary", f"{dll}{os.pathsep}."]
    for mod in EXCLUDES:
        cmd += ["--exclude-module", mod]
    cmd.append(str(entry))

    print(">>>", " ".join(f'"{c}"' if " " in c else c for c in cmd[:14]), "...")
    started = time.time()
    res = subprocess.run(cmd, cwd=str(ROOT))
    if res.returncode != 0:
        print("打包失败")
        return res.returncode
    exe = out_dir / "YSUNetLogin.exe"
    if exe.exists():
        print(f"打包成功: {exe}  ({exe.stat().st_size / 1024 / 1024:.2f} MB, 用时 {time.time() - started:.0f}s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
