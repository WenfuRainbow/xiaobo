"""开机自动启动：通过 HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Run 管理。

不再调用 PowerShell 创建 .lnk 快捷方式，避免触发安全软件对
`powershell -ExecutionPolicy Bypass -EncodedCommand` 的误报拦截和主线程阻塞。
启用或关闭时会顺带清理历史遗留的 Startup 文件夹快捷方式。
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

try:
    import winreg
except ImportError:  # pragma: no cover - 非 Windows 环境兜底
    winreg = None  # type: ignore[assignment]

RUN_KEY_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
VALUE_NAME = "XiaoboPet"
LEGACY_SHORTCUT_NAME = "小波桌宠.lnk"


def legacy_shortcut_path() -> Path:
    appdata = os.environ.get("APPDATA")
    root = Path(appdata) if appdata else Path.home() / "AppData" / "Roaming"
    return root / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup" / LEGACY_SHORTCUT_NAME


def launcher_exe() -> str:
    """优先用 pythonw.exe 启动，避免开机时闪黑框；打包成 exe 时直接用 exe 自身。"""
    if getattr(sys, "frozen", False):
        return str(Path(sys.executable).resolve())
    exe = Path(sys.executable)
    if exe.name.lower() == "pythonw.exe":
        return str(exe)
    sibling = exe.with_name("pythonw.exe")
    if sibling.exists():
        return str(sibling)
    return "pythonw.exe"


def build_command(app_dir: Path) -> str:
    """生成写入注册表 Run 键的启动命令行。"""
    if getattr(sys, "frozen", False):
        exe = Path(sys.executable).resolve()
        return '"%s"' % exe
    app_dir = Path(app_dir).resolve()
    script = app_dir / "xiaobo_pet.pyw"
    if not script.exists():
        raise FileNotFoundError("找不到启动脚本：%s" % script)
    return '"%s" "%s"' % (launcher_exe(), script)


def is_enabled() -> bool:
    if winreg is None:
        return False
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY_PATH, 0, winreg.KEY_READ) as key:
            val, _ = winreg.QueryValueEx(key, VALUE_NAME)
            return bool(val)
    except OSError:
        return False


def _cleanup_legacy_shortcut() -> None:
    try:
        lnk = legacy_shortcut_path()
        if lnk.exists():
            lnk.unlink()
    except OSError:
        pass


def set_enabled(enabled: bool, app_dir: Path) -> bool:
    """写入或删除当前用户开机自启注册表项；返回是否成功。"""
    if winreg is None:
        return False
    _cleanup_legacy_shortcut()
    if not enabled:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY_PATH, 0, winreg.KEY_SET_VALUE) as key:
                try:
                    winreg.DeleteValue(key, VALUE_NAME)
                except FileNotFoundError:
                    pass
            return True
        except OSError:
            return False
    try:
        cmd = build_command(app_dir)
    except OSError:
        return False
    try:
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUN_KEY_PATH, 0, winreg.KEY_SET_VALUE) as key:
            winreg.SetValueEx(key, VALUE_NAME, 0, winreg.REG_SZ, cmd)
        return True
    except OSError:
        return False
