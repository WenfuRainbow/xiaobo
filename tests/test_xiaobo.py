"""小波桌宠离线测试：资源完整性、动作状态机、配置、菜单与整流程（模拟窗口）。"""

from __future__ import annotations

import ast
import base64
import json
import logging
import os
import random
import struct
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from xiaobo import actions as actions_module  # noqa: E402
from xiaobo import app as app_module  # noqa: E402
from xiaobo import autostart  # noqa: E402
from xiaobo import bubbles as bubbles_module  # noqa: E402
from xiaobo import config as config_module  # noqa: E402
from xiaobo import controller as controller_module  # noqa: E402
from xiaobo import frames as frames_module  # noqa: E402
from xiaobo import menu as menu_module  # noqa: E402
from xiaobo import render as render_module  # noqa: E402
from xiaobo import sound as sound_module
from xiaobo import texts  # noqa: E402
from xiaobo import win32 as w32  # noqa: E402

ASSETS = ROOT / "assets"
WORK = (0, 0, 1920, 1040)
VIRTUAL = (0, 0, 1920, 1080)
ZERO_TOP = bytes(render_module.TOP_BYTES)
ZERO_BUBBLE = bytes(render_module.BUBBLE_BYTES)
DEFAULT_X = 1920 - render_module.WIDTH - config_module.MARGIN_RIGHT
DEFAULT_Y = 1040 - render_module.HEIGHT - config_module.MARGIN_BOTTOM
MIN_CLAMP_X = -render_module.WIDTH // 2 + 24


def _compose(frame, strip=None, frame_width=None, frame_height=None) -> bytes:
    return bytes(render_module.Composer().compose(frame, strip, frame_width=frame_width, frame_height=frame_height))


def _premultiply_ok(data: bytes) -> bool:
    """粗略检查预乘不变量：每个像素 B、G、R 都不大于 A。"""
    step = 4
    total = len(data)
    for i in range(0, total, step):
        a = data[i + 3]
        if data[i] > a or data[i + 1] > a or data[i + 2] > a:
            return False
    return True


class AssetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.catalog = actions_module.load_catalog(ASSETS)
        cls.bubbles = bubbles_module.load_bubbles(ASSETS)

    def test_catalog_has_24_actions_in_order(self) -> None:
        n = len(self.catalog)
        self.assertGreaterEqual(n, 24)
        self.assertEqual([a.num for a in self.catalog], list(range(1, n + 1)))
        self.assertEqual(len({a.key for a in self.catalog}), n)
        self.assertTrue(self.catalog.idle.is_idle)
        self.assertEqual(self.catalog.idle.bubble, "")
        for action in self.catalog:
            self.assertEqual(action.file, "frames/%s.xbf" % action.key)
            self.assertTrue((ASSETS / action.file).exists(), action.file)
        expected_ambient = {k for k in actions_module.AMBIENT_KEYS if self.catalog.has(k)}
        self.assertEqual({a.key for a in self.catalog.random_pool}, expected_ambient)
        self.assertTrue(all(not a.is_idle for a in self.catalog.random_pool))
        self.assertEqual(len(self.catalog.manual_only_pool), n - 1 - len(expected_ambient))
        self.assertTrue(all(not a.is_idle for a in self.catalog.manual_only_pool))
        self.assertFalse(set(a.key for a in self.catalog.random_pool) & set(a.key for a in self.catalog.manual_only_pool))
        grouped = [a.key for _t, group in self.catalog.menu_groups for a in group]
        self.assertEqual(len(grouped), n)

    def test_frame_packs_are_valid(self) -> None:
        for action in self.catalog:
            pack = frames_module.load_pack(ASSETS / action.file, action.key)
            self.assertIn(pack.width, (236, 320, 420), action.key)
            self.assertIn(pack.height, (236, 312), action.key)
            frames_module.validate_action(action, pack)
            self.assertGreater(pack.count, 0)
            self.assertTrue(all(d > 0 for d in pack.durations))
            self.assertEqual(pack.total_ms, sum(pack.durations))
            first = pack.frame(0)
            self.assertEqual(len(first), pack.width * pack.height * 4)
            self.assertTrue(_premultiply_ok(bytes(first[0:4096])), action.key)
            # 画面必须真的不透明：统计 alpha>0 的像素比例
            alpha = first[3::4]
            visible = sum(1 for a in alpha if a > 0)
            self.assertGreater(visible / float(pack.width * pack.height), 0.08, action.key)

    def test_contact_shadow_is_localized_not_full_width_band(self) -> None:
        """旧版把白底地面整行转成半透明灰条；现在阴影只出现在猫脚附近。"""
        pack = frames_module.load_pack(ASSETS / self.catalog.idle.file, "idle")
        for frame_idx in (0, 20, 60):
            frame = pack.frame(frame_idx)
            alpha = frame[3::4]
            bottom = alpha[(236 - 8) * 236 :]
            visible = sum(1 for a in bottom if a > 8)
            self.assertLess(visible, 236 * 2, "idle 帧 %d 底部阴影过宽" % frame_idx)
            # 左右下角应完全透明（窗口透明区域可以穿透点击）
            for y in (235, 234, 230):
                row = alpha[y * 236 : (y + 1) * 236]
                self.assertEqual(max(row[:24]), 0, "左下角不透明")
                self.assertEqual(max(row[-24:]), 0, "右下角不透明")

    def test_paws_stay_opaque_after_matte(self) -> None:
        """脚爪区域不能被抠像填成透明洞（旧参数下多个动作的左脚/前爪缺块）。"""
        cases = (
            ("idle", 0, 60, 200, 185, 232, 0.54),
            ("waking", 48, 141, 184, 170, 207, 0.82),
            ("pounce-play", 48, 62, 96, 196, 228, 0.38),
            ("stretch", 32, 30, 200, 200, 232, 0.22),
            ("chase-tail", 16, 60, 200, 190, 230, 0.48),
        )
        packs = {}
        for key, frame_idx, x0, x1, y0, y1, minimum in cases:
            if key not in packs:
                packs[key] = frames_module.load_pack(ASSETS / "frames" / (key + ".xbf"), key)
            pack = packs[key]
            frame = pack.frame(frame_idx)
            alpha = frame[3::4]
            dx = (pack.width - 236) // 2
            dy = pack.height - 236
            opaque = 0
            for y in range(y0 + dy, y1 + dy):
                row = alpha[y * pack.width : (y + 1) * pack.width]
                opaque += sum(1 for a in row[x0 + dx : x1 + dx] if a > 128)
            ratio = opaque / float((x1 - x0) * (y1 - y0))
            self.assertGreater(ratio, minimum, "%s 帧 %d 脚爪缺失" % (key, frame_idx))

    def test_frame_pack_rejects_corrupt_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "bad.xbf"
            bad.write_bytes(b"NOPE" + b"\x00" * 40)
            with self.assertRaises(frames_module.FramePackError):
                frames_module.load_pack(bad)
            bad.write_bytes(b"XBF1" + struct.pack("<HHHH", 1, 1, 1, 0) + b"\x01\x00" + b"\x00")
            with self.assertRaises(frames_module.FramePackError):
                frames_module.load_pack(bad)

    def test_frame_index_timing(self) -> None:
        pack = frames_module.load_pack(ASSETS / self.catalog.idle.file, "idle")
        first = pack.durations[0]
        self.assertEqual(pack.frame_index(0, loop=False), 0)
        self.assertEqual(pack.frame_index(first - 1, loop=False), 0)
        self.assertEqual(pack.frame_index(first, loop=False), 1)
        self.assertEqual(pack.frame_index(pack.total_ms - 1, loop=False), pack.count - 1)
        self.assertEqual(pack.frame_index(pack.total_ms, loop=False), pack.count)
        self.assertEqual(pack.frame_index(pack.total_ms, loop=True), 0)
        self.assertEqual(pack.frame_index(-50, loop=True), 0)
        self.assertEqual(pack.frame_index(pack.total_ms - 1, loop=True), pack.count - 1)
        # 只循环中间一段帧（安静模式的持续动作）
        start, end = 45, 53
        first_in = pack._ends[start - 1]
        last_in = pack._ends[end]
        span = last_in - first_in
        self.assertEqual(pack.frame_index(0, loop=True, start=start, end=end), start)
        self.assertEqual(pack.frame_index(span - 1, loop=True, start=start, end=end), end)
        self.assertEqual(pack.frame_index(span, loop=True, start=start, end=end), start)
        self.assertEqual(
            pack.frame_index(first_in + pack.durations[start], loop=True, start=start, end=end), start + 1
        )
        with self.assertRaises(ValueError):
            pack.frame_index(0, loop=True, start=-1, end=3)
        with self.assertRaises(ValueError):
            pack.frame_index(0, loop=True, start=5, end=4)
        with self.assertRaises(ValueError):
            pack.frame_index(0, loop=True, start=0, end=pack.count)

    def test_bubbles_cover_all_action_and_flash_texts(self) -> None:
        expected = {action.bubble for action in self.catalog if action.bubble}
        for variants in texts.ACTION_BUBBLE_VARIANTS.values():
            expected.update(v for v in variants if v)
        expected.update(getattr(texts, name) for name in dir(texts) if name.startswith("FLASH_"))
        self.assertEqual(set(self.bubbles), expected)
        for action in self.catalog:
            if not action.bubble:
                continue
            self.assertIn(action.bubble, self.bubbles)
        for name in dir(texts):
            if name.startswith("FLASH_"):
                self.assertIn(getattr(texts, name), self.bubbles, name)
        for text, strip in self.bubbles.items():
            self.assertEqual(len(strip), render_module.BUBBLE_BYTES, text)
            self.assertTrue(_premultiply_ok(strip[:4000]), text)
            self.assertNotEqual(strip, ZERO_BUBBLE, text)

    def test_icon_exists(self) -> None:
        self.assertGreater((ASSETS / "xiaobo.ico").stat().st_size, 1000)

    def test_frame_cache_lru_keeps_idle(self) -> None:
        cache = frames_module.FrameCache(self.catalog, ASSETS, max_items=3)
        for key in ("idle", "meow", "stretch", "yawn"):
            self.assertEqual(cache.get(key).key, key)
        self.assertEqual(cache.loaded_keys(), ("idle", "stretch", "yawn"))
        cache.get("stretch")
        cache.get("head-tilt")
        self.assertEqual(cache.loaded_keys(), ("idle", "stretch", "head-tilt"))
        with self.assertRaises(KeyError):
            cache.get("not-a-real-action")

    def test_composer_layout(self) -> None:
        frame = bytes((i % 251 for i in range(render_module.PET_BYTES)))
        strip = bytes((255 - (i % 200) for i in range(render_module.BUBBLE_BYTES)))
        out = _compose(frame, strip)
        self.assertEqual(len(out), render_module.WINDOW_BYTES)
        self.assertNotEqual(out[: render_module.TOP_BYTES], ZERO_TOP)
        self.assertEqual(out[render_module.TOP_BYTES :], frame)
        out2 = _compose(frame, None)
        self.assertEqual(out2[: render_module.TOP_BYTES], ZERO_TOP)
        self.assertEqual(out2[render_module.TOP_BYTES :], frame)
        # 兼容老 236×236 帧包居中合成
        legacy = bytes((i % 239 for i in range(render_module.LEGACY_PET_BYTES)))
        out_legacy = _compose(legacy, None)
        self.assertEqual(len(out_legacy), render_module.WINDOW_BYTES)
        with self.assertRaises(ValueError):
            render_module.Composer().compose(b"short")
        with self.assertRaises(ValueError):
            render_module.Composer().compose(frame, b"short")

    def test_runtime_has_no_third_party_or_opencode_imports(self) -> None:
        forbidden = {"PIL", "numpy", "tkinter", "PyQt5", "PyQt6", "PySide6", "webview", "pystray", "opencode"}
        for py in sorted((ROOT / "xiaobo").glob("*.py")):
            tree = ast.parse(py.read_text(encoding="utf-8"), filename=str(py))
            for node in ast.walk(tree):
                names = []
                if isinstance(node, ast.Import):
                    names = [alias.name.split(".")[0] for alias in node.names]
                elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                    names = [node.module.split(".")[0]]
                for name in names:
                    self.assertNotIn(name, forbidden, "%s 引用了 %s" % (py.name, name))


class ControllerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.catalog = actions_module.load_catalog(ASSETS)

    def test_initial_idle_wait_window(self) -> None:
        for seed in range(30):
            ctrl = controller_module.Controller(self.catalog, random.Random(seed))
            ctrl.start(1000)
            self.assertTrue(ctrl.is_idle)
            self.assertGreaterEqual(ctrl.next_random_at - 1000, 45000)
            self.assertLessEqual(ctrl.next_random_at - 1000, 90000)
            self.assertIsNone(ctrl.due_random(ctrl.next_random_at - 1))

    def test_due_random_then_finish(self) -> None:
        ctrl = controller_module.Controller(self.catalog, random.Random(1))
        ctrl.start(0)
        due = ctrl.next_random_at
        action = ctrl.due_random(due)
        self.assertIsNotNone(action)
        self.assertFalse(action.is_idle)
        self.assertEqual(ctrl.current, action)
        self.assertIsNone(ctrl.due_random(due + 1000))
        ctrl.finish_action(due + 3990)
        if action.key == "sleep-wake":
            self.assertEqual(ctrl.current.key, "waking")
            ctrl.finish_action(due + 7980)
            base_t = due + 7980
        else:
            base_t = due + 3990
        self.assertTrue(ctrl.is_idle)
        self.assertGreaterEqual(ctrl.next_random_at - base_t, 45000)
        self.assertLessEqual(ctrl.next_random_at - base_t, 90000)

    def test_random_never_repeats_and_covers_ambient_pool_only(self) -> None:
        ctrl = controller_module.Controller(self.catalog, random.Random(20261223))
        ctrl.start(0)
        seen = {}
        prev = None
        now = 0
        for _ in range(600):
            now = ctrl.next_random_at
            action = ctrl.due_random(now)
            self.assertIsNotNone(action)
            self.assertNotEqual(action.key, "idle")
            self.assertIn(action.key, actions_module.AMBIENT_KEYS)
            self.assertNotEqual(action.key, prev)
            seen[action.key] = seen.get(action.key, 0) + 1
            prev = action.key
            now += 3990
            ctrl.finish_action(now)
            if action.key == "sleep-wake":
                self.assertEqual(ctrl.current.key, "waking")
                now += 3990
                ctrl.finish_action(now)
        expected_ambient = {a.key for a in self.catalog.random_pool}
        self.assertEqual(set(seen), expected_ambient)
        self.assertGreater(min(seen.values()), 10)

    def test_manual_only_actions_never_auto_play_but_can_be_triggered(self) -> None:
        manual_only = set(a.key for a in self.catalog.manual_only_pool)
        self.assertEqual(len(manual_only), len(self.catalog) - 1 - len(self.catalog.random_pool))
        ctrl = controller_module.Controller(self.catalog, random.Random(11))
        ctrl.start(0)
        for _ in range(300):
            action = ctrl.trigger_random(100)
            self.assertNotIn(action.key, manual_only)
            self.assertIn(action.key, actions_module.AMBIENT_KEYS)
        for key in sorted(manual_only):
            got = ctrl.trigger(key, 200)
            self.assertEqual(got.key, key)
            self.assertEqual(ctrl.current.key, key)

    def test_manual_trigger_all_actions(self) -> None:
        ctrl = controller_module.Controller(self.catalog, random.Random(3))
        ctrl.start(100)
        for action in self.catalog:
            got = ctrl.trigger(action.key, 1000)
            self.assertEqual(got.key, action.key)
            self.assertEqual(ctrl.current.key, action.key)
            if action.is_idle:
                self.assertTrue(ctrl.is_idle)
                self.assertTrue(ctrl.next_random_at >= 1000 + 8000)
            else:
                self.assertFalse(ctrl.is_idle)
                self.assertEqual(ctrl.last_random_key, action.key)

    def test_random_avoids_manual_action_and_previous(self) -> None:
        ctrl = controller_module.Controller(self.catalog, random.Random(5))
        ctrl.start(0)
        for manual in ("meow", "stretch", "yawn", "making"):
            ctrl.trigger(manual, 100)
            for _ in range(25):
                action = ctrl.trigger_random(100)
                self.assertNotEqual(action.key, manual)
                self.assertNotEqual(action.key, "idle")
                self.assertIn(action.key, actions_module.AMBIENT_KEYS)
                # 连续随机也不会和上一个随机动作相同
                prev = action.key
                action = ctrl.trigger_random(100)
                self.assertNotEqual(action.key, prev)
                self.assertIn(action.key, actions_module.AMBIENT_KEYS)
                ctrl.trigger(manual, 100)

    def test_trigger_unknown_raises(self) -> None:
        ctrl = controller_module.Controller(self.catalog, random.Random(5))
        with self.assertRaises(KeyError):
            ctrl.trigger("fly", 0)

    def test_quiet_mode_sustains_action_and_ignores_due_random(self) -> None:
        expected_quiet = [k for k, _l, _r in actions_module.QUIET_ACTIONS if self.catalog.has(k)]
        self.assertEqual([k for k, _l, _r in self.catalog.quiet_actions], expected_quiet)
        ctrl = controller_module.Controller(self.catalog, random.Random(1))
        ctrl.start(0)
        # 默认端坐；也可以选择忙一会儿 / 打盹 / 趴下休息
        ctrl.set_quiet(True, 100)
        self.assertTrue(ctrl.quiet_mode)
        self.assertTrue(ctrl.is_idle)
        self.assertTrue(ctrl.is_looping)
        self.assertIsNone(ctrl.due_random(ctrl.next_random_at + 500000))
        action = ctrl.set_quiet(True, 200, "working")
        self.assertEqual(action.key, "working")
        self.assertEqual(ctrl.current.key, "working")
        self.assertFalse(ctrl.is_idle)
        self.assertTrue(ctrl.is_looping)
        self.assertEqual(ctrl.quiet_loop_range, actions_module.QUIET_LOOP_RANGES["working"])
        self.assertIsNone(ctrl.due_random(ctrl.next_random_at + 500000))
        # 打盹 / 趴下休息固定单帧静止，循环任意时刻都停在同一帧，不会眼睛抽搐
        for key in ("sleep-wake", "loaf-rest"):
            start, end = actions_module.QUIET_LOOP_RANGES[key]
            self.assertEqual(start, end)
            pack = frames_module.load_pack(ASSETS / "frames" / (key + ".xbf"), key)
            for elapsed in (0, 1, 41, 42, 500, 4000):
                self.assertEqual(pack.frame_index(elapsed, loop=True, start=start, end=end), start)
        # 安静模式下仍可手动播放一次，播完回到持续动作（不是端坐）且不会自动随机
        self.assertEqual(ctrl.trigger("sniff-camera", 300).key, "sniff-camera")
        self.assertFalse(ctrl.is_looping)
        self.assertIsNone(ctrl.due_random(ctrl.next_random_at + 500000))
        ctrl.finish_action(5000)
        self.assertEqual(ctrl.current.key, "working")
        self.assertTrue(ctrl.is_looping)
        self.assertIsNone(ctrl.due_random(ctrl.next_random_at + 500000))
        # 切换到睡觉
        self.assertEqual(ctrl.set_quiet(True, 5100, "sleep-wake").key, "sleep-wake")
        self.assertEqual(ctrl.quiet_key, "sleep-wake")
        self.assertTrue(ctrl.is_looping)
        with self.assertRaises(KeyError):
            ctrl.set_quiet(True, 5200, "sniff-camera")
        # 退出安静模式：从现在重新计时，到点后会随机
        ctrl.set_quiet(False, 6000)
        self.assertFalse(ctrl.quiet_mode)
        self.assertTrue(ctrl.is_idle)
        self.assertGreaterEqual(ctrl.next_random_at - 6000, 45000)
        self.assertLessEqual(ctrl.next_random_at - 6000, 90000)
        self.assertIsNotNone(ctrl.due_random(ctrl.next_random_at))


