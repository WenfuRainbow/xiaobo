"""窗口整幅位图拼装。

窗口尺寸 236×268：顶部 32 点是气泡区，下面 236×236 是猫画面。两块预乘 BGRA 像素
首尾相接正好是整窗位图，因此合成只是两段内存拷贝。
"""

from __future__ import annotations

from typing import Optional, Union

from .bubbles import BUBBLE_BYTES, BUBBLE_HEIGHT, BUBBLE_WIDTH

WIDTH = 236
HEIGHT = 268
PET_SIZE = 236
BUBBLE_H = BUBBLE_HEIGHT
PET_BYTES = PET_SIZE * PET_SIZE * 4
WINDOW_BYTES = WIDTH * HEIGHT * 4

if BUBBLE_WIDTH != WIDTH or BUBBLE_H + PET_SIZE != HEIGHT:
    raise RuntimeError("窗口与气泡/猫画面尺寸定义不一致")

_ZERO_BUBBLE = bytes(BUBBLE_BYTES)


class Composer:
    """复用一块整窗缓冲区，把气泡条和猫帧拼成预乘 BGRA 整窗位图。"""

    def __init__(self) -> None:
        self._buffer = bytearray(WINDOW_BYTES)

    def compose(
        self,
        pet_frame: Union[bytes, memoryview, bytearray],
        bubble_strip: Optional[bytes] = None,
    ) -> bytearray:
        if len(pet_frame) != PET_BYTES:
            raise ValueError("猫帧像素长度应为 %d，实际 %d" % (PET_BYTES, len(pet_frame)))
        if bubble_strip is None:
            bubble: Union[bytes, bytearray] = _ZERO_BUBBLE
        else:
            if len(bubble_strip) != BUBBLE_BYTES:
                raise ValueError("气泡条像素长度应为 %d，实际 %d" % (BUBBLE_BYTES, len(bubble_strip)))
            bubble = bubble_strip
        buf = self._buffer
        buf[:BUBBLE_BYTES] = bubble
        buf[BUBBLE_BYTES:] = pet_frame
        return buf
