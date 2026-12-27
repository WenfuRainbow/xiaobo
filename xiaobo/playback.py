"""播放时间轴及动作请求。窗口消息只在 UI 线程提交仍然有效的结果。"""

from dataclasses import dataclass
from queue import SimpleQueue, Empty


@dataclass(frozen=True)
class Request:
    key: str
    kind: str
    text: str = ""


class Requests:
    def __init__(self):
        self.current = None
        self.completed = SimpleQueue()

    def submit(self, request, cache, notify):
        self.current = request
        cache.prefer(request.key)

        def done(key, ok):
            self.completed.put((request, ok))
            notify()

        hit = cache.peek(request.key, activate=True)
        if not hit and not cache.preload_async(request.key, on_done=done):
            # 可能是已有预热任务，也可能在 peek 和提交之间完成。
            hit = cache.peek(request.key, activate=True)
            if not hit and cache.is_broken(request.key):
                done(request.key, False)
        if hit:
            self.current = None
        return hit

    def take(self):
        while True:
            try:
                request, ok = self.completed.get_nowait()
            except Empty:
                return None
            if request is self.current:
                self.current = None
                return request, ok


@dataclass(frozen=True)
class Timeline:
    """起手只播一次。帧定位和定时使用相同的局部时间，兼容可变帧时长。"""
    elapsed: int
    loop: bool
    start: int
    end: int

    @classmethod
    def for_action(cls, pack, elapsed, *, segment=None, intro=False):
        if segment is None:
            return cls(elapsed, False, 0, pack.count-1)
        start, end = segment
        if intro:
            elapsed -= pack.start_ms(start)
            if elapsed < 0:
                return cls(elapsed + pack.start_ms(start), False, 0, pack.count-1)
        return cls(elapsed, True, start, end)

    def index(self, pack):
        return pack.frame_index(self.elapsed, self.loop, self.start, self.end)

    def delay(self, pack):
        return pack.next_frame_delay_ms(self.elapsed, self.loop, self.start, self.end)


def seam(pack, index, end, flip=False, start=0):
    """循环末尾向实际循环起点靠拢；转场不修改原始素材。"""
    remaining = end-index
    if end-start < 6 or not 0 <= remaining < 3:
        return None
    return pack, start, (3-remaining)/4, flip
