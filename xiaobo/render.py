"""窗口整幅位图拼装（420×344 宽+高透明安全区）。

窗口尺寸 420×344：
- 顶部 420×32 为气泡区（236×32 预渲染气泡条水平居中贴在 x=92..328）；
- 下方 420×312 为猫画面区（多出来的左右和顶部透明区均为 alpha=0 原生点击穿透）：
  * 老的 236×236 / 420×236 帧包自动水平居中 + 底部对齐贴在 y=76..312，猫体视觉大小与脚底基线不变；
  * 新的 420×312 高画幅帧包（如被拎起悬空）按与原版 1:1 相同的猫体比例直拷，既不变小也不切头。
"""

from __future__ import annotations

from array import array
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
_BLEND_TABLES: dict[int, tuple[bytes, bytes]] = {}


def _blend_tables(weight_b_256: int) -> tuple[bytes, bytes]:
    wb = max(0, min(256, int(weight_b_256)))
    hit = _BLEND_TABLES.get(wb)
    if hit is not None:
        return hit
    wa = 256 - wb
    ta = bytes((v * wa) >> 8 for v in range(256))
    tb = bytes((v * wb) >> 8 for v in range(256))
    _BLEND_TABLES[wb] = (ta, tb)
    return (ta, tb)


def blend_premul_buffers(buf_a: bytes, buf_b: bytes, t: float) -> bytes:
    """纯标准库零依赖极速预乘 BGRA 线性交叉融合（SWAR 无进位并行字节加法，~1.5ms/帧）。"""
    if t <= 0.0:
        return buf_a
    if t >= 1.0:
        return buf_b
    wb = max(1, min(255, int(round(t * 256))))
    ta, tb = _blend_tables(wb)
    sa = buf_a.translate(ta)
    sb = buf_b.translate(tb)
    n = len(buf_a)
    return (int.from_bytes(sa, "little") + int.from_bytes(sb, "little")).to_bytes(n, "little")


def flip_bgra_horizontal(frame: Union[bytes, memoryview, bytearray], width: int, height: int) -> bytes:
    """纯标准库零依赖极速水平镜像（按 32 位 BGRA 像素逐行反转，~0.4ms/帧）。"""
    pixels = array("I")
    pixels.frombytes(frame)
    out = array("I", [0]) * len(pixels)
    for y in range(height):
        row_start = y * width
        row_end = row_start + width
        out[row_start:row_end] = pixels[row_start:row_end][::-1]
    return out.tobytes()


