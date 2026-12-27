"""不可见原生窗口的消息循环和资源回收测试。不会写入用户的桌宠设置。"""
import ctypes
import statistics
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from xiaobo import app, win32 as w


class Counters(ctypes.Structure):
    _fields_ = [("size", ctypes.c_ulong), ("faults", ctypes.c_ulong)] + [
        (k, ctypes.c_size_t) for k in ("peak", "working", "a", "b", "c", "d", "e", "f")
    ]


def sample():
    handle = ctypes.c_void_p(-1)
    c = Counters()
    c.size = ctypes.sizeof(c)
    if not w.kernel32.K32GetProcessMemoryInfo(handle, ctypes.byref(c), c.size):
        raise ctypes.WinError(ctypes.get_last_error())
    return {"working_MiB": round(c.working/1048576, 2), "peak_MiB": round(c.peak/1048576, 2),
            "GDI": w.user32.GetGuiResources(handle, 0)}


class Probe(app.XiaoboApp):
    STEP = 90
    TIMEOUT = 95

    def __init__(self, folder):
        self.polls = []
        self.switches = []
        self.paints = []
        self.errors = []
        self.pending = None
        super().__init__(ROOT, folder)
        self.keys = [a.key for a in self.catalog]*2
        self.window.set_timer(self.STEP, 143)
        self.window.set_timer(self.TIMEOUT, 35000)

    def _paint(self, now):
        start = time.perf_counter()
        super()._paint(now)
        self.paints.append((time.perf_counter()-start)*1000)

    def on_error(self, text):
        self.errors.append(text)
        self.quit()

    def on_pack_ready(self):
        super().on_pack_ready()
        if not self.requests.current:
            self._measure()

    def _measure(self):
        if self.pending:
            key, start = self.pending
            if self.pack.key != key:
                raise RuntimeError(f"expected {key}, received {self.pack.key}")
            self.switches.append((time.perf_counter()-start)*1000)
            self.pending = None

    def on_timer(self, timer_id):
        if timer_id == self.TIMEOUT:
            raise TimeoutError("原生消息超时")
        if timer_id == app.TIMER_FULLSCREEN:
            self.polls.append(self.now())
        if timer_id != self.STEP:
            return super().on_timer(timer_id)
        if self.requests.current:
            return
        if not self.keys:
            self.hide()
            print("hidden", sample())
            self.quit()
            return
        n = len(self.keys)
        self.window.set_scale((75, 100, 125)[n%3], dpi=(96, 120, 144, 192)[n%4])
        self._paint(self.now())
        key = self.keys.pop()
        self.pending = key, time.perf_counter()
        self.trigger(key)
        if not self.requests.current:
            self._measure()


def main():
    w.enable_dpi_awareness()
    with (tempfile.TemporaryDirectory() as folder,
          patch.object(w.PetWindow, "show", lambda *a, **kw: None),
          patch.object(w.PetWindow, "register_hotkey", return_value=False),
          patch.object(w, "TrayIcon"),
          patch.object(w, "is_fullscreen_app_active", return_value=False),
          patch.object(w, "get_idle_input_ms", return_value=0)):
        pet = Probe(Path(folder))
        print("idle", sample())
        try:
            pet.run()
        finally:
            pet.window.destroy()
            pet.on_destroy()
        if pet.errors or len(pet.switches) != len(pet.catalog)*2 or len(pet.polls) < 2:
            raise RuntimeError(pet.errors or "动作或系统定时器未完成")
        print("closed", sample(), "polls", len(pet.polls))
        print("switches", len(pet.switches), "median_ms", round(statistics.median(pet.switches), 2),
              "max_ms", round(max(pet.switches), 2),
              "paint_p95_ms", round(statistics.quantiles(pet.paints, n=20)[18], 2))


if __name__ == "__main__":
    main()
