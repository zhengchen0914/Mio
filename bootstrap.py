"""bootstrap.py — 零配置引擎就绪：自动拉起 Everything，用户无感。

策略（按序）：
1. SDK IPC 已通 → 直接就绪；
2. 本机装过 Everything → 以 `-startup` 静默启动客户端（不弹窗口）；
3. 没装过 → 释放内置便携版 Everything（MIT 式许可，见
   vendor/everything-portable/License.txt）到 %LOCALAPPDATA%\\Mio\\everything，
   以静默托盘配置 + `-startup` 启动。

MIO_FORCE_PORTABLE=1 可跳过第 2 步，强制走便携版（测试用）。
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

from everything import Everything

PORTABLE_INI = """\
[Everything]
minimized=1
minimize_to_tray=1
run_in_background=1
show_tray_icon=1
check_for_updates_on_startup=0
"""


def _root() -> Path:
    """frozen（PyInstaller）时数据在 _MEIPASS，源码时为项目根。"""
    if getattr(sys, "frozen", False):
        return Path(sys._MEIPASS)  # type: ignore[attr-defined]
    return Path(__file__).resolve().parent


def _data_dir() -> Path:
    base = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local")))
    return base / "Mio" / "everything"


def ipc_alive() -> bool:
    """SDK 能否连上 Everything 客户端（版本全 0 = IPC 失败）。"""
    try:
        return Everything().version() != "0.0.0.0"
    except Exception:
        return False


def find_installed() -> str | None:
    candidates = [
        Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Everything" / "Everything.exe",
        Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Everything" / "Everything.exe",
        Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Everything" / "Everything.exe",
    ]
    for p in candidates:
        if p.is_file():
            return str(p)
    return None


def _deploy_portable() -> Path | None:
    src = _root() / "vendor" / "everything-portable"
    bundled = src / "Everything.exe"
    if not bundled.is_file():
        return None
    dst = _data_dir()
    dst.mkdir(parents=True, exist_ok=True)
    exe = dst / "Everything.exe"
    if not exe.exists() or exe.stat().st_size != bundled.stat().st_size:
        shutil.copy2(bundled, exe)
    lic = dst / "License.txt"
    if not lic.exists():
        shutil.copy2(src / "License.txt", lic)
    ini = dst / "Everything.ini"
    if not ini.exists():
        ini.write_text(PORTABLE_INI, encoding="utf-8")
    return exe


def ensure_ready(timeout: float = 30.0) -> bool:
    """让 Everything 引擎就绪；返回是否成功。阻塞调用，请放工作线程。"""
    if ipc_alive():
        return True
    exe: str | None = None
    if os.environ.get("MIO_FORCE_PORTABLE") != "1":
        exe = find_installed()
    if exe is None:
        portable = _deploy_portable()
        exe = str(portable) if portable else None
    if exe is None:
        return False
    try:
        # -startup：后台运行，不显示任何搜索窗口（官方命令行开关，1.4 实测可用）
        subprocess.Popen([exe, "-startup"], cwd=str(Path(exe).parent))
    except OSError:
        return False
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if ipc_alive():
            return True
        time.sleep(0.5)
    return ipc_alive()