class Composer:
    """复用一块 420×344 整窗缓冲区，兼容 236×236、420×236 与 420×312 预乘 BGRA 帧包。"""

    def __init__(self) -> None:
        self._buffer = bytearray(WINDOW_BYTES)
        self._target_pet = bytearray(PET_BYTES)
        self._top = None
        self._snapshot = None
        self._transition_start = 0

    def bind(self, surface):
        if len(surface) != WINDOW_BYTES:
            raise ValueError("DIB 尺寸错误")
        self._buffer = surface
        self._buffer[:TOP_BYTES] = _ZERO_TOP

    @property
    def transitioning(self):
        return self._snapshot is not None

    def begin_transition(self, now: int):
        self._snapshot = bytes(memoryview(self._buffer)[TOP_BYTES:])
        self._transition_start = now

    def cancel_transition(self):
        self._snapshot = None

    def transition_left(self, now):
        if self._snapshot is None:
            return 0
        return max(0, 126 - (now - self._transition_start))

    def _tile(self, dst, pack, index, flip):
        tile = pack.tile(index)
        x = (WIDTH-pack.width)//2 + tile.x
        y = PET_HEIGHT-pack.height + tile.y
        pixels = tile.pixels
        if flip:
            pixels = flip_bgra_horizontal(pixels, tile.width, tile.height)
            x = WIDTH-x-tile.width
        row = tile.width*4
        dst[:] = _ZERO_PET
        src = memoryview(pixels)
        for i in range(tile.height):
            offset = ((i+y)*WIDTH+x)*4
            dst[offset:offset+row] = src[i*row:(i+1)*row]

    def present(self, pack, index, strip, now, flip=False, target=None):
        """直接合成裁剪帧。气泡和猫体分别处理，只有转场时才申请混合缓冲。"""
        if strip is not self._top:
            self._buffer[:TOP_BYTES] = _ZERO_TOP
            if strip:
                self._blit_aligned(self._buffer, 0, strip, BUBBLE_WIDTH, BUBBLE_H)
            self._top = strip
        pet = memoryview(self._buffer)[TOP_BYTES:]
        self._tile(pet, pack, index, flip)
        left = self.transition_left(now)
        if left:
            pet[:] = blend_premul_buffers(self._snapshot, pet.tobytes(), 1 - left / 168)
        else:
            self.cancel_transition()
            if target:
                other, idx, weight, mirror = target
                self._tile(memoryview(self._target_pet), other, idx, mirror)
                pet[:] = blend_premul_buffers(pet.tobytes(), bytes(self._target_pet), weight)
        return self._buffer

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

    def _fill_pet(
        self,
        dst: bytearray,
        dst_offset: int,
        pet_frame: Union[bytes, memoryview, bytearray],
        frame_width: Optional[int],
        frame_height: Optional[int],
    ) -> None:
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
            dst[dst_offset : dst_offset + PET_BYTES] = pet_frame
        else:
            dst[dst_offset : dst_offset + PET_BYTES] = _ZERO_PET
            pad_y = PET_HEIGHT - frame_height
            self._blit_aligned(dst, dst_offset, pet_frame, frame_width, frame_height, pad_y=pad_y)

    def compose(
        self,
        pet_frame: Union[bytes, memoryview, bytearray],
        bubble_strip: Optional[bytes] = None,
        frame_width: Optional[int] = None,
        frame_height: Optional[int] = None,
        blend_target: Optional[tuple[Union[bytes, memoryview, bytearray], int, int, float]] = None,
        flip_horizontal: bool = False,
    ) -> bytearray:
        self._top = bubble_strip
        buf = self._buffer
        # 1) 顶部气泡区（420×32）
        buf[:TOP_BYTES] = _ZERO_TOP
        if bubble_strip is not None:
            if len(bubble_strip) != BUBBLE_BYTES:
                raise ValueError("气泡条像素长度应为 %d，实际 %d" % (BUBBLE_BYTES, len(bubble_strip)))
            self._blit_aligned(buf, 0, bubble_strip, BUBBLE_WIDTH, BUBBLE_H, pad_y=0)

        # 2) 下方猫画面区（水平居中 + 底部对齐，可选水平镜像）
        if flip_horizontal:
            fw = frame_width
            fh = frame_height
            if fw is None or fh is None:
                n = len(pet_frame)
                if n == PET_BYTES:
                    fw, fh = WIDTH, PET_HEIGHT
                elif n == WIDTH * LEGACY_PET_HEIGHT * 4:
                    fw, fh = WIDTH, LEGACY_PET_HEIGHT
                elif n == LEGACY_PET_BYTES:
                    fw, fh = LEGACY_PET_WIDTH, LEGACY_PET_HEIGHT
            if fw and fh:
                pet_frame = flip_bgra_horizontal(pet_frame, fw, fh)
        self._fill_pet(buf, TOP_BYTES, pet_frame, frame_width, frame_height)

        # 3) 可选收尾交叉淡化融合（消除动作末帧切回端坐的瞬移割裂感）
        if blend_target is not None:
            tgt_frame, tgt_w, tgt_h, weight = blend_target
            if weight > 0.0:
                self._fill_pet(self._target_pet, 0, tgt_frame, tgt_w, tgt_h)
                mixed = blend_premul_buffers(bytes(buf[TOP_BYTES:]), bytes(self._target_pet), weight)
                buf[TOP_BYTES:] = mixed
        return buf
