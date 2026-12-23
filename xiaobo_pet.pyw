#!/usr/bin/env pythonw
"""小波桌宠启动入口：双击或放入「启动」文件夹运行，不打开控制台窗口。"""

import sys
import traceback
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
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


def main() -> int:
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
