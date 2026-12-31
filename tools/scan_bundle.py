import os
import shutil
import tempfile
from pathlib import Path

from PyInstaller.archive.readers import CArchiveReader
import pefile

ROOT = Path(__file__).resolve().parent.parent
_CANDIDATES = [
    ROOT / "dist" / "YSUNetLogin.exe",
    ROOT.parent / "YSUNetLogin.exe",
    ROOT.parent.parent / "YSUNetLogin.exe",
]
EXE = str(next((p for p in _CANDIDATES if p.exists()), _CANDIDATES[0]))
if not Path(EXE).exists():
    raise SystemExit("未找到 YSUNetLogin.exe，请先执行 build.ps1 或从上一级目录运行本脚本。")
r = CArchiveReader(EXE)
tmp = tempfile.mkdtemp(prefix="ysu_scan_")
bundled = set()
bins = []
SYSTEM = {
    "kernel32.dll", "user32.dll", "advapi32.dll", "shell32.dll", "ole32.dll", "oleaut32.dll",
    "gdi32.dll", "gdiplus.dll", "msvcrt.dll", "ntdll.dll", "ws2_32.dll", "winmm.dll", "comctl32.dll",
    "comdlg32.dll", "version.dll", "crypt32.dll", "bcrypt.dll", "rpcrt4.dll", "shlwapi.dll",
    "iphlpapi.dll", "userenv.dll", "wintrust.dll", "secur32.dll", "netapi32.dll", "mpr.dll",
    "dnsapi.dll", "setupapi.dll", "usp10.dll", "uxtheme.dll", "dwmapi.dll", "imm32.dll",
    "winspool.drv", "mswsock.dll", "msimg32.dll", "psapi.dll", "dbghelp.dll", "clbcatq.dll",
    "combase.dll", "shcore.dll", "powrprof.dll", "cabinet.dll", "wldap32.dll", "normaliz.dll",
    "ncrypt.dll", "profapi.dll", "wtsapi32.dll", "wer.dll", "winhttp.dll", "wininet.dll",
    "dxgi.dll", "d3d11.dll", "dwrite.dll", "opengl32.dll", "glu32.dll", "mscoree.dll",
    "mshtml.dll", "urlmon.dll", "msvcp140.dll", "vcruntime140.dll", "vcruntime140_1.dll",
    "propsys.dll", "oleacc.dll", "uiautomationcore.dll", "ntdsapi.dll", "wkscli.dll",
    "ucrtbase.dll", "ucrtbased.dll", "msvcp140_1.dll", "msvcp140_2.dll", "concrt140.dll",
}
try:
    for name, _entry in r.toc.items():
        if name.lower().endswith((".dll", ".pyd", ".exe")):
            data = r.extract(name)
            if not data:
                continue
            out = os.path.join(tmp, name.replace("\\", "_"))
            with open(out, "wb") as fh:
                fh.write(data)
            bins.append((name, out))
            bundled.add(os.path.basename(name).lower())
    missing = {}
    for name, path in bins:
        try:
            pe = pefile.PE(path, fast_load=True)
            pe.parse_data_directories(directories=[
                pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_IMPORT"],
                pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_DELAY_IMPORT"],
            ])
        except Exception:
            continue
        deps = set()
        for attr in ("DIRECTORY_ENTRY_IMPORT", "DIRECTORY_ENTRY_DELAY_IMPORT"):
            for entry in getattr(pe, attr, []) or []:
                deps.add(entry.dll.decode("ascii", "ignore").lower())
        for d in deps:
            if d in bundled or d.startswith("api-ms-win-") or d.startswith("ext-ms-win-") or d in SYSTEM:
                continue
            missing.setdefault(d, []).append(name)
    for d, users in sorted(missing.items()):
        print("NOT BUNDLED:", d, "<-", ", ".join(users[:4]))
    print("scanned binaries:", len(bins), "bundled dll/pyd names:", len(bundled))
    print("msvcp140 bundled:", "msvcp140.dll" in bundled)
finally:
    shutil.rmtree(tmp, ignore_errors=True)
