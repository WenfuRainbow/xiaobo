"""预烘焙动作帧包（.xbf）的加载、按内存预算 LRU 缓存、损坏隔离与后台异步预加载。

支持三种格式：
- XBF3：按帧独立压缩的裁剪块，保留偏移量。
- XBF1：zlib(原始预乘 BGRA 帧序列)
- XBF2：zlib(第 0 帧原始 + 后续帧逐字节 XOR 帧差)，无损还原且体积大幅减小。
"""

from __future__ import annotations

import bisect
from collections import OrderedDict
from concurrent.futures import CancelledError, ThreadPoolExecutor
import hashlib
import json
import struct
import threading
import zlib
from pathlib import Path
from typing import List, Optional, NamedTuple

from .actions import IDLE_KEY

MAGIC_V1 = b"XBF1"
MAGIC_V2 = b"XBF2"
MAGIC_V3 = b"XBF3"
_TILE = struct.Struct("<HHHHI")
MAGIC = MAGIC_V1
_HEADER = struct.Struct("<4sHHHH")
_LENGTH = struct.Struct("<I")


class FramePackError(Exception):
    """帧包损坏或版本不匹配。"""


class Tile(NamedTuple):
    x: int
    y: int
    width: int
    height: int
    pixels: bytes

    def expand(self, w, h):
        if (self.width, self.height) == (w, h):
            return self.pixels
        buf = bytearray(w*h*4)
        stride = self.width*4
        for y in range(self.height):
            off = ((self.y+y)*w + self.x)*4
            buf[off:off+stride] = self.pixels[y*stride:(y+1)*stride]
        return buf


