"""预烘焙动作帧包（.xbf）的加载与缓存。

帧包是构建时把 24 条白底视频抠像、缩到 236×236、预乘 alpha 后压缩成的二进制文件，
运行时不需要解码视频，切换动作只做一次解压和内存拷贝，不会出现黑帧。

文件格式（小端）::

    magic      4s       b"XBF1"
    count      uint16   帧数
    width      uint16   236
    height     uint16   236
    reserved   uint16   0
    durations  count × uint16   每帧显示时长（毫秒）
    length     uint32   压缩数据长度
    payload             zlib(按帧排列的预乘 BGRA 像素，逐帧从上到下)

每帧像素为 236×236×4 字节，字节顺序 B、G、R、A，颜色已按 alpha 预乘（Windows 分层窗口
UpdateLayeredWindow 要求）。
"""

from __future__ import annotations

import bisect
import struct
import zlib
from collections import OrderedDict
from pathlib import Path
from typing import Dict, List, Optional

from .actions import ActionCatalog, IDLE_KEY

MAGIC = b"XBF1"
_HEADER = struct.Struct("<4sHHHH")
_LENGTH = struct.Struct("<I")


class FramePackError(Exception):
    """帧包损坏或版本不匹配。"""


class FramePack:
    """一个动作的全部帧与每帧时长。"""

    __slots__ = ("key", "count", "width", "height", "durations", "total_ms", "_ends", "_data", "_frame_bytes")

    def __init__(
        self,
        key: str,
        width: int,
        height: int,
        durations: List[int],
        data: bytes,
    ) -> None:
        self.key = key
        self.width = width
        self.height = height
        self.durations = tuple(durations)
        self.count = len(durations)
        self.total_ms = sum(durations)
        self._frame_bytes = width * height * 4
        if self.count <= 0:
            raise FramePackError("帧包没有帧：%s" % key)
        if len(data) != self.count * self._frame_bytes:
            raise FramePackError(
                "帧包数据长度不符：%s 期望 %d 实际 %d"
                % (key, self.count * self._frame_bytes, len(data))
            )
        ends: List[int] = []
        acc = 0
        for d in durations:
            acc += d
            ends.append(acc)
        self._ends = ends
        self._data = data

    def frame(self, index: int) -> memoryview:
        """返回第 index 帧的预乘 BGRA 像素视图（零拷贝）。"""
        start = index * self._frame_bytes
        return memoryview(self._data)[start : start + self._frame_bytes]

    def frame_index(
        self,
        elapsed_ms: int,
        loop: bool,
        start: int = 0,
        end: Optional[int] = None,
    ) -> int:
        """按已播放毫秒数返回帧序号；loop=False 且播放完时返回 count。

        ``loop=True`` 时可传 ``start`` / ``end``（闭区间）只循环其中一段帧，
        用于安静模式下维持动作中段的稳定片段。
        """
        if elapsed_ms < 0:
            elapsed_ms = 0
        if end is None:
            end = self.count - 1
        if start < 0 or end < start or end >= self.count:
            raise ValueError("循环帧范围无效：%s..%s（共 %d 帧）" % (start, end, self.count))
        if loop:
            first_ms = self._ends[start - 1] if start > 0 else 0
            last_ms = self._ends[end]
            span_ms = last_ms - first_ms
            t = first_ms + (elapsed_ms % span_ms)
            idx = bisect.bisect_right(self._ends, t)
            if idx < start:
                return start
            return idx if idx <= end else end
        idx = bisect.bisect_right(self._ends, elapsed_ms)
        return idx


def load_pack(path: Path, key: Optional[str] = None) -> FramePack:
    """读取并解压一个 .xbf 帧包。"""
    path = Path(path)
    raw = path.read_bytes()
    name = key or path.stem
    if len(raw) < _HEADER.size + _LENGTH.size:
        raise FramePackError("帧包过短：%s" % path)
    magic, count, width, height, reserved = _HEADER.unpack_from(raw, 0)
    if magic != MAGIC:
        raise FramePackError("帧包版本不对：%s" % path)
    if reserved != 0:
        raise FramePackError("帧包保留字段非零：%s" % path)
    if count <= 0 or width <= 0 or height <= 0:
        raise FramePackError("帧包头部无效：%s" % path)
    offset = _HEADER.size
    dur_end = offset + count * 2
    if dur_end + _LENGTH.size > len(raw):
        raise FramePackError("帧包时长表被截断：%s" % path)
    durations = list(struct.unpack_from("<%dH" % count, raw, offset))
    if any(d <= 0 for d in durations):
        raise FramePackError("帧包存在非正时长：%s" % path)
    (length,) = _LENGTH.unpack_from(raw, dur_end)
    payload = raw[dur_end + _LENGTH.size :]
    if len(payload) != length:
        raise FramePackError("帧包载荷长度不符：%s" % path)
    try:
        data = zlib.decompress(payload)
    except zlib.error as exc:
        raise FramePackError("帧包解压失败：%s (%s)" % (path, exc)) from exc
    return FramePack(name, width, height, durations, data)


class FrameCache:
    """按 key 懒加载帧包，LRU 缓存；idle 帧包常驻不淘汰。"""

    def __init__(self, catalog: ActionCatalog, assets_dir: Path, max_items: int = 4) -> None:
        self._catalog = catalog
        self._assets_dir = Path(assets_dir)
        self._max_items = max(2, int(max_items))
        self._packs: "OrderedDict[str, FramePack]" = OrderedDict()

    def get(self, key: str) -> FramePack:
        pack = self._packs.get(key)
        if pack is not None:
            self._packs.move_to_end(key)
            return pack
        action = self._catalog.get(key)
        if action is None:
            raise KeyError("未知动作：%s" % key)
        pack = load_pack(self._assets_dir / action.file, key)
        self._packs[key] = pack
        self._evict()
        return pack

    def _evict(self) -> None:
        while len(self._packs) > self._max_items:
            victim = None
            for k in self._packs:
                if k != IDLE_KEY:
                    victim = k
                    break
            if victim is None:
                return
            del self._packs[victim]

    def loaded_keys(self) -> tuple[str, ...]:
        return tuple(self._packs.keys())

    def clear(self) -> None:
        self._packs.clear()
