#!/usr/bin/env pythonw
"""小波桌宠启动入口：双击运行、打包成 exe 后运行，都不打开控制台窗口。"""

import sys
import traceback
from pathlib import Path


def _resource_dir() -> Path:
    """资源根目录：源码运行时是脚本所在目录，PyInstaller 打包后是解包临时目录。"""
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS)
    return Path(__file__).resolve().parent


APP_DIR = _resource_dir()
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))


def _report_fatal_error() -> None:
    text = traceback.format_exc()
    try:
        import os

        base = Path(os.environ.get("APPDATA", str(APP_DIR))) / "XiaoboPet"
        base.mkdir(parents=True, exist_ok=True)
        (base / "error.log").write_text(text, encoding="utf-8")
    except Exception:
        pass
    try:
        from xiaobo.win32 import message_box_error

        message_box_error("小波桌宠启动失败", text[-1500:])
    except Exception:
        pass


def _self_check() -> int:
    """打包后的冒烟检查：确认动作目录、气泡和帧包都能从资源目录读取。"""
    try:
        from xiaobo.actions import load_catalog
        from xiaobo.bubbles import load_bubbles
        from xiaobo.frames import load_pack, validate_action

        assets = APP_DIR / "assets"
        catalog = load_catalog(assets)
        bubbles = load_bubbles(assets)
        if len(catalog) < 1 or not bubbles:
            return 1
        for action in catalog:
            if not (assets / action.file).exists():
                return 1
            validate_action(action, load_pack(assets / action.file, action.key, compact=True))
        return 0
    except Exception:
        return 1


def main() -> int:
    if "--check" in sys.argv[1:]:
        return _self_check()
    from xiaobo.app import main as run_app

    return run_app(APP_DIR)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except SystemExit:
        raise
    except BaseException:
        _report_fatal_error()
        sys.exit(1)