def crop_frame(bits: int, w: int, h: int) -> Tile:
    """逐行折叠所有非零通道，精确裁掉透明边距。保留所有像素及原始偏移。"""
    if not bits:
        return Tile(0, 0, 1, 1, bytes(4))
    row = 32*w
    bottom = (bits.bit_length()+row-1)//row
    top = ((bits & -bits).bit_length()-1)//row
    height = bottom-top
    bits >>= top*row
    mask = bits
    rows = height
    while rows > 1:
        rows = (rows+1)//2
        n = rows*row
        mask = (mask & ((1 << n)-1)) | (mask >> n)
    left = ((mask & -mask).bit_length()-1)//32
    right = (mask.bit_length()+31)//32
    raw = bits.to_bytes(height*w*4, "little")
    if right-left != w:
        raw = b"".join(raw[i+4*left:i+4*right] for i in range(0, len(raw), w*4))
    return Tile(left, top, right-left, height, raw)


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
        "_data", "_tiles", "_memory",
        "_frame_bytes",
    )

    def __init__(
        self,
        key: str,
        width: int,
        height: int,
        durations: List[int],
        data: Optional[bytes],
        tiles=None,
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
        self._tiles = tiles
        if tiles is not None and len(tiles) != self.count:
            raise FramePackError("帧块数量错误")
        if tiles is None and len(data) != self.count * self._frame_bytes:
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
        self._memory = sum({id(t): len(t.pixels) for t in tiles}.values()) if tiles else len(data)

    @property
    def memory_bytes(self) -> int:
        return self._memory

    def tile(self, index: int) -> Tile:
        if self._tiles:
            return self._tiles[index]
        return Tile(0, 0, self.width, self.height, self.frame(index))

    def start_ms(self, index: int) -> int:
        return self._ends[index-1] if index else 0

    def frame(self, index: int) -> memoryview:
        """工具兼容接口，渲染器直接使用 tile，避免还原空白区。"""
        if self._tiles:
            return memoryview(self.tile(index).expand(self.width, self.height))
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


def _read(stream, n):
    data = stream.read(n)
    if len(data) != n:
        raise FramePackError("帧包截断")
    return data


def _inflate(stream, length, frame_bytes, count):
    """限制输入块和单次输出大小，拒绝尾随数据及过量解压。"""
    d = zlib.decompressobj()
    block = b""
    frame = bytearray()
    remaining = count
    while length or block:
        if not block:
            block = _read(stream, min(length, 65536))
            length -= len(block)
        frame.extend(d.decompress(block, frame_bytes-len(frame)))
        if d.unused_data or (d.eof and length):
            raise FramePackError("压缩流尾随数据")
        block = d.unconsumed_tail
        if len(frame) == frame_bytes:
            if not remaining:
                raise FramePackError("解压数据过长")
            remaining -= 1
            yield frame
            frame = bytearray()
    if not d.eof or remaining or frame:
        raise FramePackError("解压帧数或长度不符")


def _tiles(stream, magic, length, w, h, count):
    if magic == MAGIC_V3:
        for _ in range(count):
            x, y, tw, th, size = _TILE.unpack(_read(stream, _TILE.size))
            if not tw or not th or x+tw > w or y+th > h:
                raise FramePackError("裁剪区域越界")
            pixels, = _inflate(stream, size, tw*th*4, 1)
            yield Tile(x, y, tw, th, bytes(pixels))
        if stream.read(1):
            raise FramePackError("多余帧块")
        return
    prev = 0
    for raw in _inflate(stream, length, w*h*4, count):
        bits = int.from_bytes(raw, "little")
        if magic == MAGIC_V2:
            bits ^= prev
            prev = bits
        yield crop_frame(bits, w, h)


def load_pack(path: Path, key: Optional[str] = None, *, compact=False, reserve=None, sample_idle=False) -> FramePack:
    """兼容 XBF1/2 和逐帧独立压缩的 XBF3。运行时只保留裁剪后的帧块。"""
    path = Path(path)
    name = key or path.stem
    try:
        with path.open("rb") as stream:
            magic, count, w, h, reserved = _HEADER.unpack(_read(stream, _HEADER.size))
            if magic not in (MAGIC_V1, MAGIC_V2, MAGIC_V3) or reserved:
                raise FramePackError("未知帧包格式")
            if not (0 < w <= 420 and 0 < h <= 312 and 0 < count <= 4096
                    and w*h*4*count <= 128*1024*1024):
                raise FramePackError("帧包尺寸或总大小超限")
            durations = list(struct.unpack("<%dH" % count, _read(stream, count*2)))
            length, = _LENGTH.unpack(_read(stream, 4))
            if (not min(durations) or length != path.stat().st_size-stream.tell()
                    or length > 160*1024*1024):
                raise FramePackError("时长或载荷长度错误")
            tiles = []
            used = 0
            for tile in _tiles(stream, magic, length, w, h, count):
                # 低功耗待机保留时间轴，短帧共用上一帧图块。工具读取始终全保真。
                if sample_idle and len(tiles)%2 and durations[len(tiles)] <= 50:
                    tiles.append(tiles[-1])
                    continue
                used += len(tile.pixels)
                if reserve:
                    reserve(used)
                tiles.append(tile)
    except zlib.error as exc:
        raise FramePackError(f"{name} 解压失败") from exc
    if compact:
        return FramePack(name, w, h, durations, None, tuple(tiles))
    data = b"".join(t.expand(w, h) for t in tiles)
    return FramePack(name, w, h, durations, data)


def validate_action(action, pack):
    spec = action.spec
    for field in ("quiet", "loop"):
        if field in spec:
            a, b = spec[field]
            if not (type(a) is type(b) is int and 0 <= a <= b < pack.count):
                raise FramePackError(f"{action.key} {field} 循环区间越界")
    if type(spec.get("entry", 0)) is not int or not 0 <= spec.get("entry", 0) < pack.count:
        raise FramePackError(f"{action.key} 起始姿态越界")


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(131072), b""):
            h.update(block)
    return h.hexdigest()


