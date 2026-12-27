"""真实线程、受控时钟、Win32 边界和无损格式回归。"""
import struct
import tempfile
import threading
import unittest
import zlib
from pathlib import Path
from unittest.mock import patch, Mock

from xiaobo import app, config, frames, menu, render, sound, win32 as w
from xiaobo.actions import load_catalog
from xiaobo.controller import Controller
from xiaobo.playback import Timeline
from tools.audit_assets import write_tiles
try:
    from .test_xiaobo import FakeWindow, FakeTray
except ImportError:
    from test_xiaobo import FakeWindow, FakeTray

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT/"assets"


class CodecTests(unittest.TestCase):
    def test_formats_and_cropping(self):
        # 非对称边距、空帧、非零最末像素、奇数宽高和可变时长。
        w0, h0 = 17, 9
        size = w0*h0*4
        raw = bytes(size) + bytes(68) + b"abcd" + bytes(size-72) + bytes(size-1)+b"z"
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/"sample.xbf"
            for version in (b"XBF1", b"XBF2"):
                data = raw if version == b"XBF1" else frames.encode_xor_frames(raw, 3, size)
                body = zlib.compress(data)
                path.write_bytes(struct.pack("<4sHHHH3HI", version, 3, w0, h0, 0, 30, 40, 70, len(body))+body)
                p = frames.load_pack(path, compact=True)
                self.assertEqual(b"".join(p.frame(i) for i in range(3)), raw)
                write_tiles(p, path)
                self.assertEqual(frames.load_pack(path)._data, raw)
                self.assertEqual(frames.load_pack(path).durations, (30, 40, 70))
                path.write_bytes(path.read_bytes()[:-2])
                with self.assertRaises(frames.FramePackError):
                    frames.load_pack(path)

    def test_reject_oversize_and_invalid_loop(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/"bad.xbf"
            for width in (1, 421):
                payload = zlib.compress(bytes(3000000))
                path.write_bytes(struct.pack("<4sHHHHHI", b"XBF1", 1, width, 1, 0, 42, len(payload))+payload)
                with self.assertRaises(frames.FramePackError):
                    frames.load_pack(path)
        with self.assertRaises(frames.FramePackError):
            frames.validate_action(load_catalog(ASSETS).get("walk"), Mock(count=25))

    def test_equivalent_compositors(self):
        for key in ("idle", "picked-up", "petted", "walk"):
            p = frames.load_pack(ASSETS/"frames"/(key+".xbf"), compact=True)
            a, b = render.Composer(), render.Composer()
            for i in (0, 30, 63, 95):
                for flip in (True, False):
                    expected = a.compose(p.frame(i), None, p.width, p.height, flip_horizontal=flip)
                    self.assertEqual(b.present(p, i, None, 0, flip), expected)

    def test_loop_clock(self):
        p = frames.FramePack("intro", 1, 1, [20, 50, 80, 90], bytes(16))
        for ms, i, delay in ((0, 0, 20), (20, 1, 50), (70, 2, 80), (150, 1, 50)):
            clock = Timeline.for_action(p, ms, segment=(1, 2), intro=True)
            self.assertEqual((clock.index(p), clock.delay(p)), (i, delay))

    def test_cache_pressure_and_static_pose(self):
        c = frames.FrameCache(load_catalog(ASSETS), ASSETS, max_bytes=48*1048576)
        self.addCleanup(c.shutdown)
        idle = c.get("idle")
        self.assertLess(idle.memory_bytes, 7*1048576)
        p = c.get("picked-up")
        c.peek(p.key, activate=True)
        for key in ("landed", "petted", "working", "sleep-wake"):
            c.get(key)
            self.assertIn("picked-up", c.loaded_keys())
            self.assertLessEqual(c.total_bytes, 48*1048576)
        still = c.hold_still(p, 45)
        self.assertLess(still.memory_bytes, 524288)
        self.assertEqual(still.frame(45), p.frame(45))
        self.assertNotIn(p.key, c.loaded_keys())

    def test_menus_and_night(self):
        self.assertIsNone(menu.action_index_from_command(menu.CMD_RESET, 500))
        ctrl = Controller(load_catalog(ASSETS))
        with patch.object(ctrl._rng, "choice", side_effect=lambda items: items[-1]), patch.object(
                ctrl._rng, "random", return_value=0.0):
            self.assertEqual(ctrl.pick_random(hour=23, night_mode_auto=True).key, "curl-sleep")

    def test_sound_uses_worker(self):
        player = sound.SoundPlayer(True)
        played = threading.Event()
        threads = []
        def record(data, flags):
            threads.append((threading.get_ident(), flags))
            played.set()
        with patch.object(sound.winsound, "PlaySound", side_effect=record):
            self.assertTrue(player.play_for_action("meow"))
            self.assertTrue(played.wait(2))
            player.shutdown()
        self.assertNotEqual(threads[0][0], threading.get_ident())
        self.assertFalse(threads[0][1] & sound.winsound.SND_ASYNC)


class AsyncTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.clock = 10000
        self.ready = threading.Event()
        for name, obj in dict(PetWindow=FakeWindow, TrayIcon=FakeTray, now_ms=lambda: self.clock,
                              get_dpi_for_window=lambda hwnd: 96, get_monitor_work_area=lambda x,y: (0,0,1920,1080),
                              get_virtual_screen=lambda: (0,0,1920,1080),
                              get_work_area=lambda: (0,0,1920,1080)).items():
            self.enterContext(patch.object(w, name, obj))
        self.pet = app.XiaoboApp(ROOT, Path(tmp.name))
        self.addCleanup(self.pet.on_destroy)
        self.pet.window.post_pack_ready = self.ready.set

    def deliver(self):
        self.assertTrue(self.ready.wait(3))
        self.ready.clear()
        self.pet.on_pack_ready()

    def test_async_hit_and_join(self):
        p = self.pet
        gate, started = threading.Event(), threading.Event()
        original = p.cache._load
        def slow(action, generation):
            started.set()
            gate.wait(3)
            return original(action, generation)
        with patch.object(p.cache, "_load", side_effect=slow) as calls:
            p.cache.preload_async("petted")
            self.assertTrue(started.wait(2))
            p.on_click()
            self.assertEqual(p.pack.key, "idle")
            self.clock += 400
            gate.set()
            self.deliver()
            self.assertEqual(calls.call_count, 1)
        self.assertEqual(p.pack.key, "petted")
        self.assertEqual(p.frame_started_at, self.clock)
        self.assertTrue(p.composer.transitioning)
        p.tick(self.clock+160)
        self.assertFalse(p.composer.transitioning)
        with patch.object(p.cache, "get", side_effect=AssertionError("UI 同步读取")):
            p.trigger("petted")

    def test_outdated_hover_cannot_override_drag(self):
        p = self.pet
        p.on_hover()
        self.assertTrue(self.ready.wait(2))
        self.ready.clear()
        p.on_drag_start()
        self.deliver()
        self.assertEqual(p.pack.key, "picked-up")
        p.on_drag_end(300, 300)
        if p.requests.current:
            self.deliver()
        self.assertEqual((p.pack.key,p.frame_index), ("landed",32))

    def test_hide_during_load(self):
        p = self.pet
        gate, started = threading.Event(), threading.Event()
        original = p.cache._load
        def slow(action, generation):
            started.set()
            gate.wait(3)
            return original(action, generation)
        with patch.object(p.cache, "_load", side_effect=slow):
            p.trigger("walk")
            self.assertTrue(started.wait(2))
            p.hide()
            gate.set()
            p.cache._executor.submit(lambda: None).result(3)
        self.assertFalse(self.ready.is_set())
        self.assertEqual(p.cache.loaded_keys(), ("idle",))
        self.assertFalse(p.window.timers)

    def test_poll_not_reset(self):
        p = self.pet
        self.assertGreaterEqual(p.window.timers[app.TIMER_ANIM], 84)
        with patch.object(p.window, "set_timer", wraps=p.window.set_timer) as set_timer:
            for _ in range(45):
                self.clock += 84
                p.tick(self.clock)
            self.assertNotIn(app.TIMER_FULLSCREEN, [c.args[0] for c in set_timer.call_args_list])
        p.on_session_lock(True)
        self.assertEqual(p.window.timers, {})
        p.on_session_lock(False)
        self.assertIn(app.TIMER_FULLSCREEN,p.window.timers)

    def test_walk_speed_and_lock(self):
        p = self.pet
        p.trigger("walk")
        self.deliver()
        start = p.x
        self.clock += p.pack.start_ms(p.controller.current.spec["loop"][0])+1000
        p.tick(self.clock)
        self.assertEqual(abs(p.x-start), 72)
        p.toggle_click_through()
        self.assertFalse(p._strolling)
        p.trigger("walk")
        self.assertFalse(p._strolling)

    def test_tray_fallback(self):
        p = self.pet
        p._toggle_ok = p._unlock_ok = False
        p.tray.recreate = lambda: False
        with self.assertLogs("xiaobo", level="WARNING"):
            p.on_taskbar_created()
        self.assertIn(app.TIMER_TRAY, p.window.timers)
        p.hide()
        p.toggle_click_through()
        self.assertTrue(p.visible)
        self.assertFalse(p.click_through)
        p.tray.recreate = lambda: True
        p.on_timer(app.TIMER_TRAY)
        self.assertNotIn(app.TIMER_TRAY, p.window.timers)

    def test_close_releases_images_and_is_idempotent(self):
        self.pet.on_destroy()
        self.pet.on_destroy()
        self.assertIsNone(self.pet.pack)
        self.assertIsNone(self.pet.composer)
        self.assertFalse(self.pet.bubbles)
        self.assertFalse(self.pet.cache.loaded_keys())

    def test_dpi_anchor_and_grab(self):
        p = self.pet
        p.on_dpi_change(144, (100, 200, 730, 716))
        self.assertEqual((p.x,p.y), (100,200))
        for width, height in [(420,344),(840,688)]:
            x,y = config.clamp_position(-4000,4000,(-1920,0,1920,1080),width,height)
            self.assertGreater(x+width//2, -1920)
            self.assertLess(y+int(height*.72),1080)