class ConfigTests(unittest.TestCase):
    def test_default_position_is_bottom_right(self) -> None:
        self.assertEqual(config_module.default_position(WORK), (DEFAULT_X, DEFAULT_Y))

    def test_clamp(self) -> None:
        self.assertEqual(config_module.clamp_position(-9999, -9999, VIRTUAL), (MIN_CLAMP_X, 0))
        self.assertEqual(config_module.clamp_position(9999, 9999, VIRTUAL), (1686, 804))
        self.assertEqual(config_module.clamp_position(100, 200, VIRTUAL), (100, 200))

    def test_load_default_and_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            state = config_module.load_state(path, WORK, VIRTUAL)
            self.assertEqual((state["x"], state["y"], state["always_on_top"]), (DEFAULT_X, DEFAULT_Y, True))
            self.assertEqual(state["opacity"], 100)
            self.assertEqual(state["scale"], 100)
            self.assertEqual(state["frequency"], "normal")
            self.assertTrue(
                config_module.save_state(
                    path,
                    300,
                    220,
                    False,
                    extra={"opacity": 75, "scale": 125, "quiet_key": "working", "click_through": True},
                )
            )
            state = config_module.load_state(path, WORK, VIRTUAL)
            self.assertEqual((state["x"], state["y"], state["always_on_top"]), (300, 220, False))
            self.assertEqual(state["opacity"], 75)
            self.assertEqual(state["scale"], 125)
            self.assertEqual(state["quiet_key"], "working")
            self.assertTrue(state["click_through"])

    def test_offscreen_or_corrupt_falls_back_but_keeps_topmost(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            path.write_text(json.dumps({"x": 9000, "y": 9000, "always_on_top": False}), encoding="utf-8")
            state = config_module.load_state(path, WORK, VIRTUAL)
            self.assertEqual((state["x"], state["y"], state["always_on_top"]), (DEFAULT_X, DEFAULT_Y, False))
            path.write_text("{broken", encoding="utf-8")
            self.assertEqual(config_module.load_state(path, WORK, VIRTUAL)["always_on_top"], True)
            path.write_text(json.dumps({"x": "a", "y": None}), encoding="utf-8")
            self.assertEqual(config_module.load_state(path, WORK, VIRTUAL)["x"], DEFAULT_X)
            path.write_text('{"x": NaN, "y": Infinity, "always_on_top": false}', encoding="utf-8")
            bad_float = config_module.load_state(path, WORK, VIRTUAL)
            self.assertEqual((bad_float["x"], bad_float["y"], bad_float["always_on_top"]), (DEFAULT_X, DEFAULT_Y, False))

    def test_save_failure_returns_false(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            blocker = Path(tmp) / "file"
            blocker.write_text("x", encoding="utf-8")
            self.assertFalse(config_module.save_state(blocker / "config.json", 1, 2, True))


class MenuTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.catalog = actions_module.load_catalog(ASSETS)

    def _flat(self, entries):
        return list(menu_module.iter_items(entries))

    def test_pet_menu_lists_all_actions_and_toggles(self) -> None:
        entries = menu_module.build_pet_menu(self.catalog, True, False)
        items = self._flat(entries)
        n = len(self.catalog)
        action_items = [it for it in items if menu_module.action_index_from_command(it.id, n) is not None]
        self.assertEqual(len(action_items), n)
        seen_indices = set()
        for item in action_items:
            idx = menu_module.action_index_from_command(item.id, n)
            seen_indices.add(idx)
            self.assertEqual(item.label, self.catalog.actions[idx].menu_label)
        self.assertEqual(seen_indices, set(range(n)))
        labels = {it.id: it.label for it in items}
        self.assertEqual(labels[menu_module.CMD_RANDOM], "随机来一个动作")
        self.assertEqual(labels[menu_module.CMD_QUIET_OFF], "关闭（正常随机）")
        self.assertEqual(labels[menu_module.quiet_command_id(0)], "端坐")
        self.assertEqual(labels[menu_module.quiet_command_id(1)], "忙一会儿")
        self.assertEqual(labels[menu_module.quiet_command_id(2)], "打盹")
        self.assertEqual(labels[menu_module.quiet_command_id(3)], "趴下休息")
        self.assertEqual(labels[menu_module.CMD_RESET], "回到右下角")
        self.assertIn("隐藏小波", labels[menu_module.CMD_HIDE])
        self.assertEqual(labels[menu_module.CMD_ABOUT], "关于小波")
        self.assertEqual(labels[menu_module.CMD_EXIT], "退出小波")
        by_id = {it.id: it for it in items}
        self.assertTrue(by_id[menu_module.CMD_TOPMOST].checked)
        self.assertFalse(by_id[menu_module.CMD_AUTOSTART].checked)
        self.assertTrue(by_id[menu_module.CMD_QUIET_OFF].checked)
        self.assertFalse(by_id[menu_module.quiet_command_id(0)].checked)
        quiet_items = self._flat(menu_module.build_pet_menu(self.catalog, False, False, "working"))
        quiet_by_id = {it.id: it for it in quiet_items}
        self.assertFalse(quiet_by_id[menu_module.CMD_QUIET_OFF].checked)
        self.assertTrue(quiet_by_id[menu_module.quiet_command_id(1)].checked)
        self.assertFalse(quiet_by_id[menu_module.quiet_command_id(0)].checked)
        quiet_tray = self._flat(menu_module.build_tray_menu(self.catalog, False, False, True, "sleep-wake"))
        quiet_tray_by_id = {it.id: it for it in quiet_tray}
        self.assertTrue(quiet_tray_by_id[menu_module.quiet_command_id(2)].checked)
        # 「安静模式」「手动触发动作（24）」「外观与防打扰」三个顶层子菜单
        subs = [e for e in entries if isinstance(e, menu_module.SubMenu)]
        self.assertEqual(len(subs), 3)
        quiet_sub = next(s for s in subs if s.label == "安静模式")
        manual_sub = next(s for s in subs if str(n) in s.label)
        self.assertEqual(len(manual_sub.items), len(self.catalog.menu_groups))
        self.assertEqual(len([e for e in quiet_sub.items if isinstance(e, menu_module.MenuSeparator)]), 1)
        self.assertIsNone(menu_module.action_index_from_command(9999, 24))
        self.assertIsNone(menu_module.quiet_index_from_command(9999, 4))

    def test_tray_menu_toggle_label_follows_visibility(self) -> None:
        visible = self._flat(menu_module.build_tray_menu(self.catalog, False, True, True))
        by_id = {it.id: it for it in visible}
        self.assertIn("隐藏小波", by_id[menu_module.CMD_TOGGLE].label)
        self.assertFalse(by_id[menu_module.CMD_TOPMOST].checked)
        self.assertTrue(by_id[menu_module.CMD_AUTOSTART].checked)
        self.assertEqual(len([it for it in visible if menu_module.CMD_ACTION_BASE <= it.id < menu_module.CMD_ACTION_BASE + len(self.catalog)]), len(self.catalog))
        hidden = self._flat(menu_module.build_tray_menu(self.catalog, False, True, False))
        self.assertIn("显示小波", {it.id: it for it in hidden}[menu_module.CMD_TOGGLE].label)

    def test_idle_menu_label(self) -> None:
        self.assertEqual(self.catalog.idle.menu_label, "端坐（待机）")
        self.assertEqual(self.catalog.get("meow").menu_label, "喵喵叫")


class AutostartTests(unittest.TestCase):
    def test_build_command_source_and_frozen(self) -> None:
        cmd = autostart.build_command(ROOT)
        self.assertIn("xiaobo_pet.pyw", cmd)
        fake_exe = Path(r"C:\Apps\XiaoboPet\XiaoboPet.exe")
        with patch.object(autostart.sys, "frozen", True, create=True):
            with patch.object(autostart.sys, "executable", str(fake_exe)):
                self.assertEqual(autostart.launcher_exe(), str(fake_exe))
                self.assertEqual(autostart.build_command(ROOT), '"%s"' % fake_exe)

    def test_launcher_exe_prefers_pythonw(self) -> None:
        exe = Path(autostart.launcher_exe())
        self.assertTrue(exe.name.lower() == "pythonw.exe" or not exe.is_absolute())

    def test_set_enabled_writes_and_deletes_registry_and_cleans_legacy_lnk(self) -> None:
        store = {}

        class FakeKey:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        def fake_create(_root, _path, _res, _access):
            return FakeKey()

        def fake_open(_root, _path, _res, _access):
            return FakeKey()

        def fake_set(_key, name, _res, _typ, val):
            store[name] = val

        def fake_query(_key, name):
            if name not in store:
                raise FileNotFoundError(name)
            return (store[name], 1)

        def fake_del(_key, name):
            if name not in store:
                raise FileNotFoundError(name)
            del store[name]

        with tempfile.TemporaryDirectory() as tmp:
            legacy = Path(tmp) / autostart.LEGACY_SHORTCUT_NAME
            legacy.write_bytes(b"old")
            with patch.object(autostart, "legacy_shortcut_path", return_value=legacy):
                with patch.object(autostart.winreg, "CreateKeyEx", side_effect=fake_create):
                    with patch.object(autostart.winreg, "OpenKey", side_effect=fake_open):
                        with patch.object(autostart.winreg, "SetValueEx", side_effect=fake_set):
                            with patch.object(autostart.winreg, "QueryValueEx", side_effect=fake_query):
                                with patch.object(autostart.winreg, "DeleteValue", side_effect=fake_del):
                                    self.assertFalse(autostart.is_enabled())
                                    self.assertTrue(autostart.set_enabled(True, ROOT))
                                    self.assertTrue(autostart.is_enabled())
                                    self.assertFalse(legacy.exists())
                                    self.assertTrue(autostart.set_enabled(False, ROOT))
                                    self.assertFalse(autostart.is_enabled())


class FakeWindow:
    created = []

    def __init__(self, **kwargs) -> None:
        self.kwargs = kwargs
        self.x = kwargs["x"]
        self.y = kwargs["y"]
        self.width = kwargs["width"]
        self.height = kwargs["height"]
        self.hwnd = 0x1001
        self.paints = []
        self.visible = False
        self.topmost = True
        self.opacity = 100
        self.scale = 100
        self.click_through = False
        self.hotkeys = []
        self.timers = {}
        self.destroyed = False
        self.show_activate = []
        self.moved = []
        self.events = []
        FakeWindow.created.append(self)

    def set_opacity(self, percent) -> None:
        self.opacity = percent

    def set_scale(self, percent, dpi=96):
        self.scale = percent
        eff = int(round(percent * dpi / 96.0))
        self.width = max(1, int(round(render_module.WIDTH * eff / 100.0)))
        self.height = max(1, int(round(render_module.HEIGHT * eff / 100.0)))
        return (self.width, self.height)

    def set_click_through(self, enabled) -> None:
        self.click_through = bool(enabled)

    def register_hotkey(self, hotkey_id, modifiers, vk) -> bool:
        self.hotkeys.append((hotkey_id, modifiers, vk))
        return True

    def post_pack_ready(self) -> None:
        cb = self.kwargs.get("on_pack_ready")
        if cb is not None:
            cb()

    def paint(self, buf) -> None:
        self.paints.append(bytes(buf))
        self.events.append(("paint", self.visible))

    def move_to(self, x, y) -> None:
        self.x, self.y = x, y
        self.moved.append((x, y))

    def set_topmost(self, topmost) -> None:
        self.topmost = topmost

    def show(self, activate=False) -> None:
        self.visible = True
        self.show_activate.append(activate)
        self.events.append("show")

    def hide(self) -> None:
        self.visible = False
        self.events.append("hide")

    def set_timer(self, timer_id, ms) -> None:
        self.timers[timer_id] = ms

    def kill_timer(self, timer_id) -> None:
        self.timers.pop(timer_id, None)

    def destroy(self) -> None:
        self.destroyed = True
        cb = self.kwargs.get("on_destroy")
        if cb is not None:
            cb()


class FakeTray:
    created = []

    def __init__(self, hwnd, icon_path, tip) -> None:
        self.hwnd = hwnd
        self.icon_path = icon_path
        self.tip = tip
        self.tips = [tip]
        self.balloons = []
        self.recreated = 0
        self.removed = False
        FakeTray.created.append(self)

    def recreate(self) -> bool:
        self.recreated += 1
        return True

    def show_balloon(self, title, text) -> None:
        self.balloons.append((title, text))

    def set_tip(self, tip) -> None:
        self.tip = tip
        self.tips.append(tip)

    def remove(self) -> None:
        self.removed = True


class FakeWinMenu:
    instances = []
    next_result = None

    def __init__(self) -> None:
        self.items = []
        self.children = []
        self.destroyed = False
        self.tracked = None
        FakeWinMenu.instances.append(self)

    def add_item(self, cmd_id, label, checked=False, enabled=True) -> None:
        self.items.append(("item", cmd_id, label, checked, enabled))

    def add_separator(self) -> None:
        self.items.append(("sep",))

    def add_submenu(self, label):
        child = FakeWinMenu()
        self.items.append(("sub", label, child))
        self.children.append(child)
        return child

    def track(self, hwnd, x, y):
        self.tracked = (hwnd, x, y)
        return FakeWinMenu.next_result

    def destroy(self) -> None:
        self.destroyed = True


def immediate_load(cache, key, on_done=None):
    """为旧的逐步状态断言模拟立即完成；真实异步、竞态和主线程另测。"""
    cache.get(key)
    return False


class AppFlowTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.config_dir = Path(self._tmp.name)
        self.clock = [10000]
        patches = [
            patch.object(frames_module.FrameCache, "preload_async", immediate_load),
            patch.object(sound_module.SoundPlayer, "play_for_action", return_value=True),
            patch.object(w32, "now_ms", side_effect=lambda: self.clock[0]),
            patch.object(w32, "get_work_area", return_value=WORK),
            patch.object(w32, "get_monitor_work_area", return_value=VIRTUAL),
            patch.object(w32, "get_virtual_screen", return_value=VIRTUAL),
            patch.object(w32, "get_dpi_for_window", return_value=96),
            patch.object(w32, "is_fullscreen_app_active", return_value=False),
            patch.object(w32, "get_idle_input_ms", return_value=0),
            patch.object(w32, "PetWindow", FakeWindow),
            patch.object(w32, "TrayIcon", FakeTray),
            patch.object(w32, "WinMenu", FakeWinMenu),
            patch.object(w32, "cursor_pos", return_value=(300, 400)),
            patch.object(autostart, "is_enabled", return_value=False),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        FakeWindow.created = []
        FakeTray.created = []
        FakeWinMenu.instances = []
        FakeWinMenu.next_result = None
        self.catalog = actions_module.load_catalog(ASSETS)
        self.bubbles = bubbles_module.load_bubbles(ASSETS)
        self.app = app_module.XiaoboApp(
            ROOT,
            config_dir=self.config_dir,
            rng=random.Random(7),
            logger=logging.getLogger("xiaobo-test"),
        )
        self.addCleanup(self.app.on_destroy)
        self.window = self.app.window
        self.tray = FakeTray.created[-1]

    def _expected(self, pack_key, frame_index, bubble_text=None, flip_horizontal=False):
        pack = self.app.cache.get(pack_key)
        strip = self.bubbles.get(bubble_text) if bubble_text else None
        expected = render_module.Composer().compose(
            pack.frame(frame_index),
            strip,
            frame_width=pack.width,
            frame_height=pack.height,
            flip_horizontal=flip_horizontal,
        )

        # 校验旧画面到新动作的三帧过渡，气泡仍须立即更新。
        off = render_module.TOP_BYTES
        if self.app.composer._snapshot is not None:
            weight = (1 + frame_index) / 4 if pack_key not in ("working", "sleep-wake") else 0.25
            expected[off:] = render_module.blend_premul_buffers(
                self.app.composer._snapshot, bytes(expected[off:]), weight)
        return expected

    def test_01_startup_default_visible(self) -> None:
        self.assertEqual(len(FakeWindow.created), 1)
        kw = self.window.kwargs
        self.assertEqual((kw["width"], kw["height"], kw["x"], kw["y"]), (render_module.WIDTH, render_module.HEIGHT, DEFAULT_X, DEFAULT_Y))
        self.assertEqual(kw["title"], "Xiaobo")
        self.assertIn(app_module.TIMER_ANIM, self.window.timers)
        self.assertIn(app_module.TIMER_FULLSCREEN, self.window.timers)
        self.assertTrue(self.window.visible)
        self.assertEqual(self.window.show_activate, [False])
        self.assertTrue(self.window.topmost)
        self.assertEqual(self.tray.tip, texts.TRAY_TIP)
        self.assertTrue(self.tray.icon_path.endswith("xiaobo.ico"))
        self.assertEqual(len(self.window.paints), 1)
        self.assertEqual(self.window.paints[-1], self._expected("idle", 0))
        self.assertEqual(self.window.paints[-1][: render_module.TOP_BYTES], ZERO_TOP)
        self.assertTrue(self.app.controller.is_idle)
        # 启动顺序：先把首帧提交给窗口，再显示窗口（显示时 bitmap 已就绪）
        self.assertEqual(self.window.events, [("paint", False), "show"])

    def test_02_idle_frames_advance(self) -> None:
        pack = self.app.cache.get("idle")
        t0 = self.clock[0]
        self.clock[0] = t0 + pack.durations[0] - 1
        self.app.tick(self.clock[0])
        self.assertEqual(self.app.frame_index, 0)
        self.clock[0] = t0 + pack.durations[0]
        self.app.tick(self.clock[0])
        self.assertEqual(self.app.frame_index, 1)
        self.assertEqual(self.window.paints[-1], self._expected("idle", 1))
        self.clock[0] = t0 + pack.total_ms
        self.app.tick(self.clock[0])
        self.assertEqual(self.app.frame_index, 0)

    def test_03_random_action_flow_and_return_to_idle(self) -> None:
        due = self.app.controller.next_random_at
        self.assertGreaterEqual(due - 10000, 45000)
        self.assertLessEqual(due - 10000, 90000)
        self.app.tick(due - 1)
        self.assertTrue(self.app.controller.is_idle)
        self.assertEqual(self.app.pack.key, "idle")
        paints = len(self.window.paints)
        self.clock[0] = due
        self.app.tick(due)
        action = self.app.controller.current
        self.assertFalse(action.is_idle)
        self.assertEqual(self.app.pack.key, action.key)
        self.assertEqual(self.app.action_bubble, action.bubble)
        self.assertEqual(self.app.frame_index, 0)
        self.assertEqual(self.window.paints[-1], self._expected(action.key, 0, action.bubble))
        self.assertEqual(len(self.window.paints), paints + 1)
        pack = self.app.cache.get(action.key)
        # 动作中间按帧时长推进
        self.clock[0] = due + pack.durations[0]
        self.app.tick(self.clock[0])
        self.assertEqual(self.app.frame_index, 1)
        self.assertEqual(self.window.paints[-1], self._expected(action.key, 1, action.bubble))
        # 播放完最后一帧 → 自动回到端坐并清气泡
        self.clock[0] = due + pack.total_ms - 1
        self.app.tick(self.clock[0])
        self.assertFalse(self.app.controller.is_idle)
        self.assertEqual(self.app.frame_index, pack.count - 1)
        self.clock[0] = due + pack.total_ms
        self.app.tick(self.clock[0])
        if action.key == "sleep-wake":
            self.assertEqual(self.app.controller.current.key, "waking")
            wpack = self.app.cache.get("waking")
            self.clock[0] += wpack.total_ms
            self.app.tick(self.clock[0])
        self.assertTrue(self.app.controller.is_idle)
        self.assertEqual(self.app.pack.key, "idle")
        self.assertEqual(self.app.frame_index, 0)
        self.assertEqual(self.app.action_bubble, "")
        self.assertEqual(self.window.paints[-1], self._expected("idle", 0))
        self.assertEqual(self.window.paints[-1][: render_module.TOP_BYTES], ZERO_TOP)
        self.assertGreaterEqual(self.app.controller.next_random_at - self.clock[0], 8000)

    def test_04_many_random_cycles_cover_ambient_pool_no_repeat(self) -> None:
        ambient = {a.key for a in self.catalog.random_pool}
        seen = {}
        prev = None
        for _ in range(250):
            due = self.app.controller.next_random_at
            self.clock[0] = due
            self.app.tick(due)
            action = self.app.controller.current
            self.assertFalse(action.is_idle)
            self.assertIn(action.key, ambient)
            self.assertNotEqual(action.key, prev)
            seen[action.key] = seen.get(action.key, 0) + 1
            prev = action.key
            allowed_bubbles = texts.ACTION_BUBBLE_VARIANTS.get(action.key, (action.bubble,))
            self.assertIn(self.app.action_bubble, allowed_bubbles)
            self.assertEqual(self.window.paints[-1], self._expected(action.key, 0, self.app.action_bubble))
            pack = self.app.cache.get(action.key)
            end = due + pack.total_ms
            self.clock[0] = end
            self.app.tick(end)
            if action.key == "sleep-wake":
                self.assertEqual(self.app.controller.current.key, "waking")
                wpack = self.app.cache.get("waking")
                end += wpack.total_ms
                self.clock[0] = end
                self.app.tick(end)
            self.assertTrue(self.app.controller.is_idle)
        self.assertEqual(set(seen), ambient)

    def test_05_manual_trigger_every_action(self) -> None:
        for index, action in enumerate(self.catalog):
            now = self.clock[0] + 100
            self.clock[0] = now
            self.app.handle_command(menu_module.action_command_id(index), now)
            self.assertEqual(self.app.controller.current.key, action.key)
            if action.is_idle:
                self.assertTrue(self.app.controller.is_idle)
                self.assertEqual(self.app.action_bubble, "")
                self.assertEqual(self.app.flash_text, texts.FLASH_IDLE)
                self.assertEqual(self.window.paints[-1], self._expected("idle", 0, texts.FLASH_IDLE))
                # 提示气泡 1.6 秒后消失
                self.clock[0] = now + 1600
                self.app.tick(self.clock[0])
                self.assertEqual(self.app.flash_text, "")
                self.assertEqual(self.window.paints[-1][: render_module.TOP_BYTES], ZERO_TOP)
            else:
                self.assertFalse(self.app.controller.is_idle)
                self.assertEqual(self.app.pack.key, action.key)
                allowed_bubbles = texts.ACTION_BUBBLE_VARIANTS.get(action.key, (action.bubble,))
                self.assertIn(self.app.action_bubble, allowed_bubbles)
                self.assertEqual(self.app.flash_text, "")
                self.assertEqual(self.app.frame_index, 0)
                self.assertEqual(
                    self.window.paints[-1],
                    self._expected(
                        action.key,
                        0,
                        self.app.action_bubble,
                        flip_horizontal=self.app._flip_horizontal,
                    ),
                )
                # 动作结束自动回端坐（打盹/蜷睡衔接醒来，被拎起衔接落地，散步走到目标点结束）
                pack = self.app.cache.get(action.key)
                if action.key == actions_module.WALK_KEY and self.app._strolling:
                    t = now
                    for _ in range(200):
                        t += pack.durations[0]
                        self.clock[0] = t
                        self.app.tick(t)
                        if not self.app._strolling:
                            break
                else:
                    self.clock[0] = now + pack.total_ms
                    self.app.tick(self.clock[0])
                chain_expected = {
                    "sleep-wake": "waking",
                    "curl-sleep": "waking",
                    "picked-up": "landed",
                }.get(action.key)
                if chain_expected and self.catalog.has(chain_expected):
                    self.assertEqual(self.app.controller.current.key, chain_expected)
                    cpack = self.app.cache.get(chain_expected)
                    self.clock[0] += cpack.total_ms
                    self.app.tick(self.clock[0])
                self.assertTrue(self.app.controller.is_idle)
                self.assertEqual(self.app.action_bubble, "")

    def test_06_click_plays_different_random(self) -> None:
        self.app.handle_command(menu_module.action_command_id(1), self.clock[0])  # meow
        self.assertEqual(self.app.controller.current.key, "meow")
        self.clock[0] += 200
        self.app.on_click()
        first = self.app.controller.current.key
        self.assertNotEqual(first, "meow")
        self.assertNotEqual(first, "idle")
        self.assertIn(first, actions_module.AMBIENT_KEYS)
        self.app.on_click()
        second = self.app.controller.current.key
        self.assertNotEqual(second, first)
        self.assertIn(second, actions_module.AMBIENT_KEYS)
        self.assertFalse(self.app.controller.is_idle)

    def test_07_drag_persists_position_and_clamps(self) -> None:
        self.app.on_drag_move(900, 500)
        self.assertEqual((self.window.x, self.window.y), (900, 500))
        self.app.on_drag_end(900, 500)
        saved = json.loads((self.config_dir / "config.json").read_text(encoding="utf-8"))
        self.assertEqual((saved["x"], saved["y"], saved["always_on_top"]), (900, 500, True))
        self.app.on_drag_move(-500, 5000)
        self.assertEqual((self.window.x, self.window.y), (MIN_CLAMP_X, 804))

    def test_08_reset_topmost_about(self) -> None:
        now = self.clock[0]
        self.app.on_drag_move(900, 500)
        self.app.on_drag_end(900, 500)
        self.app.handle_command(menu_module.CMD_RESET, now)
        self.assertEqual((self.window.x, self.window.y), (DEFAULT_X, DEFAULT_Y))
        self.assertEqual(self.app.flash_text, texts.FLASH_RESET)
        self.assertEqual(
            self.window.paints[-1][: render_module.TOP_BYTES],
            self._expected("idle", 0, texts.FLASH_RESET)[: render_module.TOP_BYTES],
        )
        saved = json.loads((self.config_dir / "config.json").read_text(encoding="utf-8"))
        self.assertEqual((saved["x"], saved["y"]), (DEFAULT_X, DEFAULT_Y))

        self.app.handle_command(menu_module.CMD_TOPMOST, now)
        self.assertFalse(self.window.topmost)
        self.assertEqual(self.app.flash_text, texts.FLASH_TOPMOST_OFF)
        saved = json.loads((self.config_dir / "config.json").read_text(encoding="utf-8"))
        self.assertFalse(saved["always_on_top"])
        self.app.handle_command(menu_module.CMD_TOPMOST, now)
        self.assertTrue(self.window.topmost)
        self.assertEqual(self.app.flash_text, texts.FLASH_TOPMOST_ON)

        self.app.handle_command(menu_module.CMD_ABOUT, now)
        self.assertEqual(self.app.flash_text, texts.FLASH_ABOUT)
        self.clock[0] = now + 3200
        self.app.tick(self.clock[0])
        self.assertEqual(self.app.flash_text, "")

    def test_09_autostart_toggle(self) -> None:
        now = self.clock[0]
        with patch.object(autostart, "set_enabled", MagicMock(return_value=True)) as setter:
            with patch.object(autostart, "is_enabled", return_value=False):
                self.app.handle_command(menu_module.CMD_AUTOSTART, now)
            setter.assert_called_once_with(True, ROOT)
            self.assertEqual(self.app.flash_text, texts.FLASH_AUTOSTART_ON)
            with patch.object(autostart, "is_enabled", return_value=True):
                self.app.handle_command(menu_module.CMD_AUTOSTART, now)
            setter.assert_called_with(False, ROOT)
            self.assertEqual(self.app.flash_text, texts.FLASH_AUTOSTART_OFF)
        with patch.object(autostart, "set_enabled", MagicMock(return_value=False)):
            self.app.handle_command(menu_module.CMD_AUTOSTART, now)
        self.assertEqual(self.app.flash_text, texts.FLASH_AUTOSTART_FAIL)

    def test_10_hide_and_show_via_tray(self) -> None:
        now = self.clock[0]
        self.app.handle_command(menu_module.action_command_id(2), now)  # 招手
        self.assertFalse(self.app.controller.is_idle)
        self.app.handle_command(menu_module.CMD_HIDE, now)
        self.assertFalse(self.app.visible)
        self.assertFalse(self.window.visible)
        self.assertEqual(self.tray.tip, texts.TRAY_TIP_HIDDEN)
        self.assertTrue(self.app.controller.is_idle)
        self.assertEqual(self.app.action_bubble, "")
        paints = len(self.window.paints)
        self.clock[0] = now + 20000
        self.app.tick(self.clock[0])
        self.assertEqual(len(self.window.paints), paints)  # 隐藏期间不绘制、不触发随机动作
        self.assertTrue(self.app.controller.is_idle)

        self.app.on_tray_click()
        self.assertTrue(self.app.visible)
        self.assertTrue(self.window.visible)
        self.assertEqual(self.tray.tip, texts.TRAY_TIP)
        self.assertEqual(self.window.paints[-1], self._expected("idle", 0))
        self.assertGreaterEqual(self.app.controller.next_random_at - self.clock[0], 8000)
        # 重新显示同样是「先画首帧再显示」，不会闪出隐藏前的旧画面
        last_show = len(self.window.events) - 1 - self.window.events[::-1].index("show")
        self.assertEqual(self.window.events[last_show - 1], ("paint", False))

    def test_11_trigger_while_hidden_reopens_window(self) -> None:
        now = self.clock[0]
        self.app.handle_command(menu_module.CMD_HIDE, now)
        self.assertFalse(self.app.visible)
        now2 = now + 500
        self.clock[0] = now2
        self.app.handle_command(menu_module.action_command_id(10), now2)  # 打盹（index 10 = num 11）
        self.assertTrue(self.app.visible)
        self.assertTrue(self.window.visible)
        self.assertEqual(self.tray.tip, texts.TRAY_TIP)
        self.assertEqual(self.app.controller.current.key, self.catalog.actions[10].key)
        self.assertEqual(self.app.action_bubble, self.catalog.actions[10].bubble)

    def _last_root_menu(self):
        roots = [m for m in FakeWinMenu.instances if m.tracked is not None]
        self.assertTrue(roots, "应弹出过菜单")
        return roots[-1]

    def test_12_right_click_menu_and_dispatch(self) -> None:
        FakeWinMenu.next_result = menu_module.action_command_id(self.catalog.index_of("head-tilt"))
        self.app.on_right_click()
        menu = self._last_root_menu()
        self.assertTrue(menu.destroyed)
        self.assertEqual(menu.tracked, (self.window.hwnd, 300, 400))
        # 顶层菜单：随机 / 安静模式子菜单 / 手动子菜单 / ...
        kinds = [it[0] for it in menu.items]
        self.assertEqual(kinds[0], "item")
        subs = [it for it in menu.items if it[0] == "sub"]
        self.assertEqual([it[1] for it in subs], ["安静模式", "手动触发动作（%d）" % len(self.catalog), "外观与防打扰"])
        group_subs = [it for it in subs[1][2].items if it[0] == "sub"]
        self.assertEqual(len(group_subs), len(self.catalog.menu_groups))
        total_actions = sum(len([x for x in g[2].items if x[0] == "item"]) for g in group_subs)
        self.assertEqual(total_actions, len(self.catalog))
        self.assertEqual(self.app.controller.current.key, "head-tilt")
        self.assertEqual(self.app.action_bubble, self.catalog.get("head-tilt").bubble)

    def test_13_tray_menu_and_toggle(self) -> None:
        FakeWinMenu.next_result = menu_module.CMD_TOGGLE
        self.app.on_tray_menu()
        menu = self._last_root_menu()
        flat = [it for it in menu.items if it[0] == "item"]
        self.assertEqual(flat[0][1], menu_module.CMD_TOGGLE)
        self.assertIn("隐藏小波", flat[0][2])
        self.assertFalse(self.app.visible)
        FakeWinMenu.next_result = menu_module.CMD_TOGGLE
        self.app.on_tray_menu()
        self.assertIn("显示小波", [it for it in self._last_root_menu().items if it[0] == "item"][0][2])
        self.assertTrue(self.app.visible)
        # 取消菜单（返回 None）不产生任何操作
        paints = len(self.window.paints)
        FakeWinMenu.next_result = None
        self.app.on_right_click()
        self.assertEqual(len(self.window.paints), paints)

    def test_14_exit_removes_tray_and_destroys_window(self) -> None:
        self.app.handle_command(menu_module.CMD_EXIT, self.clock[0])
        self.assertTrue(self.window.destroyed)
        self.assertTrue(self.tray.removed)
        self.assertIsNone(self.app.tray)

    def test_15_saved_config_restored_on_start(self) -> None:
        self.config_dir.joinpath("config.json").write_text(
            json.dumps({"x": 220, "y": 160, "always_on_top": False}), encoding="utf-8"
        )
        app2 = app_module.XiaoboApp(
            ROOT, config_dir=self.config_dir, rng=random.Random(8), logger=logging.getLogger("xiaobo-test")
        )
        w2 = app2.window
        self.assertEqual((w2.x, w2.y), (220, 160))
        self.assertFalse(w2.topmost)
        self.assertEqual(len(FakeWindow.created), 2)
        self.assertEqual(w2.paints[0], _compose(app2.cache.get("idle").frame(0)))
        self.assertEqual(FakeTray.created[-1].tip, texts.TRAY_TIP)

    def test_16_state_stays_consistent_while_pack_loads(self) -> None:
        # 手动切到一个尚未缓存的帧包时，加载期间状态机与画面必须仍是上一个动作
        app = self.app
        original_get = app.cache.get
        target = "chase-tail"
        seen = {}

        def slow_get(key):
            if key == target:
                seen["key"] = app.controller.current.key
                seen["pack"] = app.pack.key
                seen["index"] = app.frame_index
            return original_get(key)

        with patch.object(app.cache, "get", side_effect=slow_get):
            index = app.catalog.index_of(target)
            app.handle_command(menu_module.action_command_id(index), self.clock[0] + 100)
        self.assertEqual(seen["key"], "idle")
        self.assertEqual(seen["pack"], "idle")
        self.assertEqual(seen["index"], 0)
        self.assertEqual(app.controller.current.key, target)
        self.assertEqual(app.pack.key, target)
        self.assertEqual(app.frame_index, 0)
        self.assertEqual(app.action_bubble, app.catalog.get(target).bubble)
        self.assertEqual(
            self.window.paints[-1],
            self._expected(target, 0, app.catalog.get(target).bubble),
        )

    def test_17_random_tick_stays_consistent_while_pack_loads(self) -> None:
        # 待机到点自动随机时，加载新帧包期间状态与画面也必须仍是端坐
        app = self.app
        target = "airplane-ears"
        original_get = app.cache.get
        seen = {}
        paints_before = len(self.window.paints)

        def slow_get(key):
            if key == target:
                seen["key"] = app.controller.current.key
                seen["pack"] = app.pack.key
                seen["paints"] = len(self.window.paints)
            return original_get(key)

        due = app.controller.next_random_at
        self.clock[0] = due
        with patch.object(app.controller, "pick_random", return_value=app.catalog.get(target)):
            with patch.object(app.cache, "get", side_effect=slow_get):
                app.tick(due)
        self.assertEqual(seen, {"key": "idle", "pack": "idle", "paints": paints_before})
        self.assertEqual(app.controller.current.key, target)
        self.assertEqual(app.pack.key, target)
        self.assertEqual(app.frame_index, 0)
        self.assertEqual(
            self.window.paints[-1],
            self._expected(target, 0, app.catalog.get(target).bubble),
        )
        self.assertEqual(len(self.window.paints), paints_before + 1)

    def test_18_click_random_stays_consistent_while_pack_loads(self) -> None:
        # 左键随机切到未缓存动作时，加载期间保持上一个动作，加载完只绘制一次
        app = self.app
        app.trigger("meow", self.clock[0] + 100)
        self.assertEqual(app.controller.current.key, "meow")
        target = "loaf-rest"
        original_get = app.cache.get
        seen = {}
        paints_before = len(self.window.paints)
        self.clock[0] += 500

        def slow_get(key):
            if key == target:
                seen["key"] = app.controller.current.key
                seen["pack"] = app.pack.key
                seen["paints"] = len(self.window.paints)
            return original_get(key)

        with patch.object(app.controller, "pick_random", return_value=app.catalog.get(target)):
            with patch.object(app.cache, "get", side_effect=slow_get):
                app.on_click()
        self.assertEqual(seen, {"key": "meow", "pack": "meow", "paints": paints_before})
        self.assertEqual(app.controller.current.key, target)
        self.assertEqual(app.pack.key, target)
        self.assertEqual(
            self.window.paints[-1],
            self._expected(target, 0, app.catalog.get(target).bubble),
        )
        self.assertEqual(len(self.window.paints), paints_before + 1)

    def test_19_quiet_mode_sustains_chosen_action_until_disabled_and_not_persisted(self) -> None:
        now = self.clock[0]
        qi = {k: i for i, (k, _label, _loop_range) in enumerate(self.catalog.quiet_actions)}
        # 选择「忙一会儿」：一直循环在稳定帧段里，不回到端坐、不自动随机
        self.app.handle_command(menu_module.quiet_command_id(qi["working"]), now)
        self.assertTrue(self.app.quiet_mode)
        self.assertEqual(self.app.quiet_key, "working")
        self.assertEqual(self.app.controller.current.key, "working")
        self.assertTrue(self.app.controller.is_looping)
        self.assertFalse(self.app.controller.is_idle)
        self.assertEqual(self.app.pack.key, "working")
        self.assertEqual(self.app.action_bubble, "")
        self.assertEqual(self.app.flash_text, texts.FLASH_QUIET_ON)
        start, end = actions_module.QUIET_LOOP_RANGES["working"]
        # 切入安静模式直接画循环起点帧，绝不闪第 0 帧
        self.assertEqual(self.app.frame_index, start)
        self.assertEqual(self.window.paints[-1], self._expected("working", start, texts.FLASH_QUIET_ON))
        pack = self.app.cache.get("working")
        t = now + pack.total_ms + 600000
        self.clock[0] = t
        self.app.tick(t)
        self.assertTrue(self.app.quiet_mode)
        self.assertEqual(self.app.controller.current.key, "working")
        self.assertTrue(self.app.controller.is_looping)
        self.assertEqual(self.app.pack.key, "working")
        self.assertGreaterEqual(self.app.frame_index, start)
        self.assertLessEqual(self.app.frame_index, end)
        self.assertEqual(self.app.action_bubble, "")
        self.assertEqual(self.app.flash_text, "")
        self.assertEqual(self.window.paints[-1], self._expected("working", self.app.frame_index))
        # 手动动作仍能播一次，播完回到「忙一会儿」循环起点继续安静
        self.clock[0] = t + 100
        self.app.handle_command(menu_module.action_command_id(self.catalog.index_of("reach-paw")), self.clock[0])
        self.assertEqual(self.app.controller.current.key, "reach-paw")
        self.assertFalse(self.app.controller.is_looping)
        self.assertEqual(self.app.action_bubble, self.catalog.get("reach-paw").bubble)
        one = self.app.cache.get("reach-paw")
        end_t = self.clock[0] + one.total_ms
        self.clock[0] = end_t
        self.app.tick(end_t)
        self.assertEqual(self.app.controller.current.key, "working")
        self.assertTrue(self.app.controller.is_looping)
        self.assertEqual(self.app.pack.key, "working")
        self.assertEqual(self.app.frame_index, start)
        self.assertEqual(self.app.action_bubble, "")
        # 切换到「打盹」：直接画第 55 帧；flash 过期后停用动画定时器（0 CPU 唤醒）
        switch = end_t + 100
        self.clock[0] = switch
        self.app.handle_command(menu_module.quiet_command_id(qi["sleep-wake"]), switch)
        self.assertEqual(self.app.quiet_key, "sleep-wake")
        self.assertEqual(self.app.pack.key, "sleep-wake")
        s2, e2 = actions_module.QUIET_LOOP_RANGES["sleep-wake"]
        self.assertEqual(self.app.frame_index, s2)
        self.assertEqual(self.window.paints[-1], self._expected("sleep-wake", s2, texts.FLASH_QUIET_ON))
        sleep_pack = self.app.cache.get("sleep-wake")
        t2 = switch + sleep_pack.total_ms * 2 + 100000
        self.clock[0] = t2
        self.app.tick(t2)
        self.assertEqual(self.app.controller.current.key, "sleep-wake")
        self.assertTrue(self.app.controller.is_looping)
        self.assertEqual(self.app.frame_index, s2)
        self.assertNotIn(app_module.TIMER_ANIM, self.window.timers)
        # 隐藏时停止全部定时器，再显示仍回到安静模式第 55 帧
        self.clock[0] = t2 + 10
        self.app.hide(self.clock[0])
        self.assertEqual(self.window.timers, {})
        self.clock[0] += 1000
        self.app.show(self.clock[0])
        self.assertTrue(self.app.quiet_mode)
        self.assertEqual(self.app.quiet_key, "sleep-wake")
        self.assertEqual(self.app.frame_index, s2)
        # 安静模式持久化：重启后保持 sleep-wake
        app_persisted = app_module.XiaoboApp(
            ROOT, config_dir=self.config_dir, rng=random.Random(9), logger=logging.getLogger("xiaobo-test")
        )
        self.assertTrue(app_persisted.quiet_mode)
        self.assertEqual(app_persisted.quiet_key, "sleep-wake")
        self.assertEqual(app_persisted.frame_index, s2)
        # 关闭安静模式：提示并恢复 45～90 秒随机
        self.app.handle_command(menu_module.CMD_QUIET_OFF, self.clock[0])
        self.assertFalse(self.app.quiet_mode)
        self.assertEqual(self.app.quiet_key, "")
        self.assertEqual(self.app.flash_text, texts.FLASH_QUIET_OFF)
        self.assertTrue(self.app.controller.is_idle)
        self.assertEqual(self.app.controller.current.key, "idle")
        self.assertEqual(self.app.pack.key, "idle")
        self.assertEqual(self.app.frame_index, 0)
        self.assertEqual(self.window.paints[-1], self._expected("idle", 0, texts.FLASH_QUIET_OFF))
        due = self.app.controller.next_random_at
        self.assertGreaterEqual(due - self.clock[0], 45000)
        self.assertLessEqual(due - self.clock[0], 90000)
        self.clock[0] = due
        self.app.tick(due)
        self.assertFalse(self.app.controller.is_idle)
        self.assertIn(self.app.controller.current.key, actions_module.AMBIENT_KEYS)

    def test_20_anti_disturb_features_and_resilience(self) -> None:
        # 透明度、缩放、鼠标穿透、全屏自动隐藏、托盘自愈、锁屏暂停、损坏动作隔离
        self.app.handle_command(menu_module.CMD_OPACITY_75, self.clock[0])
        self.assertEqual(self.window.opacity, 75)
        self.app.handle_command(menu_module.CMD_SCALE_75, self.clock[0])
        self.assertEqual(self.window.scale, 75)
        self.app.handle_command(menu_module.CMD_CLICK_THROUGH, self.clock[0])
        self.assertTrue(self.window.click_through)
        self.assertEqual(self.tray.tip, texts.TRAY_TIP_LOCKED)
        # 全屏自动退避与恢复
        with patch.object(w32, "is_fullscreen_app_active", return_value=True):
            self.app.on_timer(app_module.TIMER_FULLSCREEN)
        self.assertFalse(self.window.visible)
        self.assertNotIn(app_module.TIMER_ANIM, self.window.timers)
        with patch.object(w32, "is_fullscreen_app_active", return_value=False):
            self.app.on_timer(app_module.TIMER_FULLSCREEN)
        self.assertTrue(self.window.visible)
        # 锁屏停表、解锁恢复
        self.app.on_session_lock(True)
        self.assertNotIn(app_module.TIMER_ANIM, self.window.timers)
        self.app.on_session_lock(False)
        self.assertIn(app_module.TIMER_ANIM, self.window.timers)
        # Explorer 重启托盘自愈
        self.app.on_taskbar_created()
        self.assertEqual(self.tray.recreated, 1)
        # 全局老板键显隐
        self.app.on_hotkey(w32.HOTKEY_TOGGLE_ID)
        self.assertFalse(self.app.visible)
        self.app.on_hotkey(w32.HOTKEY_TOGGLE_ID)
        self.assertTrue(self.app.visible)

    def test_21_drag_loops_picked_up_and_lands_on_release(self) -> None:
        t0 = self.clock[0]
        self.app.on_drag_start()
        self.assertEqual(self.app.controller.current.key, "picked-up")
        # 长按拖拽超过 6 秒（远大于 4.032s），仍保持悬空循环绝不回端坐
        self.clock[0] = t0 + 6500
        self.app.tick(self.clock[0])
        self.assertEqual(self.app.controller.current.key, "picked-up")
        self.assertGreaterEqual(self.app.frame_index, app_module.DRAG_LOOP_RANGE[0])
        self.assertLessEqual(self.app.frame_index, app_module.DRAG_LOOP_RANGE[1])
        # 松手瞬间切换到 landed
        self.app.on_drag_end(600, 400)
        self.assertEqual(self.app.controller.current.key, "landed")

    def test_22_settings_batch_apply_sound_and_dpi(self) -> None:
        self.app.apply_settings(
            {
                "opacity": 50,
                "scale": 125,
                "frequency": "quiet",
                "reminder_minutes": 45,
                "quiet_key": "",
                "show_bubbles": False,
                "sound_enabled": True,
                "night_mode_auto": False,
                "always_on_top": False,
                "auto_hide_fullscreen": False,
                "click_through": True,
            },
            now=self.clock[0],
        )
        self.assertEqual(self.app.opacity, 50)
        self.assertEqual(self.app.scale, 125)
        self.assertEqual(self.app.frequency, "quiet")
        self.assertEqual(self.app.reminder_minutes, 45)
        self.assertFalse(self.app.show_bubbles)
        self.assertTrue(self.app.sound_enabled)
        self.assertFalse(self.app.night_mode_auto)
        self.assertFalse(self.app.always_on_top)
        self.assertTrue(self.app.click_through)
        # 跨屏 DPI 变更自动重算窗口物理宽高
        self.app.on_dpi_change(144)
        self.assertEqual(self.app.dpi, 144)
        self.assertGreater(self.window.width, render_module.WIDTH)

    def test_23_click_through_hotkey_and_idle_preheat(self) -> None:
        # 启动时同时注册 Ctrl+Alt+X 与 Ctrl+Alt+L 热键
        hk_ids = [item[0] for item in self.window.hotkeys]
        self.assertIn(w32.HOTKEY_TOGGLE_ID, hk_ids)
        self.assertIn(w32.HOTKEY_CLICK_THROUGH_ID, hk_ids)
        self.assertFalse(self.app.click_through)
        self.app.on_hotkey(w32.HOTKEY_CLICK_THROUGH_ID)
        self.assertTrue(self.app.click_through)
        self.assertTrue(self.window.click_through)
        self.app.on_hotkey(w32.HOTKEY_CLICK_THROUGH_ID)
        self.assertFalse(self.app.click_through)
        self.assertFalse(self.window.click_through)

        # 待机提前 3 秒自动锁定 planned_next_key 并触发后台预热
        due = self.app.controller.next_random_at
        self.clock[0] = due - 2000
        with patch.object(self.app.cache, "preload_async", return_value=True) as preload:
            self.app.tick(self.clock[0])
            self.assertIsNotNone(self.app.controller.planned_next_key)
            preload.assert_called_once_with(self.app.controller.planned_next_key)

    def test_24_activity_companion_afk_sleep_and_wake(self) -> None:
        # 离开超过 5 分钟自动进入蜷睡省电模式并停用动画定时器
        with patch.object(w32, "get_idle_input_ms", return_value=app_module.AFK_SLEEP_MS + 1000):
            self.app.on_timer(app_module.TIMER_FULLSCREEN)
        self.assertTrue(self.app._afk_sleeping)
        self.assertIn(self.app.controller.current.key, ("curl-sleep", "sleep-wake"))
        self.assertNotIn(app_module.TIMER_ANIM, self.window.timers)

        # 用户回到电脑前移动鼠标/按键 -> 自动唤醒并衔接 waking
        self.clock[0] += 5000
        with patch.object(w32, "get_idle_input_ms", return_value=200):
            self.app.on_timer(app_module.TIMER_FULLSCREEN)
        self.assertFalse(self.app._afk_sleeping)
        self.assertEqual(self.app.controller.current.key, "waking")
        self.assertIn(app_module.TIMER_ANIM, self.window.timers)

    def test_25_taskbar_bottom_snap_and_horizontal_flip(self) -> None:
        # 拖拽松手在任务栏底边 24px 内自动吸附
        snap_y = VIRTUAL[1] + VIRTUAL[3] - self.window.height
        self.app.on_drag_end(800, snap_y - 12)
        self.assertEqual(self.app.y, snap_y)
        self.assertEqual(self.window.y, snap_y)
        # 超过 24px 不强行吸附
        self.app.on_drag_end(800, snap_y - 60)
        self.assertEqual(self.app.y, snap_y - 60)

        # 水平镜像渲染正确性校验（2x1 像素：[A, B] -> [B, A]）
        px_a = bytes([10, 20, 30, 255])
        px_b = bytes([40, 50, 60, 255])
        flipped = render_module.flip_bgra_horizontal(px_a + px_b, 2, 1)
        self.assertEqual(flipped, px_b + px_a)

    def test_26_companion_and_stroll_toggles_persist(self) -> None:
        self.assertTrue(self.app.activity_companion)
        self.assertTrue(self.app.auto_stroll)
        self.app.handle_command(menu_module.CMD_ACTIVITY_COMPANION, self.clock[0])
        self.app.handle_command(menu_module.CMD_AUTO_STROLL, self.clock[0])
        self.assertFalse(self.app.activity_companion)
        self.assertFalse(self.app.auto_stroll)
        saved = json.loads((self.config_dir / "config.json").read_text(encoding="utf-8"))
        self.assertFalse(saved["activity_companion"])
        self.assertFalse(saved["auto_stroll"])

    def test_27_walk_stroll_moves_window_and_stops(self) -> None:
        self.assertTrue(self.catalog.has("walk"))
        start_x = self.app.x
        t0 = self.clock[0]
        self.app.trigger("walk", t0, manual=True)
        self.assertTrue(self.app._strolling)
        self.assertEqual(self.app._flip_horizontal, self.app._stroll_dir < 0)
        # 推进动画帧直到走完目标距离并自动回到 idle
        pack = self.app.cache.get("walk")
        t = t0
        moved = False
        for _ in range(200):
            t += pack.durations[0]
            self.clock[0] = t
            self.app.tick(t)
            if self.app.x != start_x:
                moved = True
            if not self.app._strolling:
                break
        self.assertTrue(moved)
        self.assertFalse(self.app._strolling)
        self.assertFalse(self.app._flip_horizontal)
        self.assertTrue(self.app.controller.is_idle)


if __name__ == "__main__":
    unittest.main(verbosity=2)
