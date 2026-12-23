"""预渲染气泡条加载。

气泡在构建时就用系统中文字体绘制并转成预乘 BGRA（236×32），运行时按文字直接取
像素，不需要字体渲染，也能保证每帧合成没有抖动。
"""

from __future__ import annotations

import base64
import json
import zlib
from pathlib import Path
from typing import Dict, Optional

BUBBLE_WIDTH = 236
BUBBLE_HEIGHT = 32
BUBBLE_BYTES = BUBBLE_WIDTH * BUBBLE_HEIGHT * 4


class BubblePackError(Exception):
    """气泡资源损坏或格式不对。"""


def load_bubbles(assets_dir: Path) -> Dict[str, bytes]:
    """读取 assets/bubbles.bin，返回 {文字: 预乘 BGRA 像素}。"""
    path = Path(assets_dir) / "bubbles.bin"
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict) or not raw:
        raise BubblePackError("bubbles.bin 格式不正确")
    result: Dict[str, bytes] = {}
    for text, encoded in raw.items():
        try:
            data = zlib.decompress(base64.b64decode(encoded))
        except Exception as exc:  # noqa: BLE001 - 统一转成资源错误
            raise BubblePackError("气泡解压失败：%r (%s)" % (text, exc)) from exc
        if len(data) != BUBBLE_BYTES:
            raise BubblePackError("气泡像素长度不符：%r" % (text,))
        result[str(text)] = data
    return result


def get_strip(bubbles: Dict[str, bytes], text: Optional[str]) -> Optional[bytes]:
    """按文字取气泡条；没有文字或未收录时返回 None（不显示气泡）。"""
    if not text:
        return None
    return bubbles.get(text)
