"""开机自动启动：在用户的「启动」文件夹里创建或删除「小波桌宠.lnk」。"""

from __future__ import annotations

import base64
import os
import subprocess
import sys
from pathlib import Path
from typing import Optional

SHORTCUT_NAME = "小波桌宠.lnk"
_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def startup_dir() -> Path:
    appdata = os.environ.get("APPDATA")
    root = Path(appdata) if appdata else Path.home() / "AppData" / "Roaming"
    return root / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"


def shortcut_path() -> Path:
    return startup_dir() / SHORTCUT_NAME


def is_enabled() -> bool:
    return shortcut_path().exists()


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


def _ps_quote(value: str) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def build_create_script(
    lnk: Path,
    exe: str,
    script: Optional[Path],
    workdir: Path,
    icon: Path,
) -> str:
    """生成创建快捷方式的 PowerShell 脚本；``script`` 为 None 时不带启动参数（直接启动 exe）。"""
    parts = [
        "$ErrorActionPreference = 'Stop'",
        "$ws = New-Object -ComObject WScript.Shell",
        "$sc = $ws.CreateShortcut(%s)" % _ps_quote(lnk),
        "$sc.TargetPath = %s" % _ps_quote(exe),
    ]
    if script is not None:
        parts.append("$sc.Arguments = %s" % _ps_quote('"%s"' % script))
    parts.extend(
        [
            "$sc.WorkingDirectory = %s" % _ps_quote(workdir),
            "$sc.IconLocation = %s" % _ps_quote("%s,0" % icon),
            "$sc.Description = '小波桌宠'",
            "$sc.Save()",
        ]
    )
    return "; ".join(parts)


def encode_command(script: str) -> str:
    """把 PowerShell 脚本编码成 -EncodedCommand 用的 Base64（UTF-16LE）。

    Windows PowerShell 5.1 解析 -Command 时按系统 ANSI 代码页处理命令行，
    中文快捷方式名「小波桌宠.lnk」会被转成 ???? 导致保存失败；
    改用 -EncodedCommand 后脚本内容不再经过代码页转换。
    """
    return base64.b64encode(script.encode("utf-16le")).decode("ascii")


def _run_powershell(script: str) -> bool:
    try:
        result = subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-NonInteractive",
                "-ExecutionPolicy",
                "Bypass",
                "-EncodedCommand",
                encode_command(script),
            ],
            capture_output=True,
            timeout=25,
            creationflags=_CREATE_NO_WINDOW,
        )
        return result.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def set_enabled(enabled: bool, app_dir: Path) -> bool:
    """创建或删除启动快捷方式；返回是否成功。"""
    lnk = shortcut_path()
    if not enabled:
        try:
            if lnk.exists():
                lnk.unlink()
            return True
        except OSError:
            return False
    if getattr(sys, "frozen", False):
        # 打包成 exe：快捷方式直接指向 exe，不带脚本参数，图标用 exe 自带的图标
        exe = Path(sys.executable).resolve()
        script_arg: Optional[Path] = None
        workdir = exe.parent
        target = str(exe)
        icon = exe
    else:
        app_dir = Path(app_dir).resolve()
        script = app_dir / "xiaobo_pet.pyw"
        icon = app_dir / "assets" / "xiaobo.ico"
        if not script.exists():
            return False
        script_arg = script
        workdir = app_dir
        target = launcher_exe()
    # WScript.Shell 的 Save() 在非中文系统代码页下存不了含中文的文件名（会变成 ????），
    # 所以先用纯 ASCII 临时名创建快捷方式，再用 Python 的 Unicode 文件 API 改名。
    tmp_lnk = lnk.with_name("xiaobo_pet_%d.lnk" % os.getpid())
    ps = build_create_script(tmp_lnk, target, script_arg, workdir, icon)
    if not _run_powershell(ps):
        _remove_quietly(tmp_lnk)
        return False
    try:
        os.replace(tmp_lnk, lnk)
    except OSError:
        _remove_quietly(tmp_lnk)
        return False
    return lnk.exists()


def _remove_quietly(path: Path) -> None:
    try:
        path.unlink()
    except OSError:
        pass
