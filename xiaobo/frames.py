"""预烘焙动作帧包（.xbf）的加载、按内存预算 LRU 缓存、损坏隔离与后台异步预加载。

支持两种向后兼容格式：
- XBF1：zlib(原始预乘 BGRA 帧序列)
- XBF2：zlib(第 0 帧原始 + 后续帧逐字节 XOR 帧差)，无损还原且体积大幅减小。
"""

from __future__ import annotations

import bisect
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
import struct
import threading
import zlib
from pathlib import Path
from typing import Callable, List, Optional

from .actions import ActionCatalog, IDLE_KEY

MAGIC_V1 = b"XBF1"
MAGIC_V2 = b"XBF2"
MAGIC = MAGIC_V1
_HEADER = struct.Struct("<4sHHHH")
_LENGTH = struct.Struct("<I")


class FramePackError(Exception):
    """帧包损坏或版本不匹配。"""


class FramePack:
    """一个动作的全部帧与每帧时长。"""

    __slots__ = (
        "key",
        "count",
        "width",
        "height",
        "durations",
        "total_ms",
        "_ends",
        "_data",
        "_frame_bytes",
    )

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

    @property
    def memory_bytes(self) -> int:
        return len(self._data)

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
        """按已播放毫秒数返回帧序号；loop=False 且播放完时返回 count。"""
        if elapsed_ms < 0:
            elapsed_ms = 0
        if end is None:
            end = self.count - 1
        if start < 0 or end < start or end >= self.count:
            raise ValueError("循环帧范围无效：%s..%s（共 %d 帧）" % (start, end, self.count))
        if loop:
            if start == end:
                return start
            first_ms = self._ends[start - 1] if start > 0 else 0
            last_ms = self._ends[end]
            span_ms = last_ms - first_ms
            t = first_ms + (elapsed_ms % span_ms)
            idx = bisect.bisect_right(self._ends, t)
            if idx < start:
                return start
            return idx if idx <= end else end
        return bisect.bisect_right(self._ends, elapsed_ms)

    def next_frame_delay_ms(
        self,
        elapsed_ms: int,
        loop: bool,
        start: int = 0,
        end: Optional[int] = None,
    ) -> Optional[int]:
        """距离下一帧切换还剩多少毫秒；单帧静止循环返回 None（无需定时唤醒）。"""
        if elapsed_ms < 0:
            elapsed_ms = 0
        if end is None:
            end = self.count - 1
        if loop:
            if start == end:
                return None
            first_ms = self._ends[start - 1] if start > 0 else 0
            last_ms = self._ends[end]
            span_ms = last_ms - first_ms
            t = first_ms + (elapsed_ms % span_ms)
            idx = bisect.bisect_right(self._ends, t)
            if idx < start:
                idx = start
            elif idx > end:
                idx = end
            return max(10, self._ends[idx] - t)
        idx = bisect.bisect_right(self._ends, elapsed_ms)
        if idx >= self.count:
            return 10
        return max(10, self._ends[idx] - elapsed_ms)


def _decode_xor_frames(raw: bytes, count: int, frame_bytes: int) -> bytes:
    """将 XBF2 逐帧 XOR 差分流无损还原为连续预乘 BGRA 字节（纯标准库大整数加速）。"""
    if len(raw) != count * frame_bytes:
        return raw
    if count <= 1:
        return raw
    out = bytearray(len(raw))
    prev_bytes = raw[:frame_bytes]
    out[:frame_bytes] = prev_bytes
    prev_int = int.from_bytes(prev_bytes, "little")
    for i in range(1, count):
        off = i * frame_bytes
        diff_int = int.from_bytes(raw[off : off + frame_bytes], "little")
        prev_int ^= diff_int
        out[off : off + frame_bytes] = prev_int.to_bytes(frame_bytes, "little")
    return bytes(out)


def encode_xor_frames(raw: bytes, count: int, frame_bytes: int) -> bytes:
    """将连续预乘 BGRA 帧序列编码为 XBF2 逐帧 XOR 差分流。"""
    if count <= 1:
        return raw
    out = bytearray(len(raw))
    prev_bytes = raw[:frame_bytes]
    out[:frame_bytes] = prev_bytes
    prev_int = int.from_bytes(prev_bytes, "little")
    for i in range(1, count):
        off = i * frame_bytes
        cur_int = int.from_bytes(raw[off : off + frame_bytes], "little")
        out[off : off + frame_bytes] = (cur_int ^ prev_int).to_bytes(frame_bytes, "little")
        prev_int = cur_int
    return bytes(out)


