"""预渲染气泡条加载 + 动态文案 GDI 气泡按需缓存。"""

from __future__ import annotations

import base64
import json
import zlib
from pathlib import Path
from typing import Callable, Dict, Optional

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


def get_strip(
    bubbles: Dict[str, bytes],
    text: Optional[str],
    dynamic_renderer: Optional[Callable[[str], bytes]] = None,
) -> Optional[bytes]:
    """按文字取气泡条；未收录在 bubbles.bin 时可按需用 GDI 动态渲染并缓存。"""
    if not text:
        return None
    hit = bubbles.get(text)
    if hit is not None:
        return hit
    if dynamic_renderer is not None:
        rendered = dynamic_renderer(text)
        if len(rendered) == BUBBLE_BYTES:
            bubbles[text] = rendered
            return rendered
    return None
