"""窗口整幅位图拼装（420×344 宽+高透明安全区）。

窗口尺寸 420×344：
- 顶部 420×32 为气泡区（236×32 预渲染气泡条水平居中贴在 x=92..328）；
- 下方 420×312 为猫画面区（多出来的左右和顶部透明区均为 alpha=0 原生点击穿透）：
  * 老的 236×236 / 420×236 帧包自动水平居中 + 底部对齐贴在 y=76..312，猫体视觉大小与脚底基线不变；
  * 新的 420×312 高画幅帧包（如被拎起悬空）按与原版 1:1 相同的猫体比例直拷，既不变小也不切头。
"""

from __future__ import annotations

from typing import Optional, Union

from .bubbles import BUBBLE_BYTES, BUBBLE_HEIGHT, BUBBLE_WIDTH

WIDTH = 420
PET_SIZE = 236
PET_HEIGHT = 312
BUBBLE_H = BUBBLE_HEIGHT
HEIGHT = BUBBLE_H + PET_HEIGHT  # 344
PET_BYTES = WIDTH * PET_HEIGHT * 4
LEGACY_PET_WIDTH = 236
LEGACY_PET_HEIGHT = 236
LEGACY_PET_BYTES = LEGACY_PET_WIDTH * LEGACY_PET_HEIGHT * 4
WINDOW_BYTES = WIDTH * HEIGHT * 4
TOP_BYTES = WIDTH * BUBBLE_H * 4

if BUBBLE_WIDTH > WIDTH or BUBBLE_H + PET_HEIGHT != HEIGHT:
    raise RuntimeError("窗口与气泡/猫画面尺寸定义不一致")

_ZERO_TOP = bytes(TOP_BYTES)
_ZERO_PET = bytes(PET_BYTES)


class Composer:
    """复用一块 420×344 整窗缓冲区，兼容 236×236、420×236 与 420×312 预乘 BGRA 帧包。"""

    def __init__(self) -> None:
        self._buffer = bytearray(WINDOW_BYTES)

    def _blit_aligned(
        self,
        dst: bytearray,
        dst_offset: int,
        src: Union[bytes, memoryview, bytearray],
        src_w: int,
        src_h: int,
        pad_y: int = 0,
    ) -> None:
        src_row = src_w * 4
        dst_row = WIDTH * 4
        pad_bytes = ((WIDTH - src_w) // 2) * 4
        mv_src = memoryview(src)
        for y in range(src_h):
            s0 = y * src_row
            d0 = dst_offset + (y + pad_y) * dst_row + pad_bytes
            dst[d0 : d0 + src_row] = mv_src[s0 : s0 + src_row]

    def compose(
        self,
        pet_frame: Union[bytes, memoryview, bytearray],
        bubble_strip: Optional[bytes] = None,
        frame_width: Optional[int] = None,
        frame_height: Optional[int] = None,
    ) -> bytearray:
        buf = self._buffer
        # 1) 顶部气泡区（420×32）
        buf[:TOP_BYTES] = _ZERO_TOP
        if bubble_strip is not None:
            if len(bubble_strip) != BUBBLE_BYTES:
                raise ValueError("气泡条像素长度应为 %d，实际 %d" % (BUBBLE_BYTES, len(bubble_strip)))
            self._blit_aligned(buf, 0, bubble_strip, BUBBLE_WIDTH, BUBBLE_H, pad_y=0)

        # 2) 下方猫画面区（水平居中 + 底部对齐，保证所有动作脚底基线一致）
        if frame_width is None or frame_height is None:
            n = len(pet_frame)
            if n == PET_BYTES:
                frame_width, frame_height = WIDTH, PET_HEIGHT
            elif n == WIDTH * LEGACY_PET_HEIGHT * 4:
                frame_width, frame_height = WIDTH, LEGACY_PET_HEIGHT
            elif n == LEGACY_PET_BYTES:
                frame_width, frame_height = LEGACY_PET_WIDTH, LEGACY_PET_HEIGHT
            else:
                raise ValueError("猫帧像素长度异常：%d" % n)

        expected = frame_width * frame_height * 4
        if (
            len(pet_frame) != expected
            or frame_width <= 0
            or frame_height <= 0
            or frame_width > WIDTH
            or frame_height > PET_HEIGHT
        ):
            raise ValueError("猫帧尺寸或长度无效：%dx%d (%d)" % (frame_width, frame_height, len(pet_frame)))

        if frame_width == WIDTH and frame_height == PET_HEIGHT:
            buf[TOP_BYTES:] = pet_frame
        else:
            buf[TOP_BYTES:] = _ZERO_PET
            pad_y = PET_HEIGHT - frame_height
            self._blit_aligned(buf, TOP_BYTES, pet_frame, frame_width, frame_height, pad_y=pad_y)
        return buf