def load_pack(path: Path, key: Optional[str] = None) -> FramePack:
    """读取并解压一个 .xbf 帧包（同时兼容 XBF1 与 XBF2）。"""
    path = Path(path)
    raw = path.read_bytes()
    name = key or path.stem
    if len(raw) < _HEADER.size + _LENGTH.size:
        raise FramePackError("帧包过短：%s" % path)
    magic, count, width, height, reserved = _HEADER.unpack_from(raw, 0)
    if magic not in (MAGIC_V1, MAGIC_V2):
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
    if magic == MAGIC_V2:
        data = _decode_xor_frames(data, count, width * height * 4)
    return FramePack(name, width, height, durations, data)


class FrameCache:
    """按 key 懒加载帧包，线程安全 LRU 缓存（同时按条数与内存字节上限控制）；idle 常驻。"""

    def __init__(
        self,
        catalog: ActionCatalog,
        assets_dir: Path,
        max_items: int = 4,
        max_bytes: int = 96 * 1024 * 1024,
    ) -> None:
        self._catalog = catalog
        self._assets_dir = Path(assets_dir)
        self._max_items = max(2, int(max_items))
        self._max_bytes = max(32 * 1024 * 1024, int(max_bytes))
        self._packs: "OrderedDict[str, FramePack]" = OrderedDict()
        self._broken: set[str] = set()
        self._inflight: set[str] = set()
        self._lock = threading.Lock()
        self._executor: Optional[ThreadPoolExecutor] = None

    def has(self, key: str) -> bool:
        with self._lock:
            return key in self._packs

    @property
    def total_bytes(self) -> int:
        with self._lock:
            return sum(p.memory_bytes for p in self._packs.values())

    @property
    def broken_keys(self) -> frozenset[str]:
        with self._lock:
            return frozenset(self._broken)

    def mark_broken(self, key: str) -> None:
        with self._lock:
            self._broken.add(key)

    def is_broken(self, key: str) -> bool:
        with self._lock:
            return key in self._broken

    def get(self, key: str) -> FramePack:
        with self._lock:
            pack = self._packs.get(key)
            if pack is not None:
                self._packs.move_to_end(key)
                return pack
        action = self._catalog.get(key)
        if action is None:
            raise KeyError("未知动作：%s" % key)
        try:
            pack = load_pack(self._assets_dir / action.file, key)
        except Exception:
            self.mark_broken(key)
            raise
        with self._lock:
            self._packs[key] = pack
            self._packs.move_to_end(key)
            self._evict_locked()
            return pack

    def preload_async(
        self,
        key: str,
        on_done: Optional[Callable[[str, bool], None]] = None,
    ) -> bool:
        """在后台单线程预加载指定动作；已在缓存、已损坏或正在加载时直接返回 False。"""
        with self._lock:
            if key in self._packs or key in self._broken or key in self._inflight:
                return False
            if self._catalog.get(key) is None:
                return False
            self._inflight.add(key)
            if self._executor is None:
                self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="xiaobo-loader")
            executor = self._executor

        def _worker() -> None:
            ok = False
            try:
                self.get(key)
                ok = True
            except Exception:  # noqa: BLE001
                ok = False
            finally:
                with self._lock:
                    self._inflight.discard(key)
                if on_done is not None:
                    try:
                        on_done(key, ok)
                    except Exception:  # noqa: BLE001
                        pass

        executor.submit(_worker)
        return True

    def evict_non_idle(self) -> None:
        """隐藏到托盘时释放非 idle 帧包，回收后台内存。"""
        with self._lock:
            for k in [k for k in self._packs if k != IDLE_KEY]:
                del self._packs[k]

    def _evict_locked(self) -> None:
        while len(self._packs) > self._max_items or (
            len(self._packs) > 2 and sum(p.memory_bytes for p in self._packs.values()) > self._max_bytes
        ):
            victim = None
            for k in self._packs:
                if k != IDLE_KEY:
                    victim = k
                    break
            if victim is None:
                return
            del self._packs[victim]

    def loaded_keys(self) -> tuple[str, ...]:
        with self._lock:
            return tuple(self._packs.keys())

    def clear(self) -> None:
        with self._lock:
            self._packs.clear()

    def shutdown(self) -> None:
        with self._lock:
            ex = self._executor
            self._executor = None
        if ex is not None:
            ex.shutdown(wait=False, cancel_futures=True)
