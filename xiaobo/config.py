"""设置保存：窗口位置与「始终置顶」存在 %APPDATA%\\XiaoboPet\\config.json。"""

from __future__ import annotations

import json
import math
import os
from pathlib import Path
from typing import Dict, Tuple

from .render import HEIGHT, WIDTH

APP_DIR_NAME = "XiaoboPet"
MARGIN_RIGHT = 24
MARGIN_BOTTOM = 8

Bounds = Tuple[int, int, int, int]  # (x, y, width, height)


def default_config_dir() -> Path:
    base = os.environ.get("APPDATA")
    root = Path(base) if base else Path.home() / "AppData" / "Roaming"
    return root / APP_DIR_NAME


def default_position(work_area: Bounds) -> Tuple[int, int]:
    """主屏工作区右下角，留出边距避免贴着任务栏。"""
    wx, wy, ww, wh = work_area
    return (int(round(wx + ww - WIDTH - MARGIN_RIGHT)), int(round(wy + wh - HEIGHT - MARGIN_BOTTOM)))


def clamp_position(x: float, y: float, virtual: Bounds) -> Tuple[int, int]:
    """把窗口限制在虚拟桌面范围内，至少留出 64 点宽度和 48 点高度可抓取。"""
    vx, vy, vw, vh = virtual
    min_x = vx - WIDTH + 64
    max_x = vx + vw - 64
    min_y = vy
    max_y = vy + vh - 48
    if max_x < min_x:
        max_x = min_x
    if max_y < min_y:
        max_y = min_y
    return (int(round(max(min_x, min(max_x, x)))), int(round(max(min_y, min(max_y, y)))))


def position_visible(x: int, y: int, virtual: Bounds) -> bool:
    """保存的位置是否仍与桌面有足够的交集。"""
    vx, vy, vw, vh = virtual
    return (
        x + WIDTH > vx + 40
        and x < vx + vw - 40
        and y + 80 > vy
        and y < vy + vh - 40
    )


def default_state(work_area: Bounds) -> Dict[str, object]:
    x, y = default_position(work_area)
    return {"x": x, "y": y, "always_on_top": True}


def load_state(
    path: Path,
    work_area: Bounds,
    virtual: Bounds,
) -> Dict[str, object]:
    """读取配置；文件缺失/损坏/位置跑出屏幕时回到默认位置（保留置顶偏好）。"""
    base = default_state(work_area)
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return base
    if not isinstance(raw, dict):
        return base
    top = raw.get("always_on_top")
    top_ok = top if isinstance(top, bool) else base["always_on_top"]
    x = raw.get("x")
    y = raw.get("y")
    if (
        isinstance(x, (int, float))
        and not isinstance(x, bool)
        and math.isfinite(x)
        and isinstance(y, (int, float))
        and not isinstance(y, bool)
        and math.isfinite(y)
        and position_visible(int(x), int(y), virtual)
    ):
        cx, cy = clamp_position(x, y, virtual)
        return {"x": cx, "y": cy, "always_on_top": top_ok}
    base["always_on_top"] = top_ok
    return base


def save_state(path: Path, x: int, y: int, always_on_top: bool) -> bool:
    """原子写入配置；失败返回 False（不影响桌宠继续运行）。"""
    path = Path(path)
    data = {"x": int(x), "y": int(y), "always_on_top": bool(always_on_top)}
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, path)
        return True
    except OSError:
        return False
