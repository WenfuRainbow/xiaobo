"""极克制的轻音效合成与异步播放（仅用标准库 wave/math/winsound，默认静音）。"""

from __future__ import annotations

import io
import math
import struct
import wave
from concurrent.futures import ThreadPoolExecutor
from threading import Lock

from .actions import BEHAVIORS
from typing import Dict, Optional

try:
    import winsound
except ImportError:  # pragma: no cover - 非 Windows 环境兜底
    winsound = None  # type: ignore[assignment]

SAMPLE_RATE = 22050


def _pack_wav(samples) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(SAMPLE_RATE)
        data = struct.pack("<%dh" % len(samples), *samples)
        wf.writeframes(data)
    return buf.getvalue()


def _synth_meow() -> bytes:
    """轻柔短促的“喵~”滑音（约 0.28s，低音量不刺耳）。"""
    n = int(SAMPLE_RATE * 0.28)
    samples = []
    phase = 0.0
    for i in range(n):
        t = i / float(n)
        env = math.sin(math.pi * t) ** 1.4
        freq = 560.0 + 260.0 * math.sin(math.pi * min(1.0, t * 1.2)) - 140.0 * t
        phase += 2.0 * math.pi * freq / SAMPLE_RATE
        val = (0.7 * math.sin(phase) + 0.25 * math.sin(2.0 * phase)) * env * 2600
        samples.append(max(-32767, min(32767, int(val))))
    return _pack_wav(samples)


def _synth_purr() -> bytes:
    """温暖低频轻呼噜声（约 0.35s）。"""
    n = int(SAMPLE_RATE * 0.35)
    samples = []
    for i in range(n):
        t = i / float(SAMPLE_RATE)
        u = i / float(n)
        env = math.sin(math.pi * u) ** 0.8
        mod = 0.55 + 0.45 * math.sin(2.0 * math.pi * 26.0 * t)
        val = (
            math.sin(2.0 * math.pi * 115.0 * t) * 0.6
            + math.sin(2.0 * math.pi * 230.0 * t) * 0.25
        ) * mod * env * 2200
        samples.append(max(-32767, min(32767, int(val))))
    return _pack_wav(samples)


def _synth_chirp(f0: float, f1: float, dur: float = 0.14) -> bytes:
    """轻短柔和提示音（用于受惊、小鱼干、落地轻反馈）。"""
    n = int(SAMPLE_RATE * dur)
    samples = []
    phase = 0.0
    for i in range(n):
        t = i / float(n)
        env = math.sin(math.pi * t) ** 1.2
        freq = f0 + (f1 - f0) * t
        phase += 2.0 * math.pi * freq / SAMPLE_RATE
        val = math.sin(phase) * env * 2200
        samples.append(max(-32767, min(32767, int(val))))
    return _pack_wav(samples)


ACTION_SOUND_MAP = {k: v["sound"] for k, v in BEHAVIORS.items() if v.get("sound")}


class SoundPlayer:
    """按需懒生成并缓存内存 WAV，异步零阻塞播放。"""

    def __init__(self, enabled: bool = False) -> None:
        self.enabled = bool(enabled)
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="xiaobo-sound")
        self._busy = Lock()
        self._cache: Dict[str, bytes] = {}

    def _get_wav(self, kind: str) -> Optional[bytes]:
        if kind in self._cache:
            return self._cache[kind]
        if kind == "meow":
            wav = _synth_meow()
        elif kind == "purr":
            wav = _synth_purr()
        elif kind == "startled":
            wav = _synth_chirp(520.0, 920.0, 0.13)
        elif kind == "snack":
            wav = _synth_chirp(420.0, 560.0, 0.11)
        elif kind == "happy":
            wav = _synth_chirp(587.0, 880.0, 0.18)
        elif kind == "soft":
            wav = _synth_chirp(360.0, 280.0, 0.10)
        else:
            return None
        self._cache[kind] = wav
        return wav

    def play_for_action(self, action_key: str) -> bool:
        if not self.enabled or winsound is None:
            return False
        kind = ACTION_SOUND_MAP.get(action_key)
        if not kind:
            return False
        if not self._busy.acquire(blocking=False):
            return False
        try:
            self._pool.submit(self._play, kind)
            return True
        except RuntimeError:
            self._busy.release()
            return False

    def _play(self, kind: str) -> None:
        try:
            wav = self._get_wav(kind)
            if wav and self.enabled:
                # SND_MEMORY 仅支持同步播放，合成和播放都在专用线程完成。
                winsound.PlaySound(wav, winsound.SND_MEMORY | winsound.SND_NODEFAULT)
        except RuntimeError:
            import logging
            logging.getLogger("xiaobo").warning("音效播放失败 %s", kind)
        finally:
            self._busy.release()

    def shutdown(self) -> None:
        self.enabled = False
        self._pool.shutdown(wait=False, cancel_futures=True)