class FrameCache:
    """串行解码、同键合并、播放帧固定。只在工作线程或首次启动调用 get。"""

    def __init__(self, catalog, assets_dir, max_items=4, max_bytes=96*1024*1024):
        self._catalog = catalog
        self._assets_dir = Path(assets_dir)
        self._max_items = max(2, int(max_items))
        self._max_bytes = max(32*1024*1024, int(max_bytes))
        self._packs = OrderedDict()
        self._broken = set()
        self._lock = threading.RLock()
        self._decode = threading.Lock()
        self._inflight = {}
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="xiaobo-loader")
        self._generation = 0
        self._active = IDLE_KEY
        self._closed = False
        self._reserved = 0
        self._still = None
        self._wanted = None
        self._optimized = self._assets_dir.parent/"build"/"optimized"/"assets"
        try:
            manifest = json.loads((self._optimized/"sources.json").read_text(encoding="utf-8"))
            self._hashes = manifest if isinstance(manifest, dict) else {}
        except (OSError, ValueError):
            self._hashes = {}

    def prefer(self, key):
        with self._lock:
            self._wanted = key

    def hold_still(self, pack, index):
        """静止姿态无需保留另外 95 帧。保留原始索引，全动作请求仍从完整资源读取。"""
        if pack.key == IDLE_KEY:
            return pack
        with self._lock:
            tile = pack.tile(index)
            self._still = FramePack(pack.key, pack.width, pack.height, pack.durations,
                                    None, (tile,)*pack.count)
            self._packs.pop(pack.key, None)
            self._active = IDLE_KEY
            return self._still

    def peek(self, key, *, activate=False):
        with self._lock:
            pack = self._packs.get(key)
            if pack:
                self._packs.move_to_end(key)
                if activate:
                    self._active = key
                    self._still = None
            return pack

    def has(self, key):
        with self._lock:
            return key in self._packs

    @property
    def total_bytes(self):
        with self._lock:
            still = self._still.memory_bytes if self._still else 0
            return self._reserved + still + sum(p.memory_bytes for p in self._packs.values())

    @property
    def broken_keys(self):
        with self._lock:
            return frozenset(self._broken)

    def mark_broken(self, key):
        with self._lock:
            self._broken.add(key)

    def is_broken(self, key):
        return key in self.broken_keys

    def _reserve(self, used, generation):
        with self._lock:
            if generation != self._generation or self._closed:
                raise CancelledError()
            # zlib、XOR 大整数、单帧裁剪和输入缓冲的额外余量。
            self._reserved = used + 6*1024*1024
            while self.total_bytes > self._max_bytes or len(self._packs) >= self._max_items:
                victim = next((k for k in self._packs if k not in (IDLE_KEY, self._active)), None)
                if victim is None:
                    raise MemoryError("播放中资源与新帧包超过预算")
                del self._packs[victim]

    def _load(self, action, generation):
        path = self._assets_dir / action.file
        opts = dict(compact=True, reserve=lambda n: self._reserve(n, generation),
                    sample_idle=action.is_idle)
        expected = self._hashes.get(action.key)
        if expected:
            try:
                fast = self._optimized / action.file
                if [digest(path), digest(fast)] == expected:
                    return load_pack(fast, action.key, **opts)
            except (OSError, FramePackError):
                pass
        return load_pack(path, action.key, **opts)

    def get(self, key, *, generation=None):
        with self._decode:
            with self._lock:
                if generation is None:
                    generation = self._generation
                if self._closed or generation != self._generation:
                    raise CancelledError()
                hit = self.peek(key)
                if hit:
                    return hit
                if key in self._broken:
                    raise FramePackError("已隔离损坏动作 " + key)
            action = self._catalog.get(key)
            if action is None:
                raise KeyError(key)
            try:
                self._reserve(0, generation)
                pack = self._load(action, generation)
                validate_action(action, pack)
                with self._lock:
                    self._reserve(pack.memory_bytes, generation)
                    self._reserved = 0
                    self._packs[key] = pack
                    return pack
            except (CancelledError, MemoryError):
                raise
            except Exception:
                self.mark_broken(key)
                raise
            finally:
                with self._lock:
                    self._reserved = 0

    def preload_async(self, key, on_done=None):
        with self._lock:
            if self._closed or key in self._broken or not self._catalog.has(key):
                return False
            if key in self._packs:
                return False
            generation = self._generation
            token = (generation, key)
            if token in self._inflight:
                if on_done:
                    self._inflight[token].append(on_done)
                return False
            self._inflight[token] = [on_done] if on_done else []
            self._executor.submit(self._worker, token)
            return True

    def _worker(self, token):
        generation, key = token
        ok = False
        try:
            with self._lock:
                if self._wanted and self._wanted != key and self._inflight.get(token):
                    raise CancelledError()
            self.get(key, generation=generation)
            ok = True
        except CancelledError:
            pass
        except Exception:
            import logging
            logging.getLogger("xiaobo").exception("加载 %s 失败", key)
        finally:
            with self._lock:
                callbacks = self._inflight.pop(token, [])
                if self._closed or self._generation != generation:
                    callbacks = []
            for callback in callbacks:
                callback(key, ok)

    def evict_non_idle(self):
        with self._lock:
            self._generation += 1
            self._still = self._wanted = None
            self._active = IDLE_KEY
            for k in tuple(self._packs):
                if k != IDLE_KEY:
                    del self._packs[k]

    def loaded_keys(self):
        with self._lock:
            return tuple(self._packs)

    def clear(self):
        with self._lock:
            self.evict_non_idle()
            self._packs.clear()

    def shutdown(self):
        with self._lock:
            self._closed = True
            self._inflight.clear()
            self.clear()
        self._executor.shutdown(wait=False, cancel_futures=True)
