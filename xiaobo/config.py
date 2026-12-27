"""设置保存：窗口位置与用户偏好存在 %APPDATA%\\XiaoboPet\\config.json（Schema v2，兼容 v1）。"""

from __future__ import annotations

import json
import math
import os
from pathlib import Path
from typing import Any, Dict, Tuple

from .actions import QUIET_LOOP_RANGES
from .render import HEIGHT, WIDTH

APP_DIR_NAME = "XiaoboPet"
CONFIG_VERSION = 2
MARGIN_RIGHT = 24
MARGIN_BOTTOM = 8

VALID_OPACITIES = (50, 75, 100)
VALID_SCALES = (75, 100, 125)
VALID_FREQUENCIES = ("quiet", "normal", "active")
VALID_REMINDERS = (0, 45, 60)

Bounds = Tuple[int, int, int, int]  # (x, y, width, height)


def default_config_dir() -> Path:
    base = os.environ.get("APPDATA")
    root = Path(base) if base else Path.home() / "AppData" / "Roaming"
    return root / APP_DIR_NAME


def scaled_size(scale: int) -> Tuple[int, int]:
    s = scale if scale in VALID_SCALES else 100
    return (max(1, int(round(WIDTH * s / 100.0))), max(1, int(round(HEIGHT * s / 100.0))))


def default_position(work_area: Bounds, width: int = WIDTH, height: int = HEIGHT) -> Tuple[int, int]:
    """主屏工作区右下角，留出边距避免贴着任务栏。"""
    wx, wy, ww, wh = work_area
    return (
        int(round(wx + ww - width - MARGIN_RIGHT)),
        int(round(wy + wh - height - MARGIN_BOTTOM)),
    )


def clamp_position(
    x: float,
    y: float,
    bounds: Bounds,
    width: int = WIDTH,
    height: int = HEIGHT,
) -> Tuple[int, int]:
    """把窗口限制在目标区域范围内，至少留出可抓取区域。"""
    vx, vy, vw, vh = bounds
    # 限制猫体中央可抓区域，而不是可能完全透明的窗口外缘。
    grab_half = round(width * 24 / WIDTH)
    min_x = vx - width // 2 + grab_half
    max_x = vx + vw - width // 2 - grab_half
    min_y = vy
    max_y = vy + vh - round(height * 276 / HEIGHT)
    if max_x < min_x:
        max_x = min_x
    if max_y < min_y:
        max_y = min_y
    return (int(round(max(min_x, min(max_x, x)))), int(round(max(min_y, min(max_y, y)))))


def position_visible(
    x: int,
    y: int,
    bounds: Bounds,
    width: int = WIDTH,
    height: int = HEIGHT,
) -> bool:
    """保存的位置是否仍与桌面有足够的交集。"""
    vx, vy, vw, vh = bounds
    return (
        x + width > vx + 40
        and x < vx + vw - 40
        and y + min(80, height) > vy
        and y < vy + vh - 40
    )


def default_state(work_area: Bounds) -> Dict[str, Any]:
    x, y = default_position(work_area)
    return {
        "version": CONFIG_VERSION,
        "x": x,
        "y": y,
        "always_on_top": True,
        "quiet_key": "",
        "opacity": 100,
        "scale": 100,
        "frequency": "normal",
        "show_bubbles": True,
        "click_through": False,
        "auto_hide_fullscreen": True,
        "reminder_minutes": 0,
        "sound_enabled": False,
        "night_mode_auto": True,
        "activity_companion": True,
        "auto_stroll": True,
        "first_run_done": False,
        "hide_tip_shown": False,
    }


def _bool_or(raw: Dict[str, Any], key: str, default: bool) -> bool:
    val = raw.get(key)
    return val if isinstance(val, bool) else default


def load_state(
    path: Path,
    work_area: Bounds,
    virtual: Bounds,
) -> Dict[str, Any]:
    """读取配置；文件缺失/损坏/位置跑出屏幕时回到默认位置（保留合法偏好）。"""
    base = default_state(work_area)
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return base
    if not isinstance(raw, dict):
        return base

    state = dict(base)
    state["always_on_top"] = _bool_or(raw, "always_on_top", True)
    state["show_bubbles"] = _bool_or(raw, "show_bubbles", True)
    state["click_through"] = _bool_or(raw, "click_through", False)
    state["auto_hide_fullscreen"] = _bool_or(raw, "auto_hide_fullscreen", True)
    state["sound_enabled"] = _bool_or(raw, "sound_enabled", False)
    state["night_mode_auto"] = _bool_or(raw, "night_mode_auto", True)
    state["activity_companion"] = _bool_or(raw, "activity_companion", True)
    state["auto_stroll"] = _bool_or(raw, "auto_stroll", True)
    state["first_run_done"] = _bool_or(raw, "first_run_done", False)
    state["hide_tip_shown"] = _bool_or(raw, "hide_tip_shown", False)

    quiet_key = raw.get("quiet_key")
    if isinstance(quiet_key, str) and (quiet_key == "" or quiet_key in QUIET_LOOP_RANGES):
        state["quiet_key"] = quiet_key

    opacity = raw.get("opacity")
    if isinstance(opacity, int) and not isinstance(opacity, bool) and opacity in VALID_OPACITIES:
        state["opacity"] = opacity

    scale = raw.get("scale")
    if isinstance(scale, int) and not isinstance(scale, bool) and scale in VALID_SCALES:
        state["scale"] = scale

    freq = raw.get("frequency")
    if isinstance(freq, str) and freq in VALID_FREQUENCIES:
        state["frequency"] = freq

    rem = raw.get("reminder_minutes")
    if isinstance(rem, int) and not isinstance(rem, bool) and rem in VALID_REMINDERS:
        state["reminder_minutes"] = rem

    w, h = scaled_size(state["scale"])
    x = raw.get("x")
    y = raw.get("y")
    if (
        isinstance(x, (int, float))
        and not isinstance(x, bool)
        and math.isfinite(x)
        and isinstance(y, (int, float))
        and not isinstance(y, bool)
        and math.isfinite(y)
        and position_visible(int(x), int(y), virtual, width=w, height=h)
    ):
        cx, cy = clamp_position(x, y, virtual, width=w, height=h)
        state["x"] = cx
        state["y"] = cy
    else:
        dx, dy = default_position(work_area, width=w, height=h)
        state["x"] = dx
        state["y"] = dy
    return state


def save_state(
    path: Path,
    x: int,
    y: int,
    always_on_top: bool,
    extra: Dict[str, Any] | None = None,
) -> bool:
    """原子写入配置；失败返回 False（不影响桌宠继续运行）。"""
    path = Path(path)
    data: Dict[str, Any] = {
        "version": CONFIG_VERSION,
        "x": int(x),
        "y": int(y),
        "always_on_top": bool(always_on_top),
    }
    if extra:
        data.update(extra)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, path)
        return True
    except OSError:
        return False
