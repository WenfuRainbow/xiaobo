"""小波桌宠主程序：把动作状态机、异步帧缓存、分层窗口、系统托盘与防打扰策略串起来。"""

from __future__ import annotations

from datetime import datetime
import logging
import logging.handlers
import random
from pathlib import Path
from typing import Any, Dict, Optional

from . import actions as actions_module
from . import autostart
from . import bubbles as bubbles_module
from . import config as config_module
from . import menu as menu_model
from . import settings_ui
from . import sound as sound_module
from . import win32 as w32
from .actions import load_catalog
from .bubbles import load_bubbles
from .controller import Controller
from .frames import FrameCache
from .render import Composer, HEIGHT, WIDTH
from .texts import (
    BALLOON_CLICK_THROUGH_ON,
    BALLOON_FIRST_HIDE,
    BALLOON_FIRST_RUN,
    BALLOON_TITLE,
    FLASH_ABOUT,
    FLASH_AUTOSTART_FAIL,
    FLASH_AUTOSTART_OFF,
    FLASH_AUTOSTART_ON,
    FLASH_IDLE,
    FLASH_QUIET_OFF,
    FLASH_QUIET_ON,
    FLASH_RESET,
    FLASH_TOPMOST_OFF,
    FLASH_TOPMOST_ON,
    TRAY_TIP,
    TRAY_TIP_HIDDEN,
    TRAY_TIP_LOCKED,
)

TIMER_ANIM = 1
TIMER_FULLSCREEN = 2
FULLSCREEN_POLL_MS = 1500
DRAG_LOOP_RANGE = (30, 85)
CROSSFADE_FRAMES = 3
PREHEAT_LEAD_MS = 3000
AFK_SLEEP_MS = 300_000
ACTIVE_WORK_MS = 180_000
TASKBAR_SNAP_PX = 24
STROLL_SPEED_PX = 3


class XiaoboApp:
    """独立的桌面宠物应用（低功耗事件驱动、不抢焦点、全屏退避、偏好持久化）。"""

    def __init__(
        self,
        app_dir: Path,
        config_dir: Optional[Path] = None,
        rng: Optional[random.Random] = None,
        logger: Optional[logging.Logger] = None,
    ) -> None:
        self.app_dir = Path(app_dir)
        assets = self.app_dir / "assets"
        self.log = logger or logging.getLogger("xiaobo")
        self.catalog = load_catalog(assets)
        self.cache = FrameCache(self.catalog, assets, max_items=4)
        self.bubbles = load_bubbles(assets)
        self.composer = Composer()

        self.work_area = w32.get_work_area()
        self.virtual = w32.get_virtual_screen()
        self.config_dir = Path(config_dir) if config_dir else config_module.default_config_dir()
        self.config_file = self.config_dir / "config.json"
        state = config_module.load_state(self.config_file, self.work_area, self.virtual)

        self.always_on_top = bool(state["always_on_top"])
        self.x = int(state["x"])
        self.y = int(state["y"])
        self.opacity = int(state["opacity"])
        self.scale = int(state["scale"])
        self.frequency = str(state["frequency"])
        self.show_bubbles = bool(state["show_bubbles"])
        self.click_through = bool(state["click_through"])
        self.auto_hide_fullscreen = bool(state["auto_hide_fullscreen"])
        self.reminder_minutes = int(state["reminder_minutes"])
        self.sound_enabled = bool(state["sound_enabled"])
        self.night_mode_auto = bool(state["night_mode_auto"])
        self.activity_companion = bool(state["activity_companion"])
        self.auto_stroll = bool(state["auto_stroll"])
        self.first_run_done = bool(state["first_run_done"])
        self.hide_tip_shown = bool(state["hide_tip_shown"])
        self.dpi = 96
        self.sound = sound_module.SoundPlayer(enabled=self.sound_enabled)
        self._settings_dlg: Optional[settings_ui.SettingsDialog] = None

        self.controller = Controller(
            self.catalog,
            rng=rng,
            frequency=self.frequency,
            reminder_minutes=self.reminder_minutes,
        )

        self.visible = True
        self._auto_hidden_fullscreen = False
        self._session_locked = False
        self._dragging = False
        self._afk_sleeping = False
        self._active_since_ms: Optional[int] = None
        self._strolling = False
        self._stroll_dir = 1
        self._stroll_target_x = self.x
        self._flip_horizontal = False
        self._pending_key: Optional[str] = None
        self._pending_manual = False

        now = self.now()
        saved_quiet = str(state.get("quiet_key", ""))
        if saved_quiet and saved_quiet in actions_module.QUIET_LOOP_RANGES:
            try:
                self.pack = self.cache.get(saved_quiet)
                self.controller.set_quiet(True, now, saved_quiet)
                self.frame_index = self.controller.quiet_loop_range[0]
            except Exception as exc:  # noqa: BLE001
                self.log.warning("恢复安静模式动作失败，回退端坐：%s", exc)
                self.pack = self.cache.get("idle")
                self.controller.start(now)
                self.frame_index = 0
        else:
            self.pack = self.cache.get("idle")
            self.controller.start(now)
            self.frame_index = 0

        self.frame_started_at = now
        self.action_bubble = ""
        self.flash_text = ""
        self.flash_until = 0
        self.tray = None

        icon_path = str(assets / "xiaobo.ico")
        self.window = w32.PetWindow(
            title="Xiaobo",
            width=WIDTH,
            height=HEIGHT,
            x=self.x,
            y=self.y,
            icon_path=icon_path,
            on_click=self.on_click,
            on_drag_start=self.on_drag_start,
            on_drag_move=self.on_drag_move,
            on_drag_end=self.on_drag_end,
            on_timer=self.on_timer,
            on_right_click=self.on_right_click,
            on_tray_click=self.on_tray_click,
            on_tray_menu=self.on_tray_menu,
            on_hover=self.on_hover,
            on_hotkey=self.on_hotkey,
            on_display_change=self.on_display_change,
            on_dpi_change=self.on_dpi_change,
            on_taskbar_created=self.on_taskbar_created,
            on_session_lock=self.on_session_lock,
            on_pack_ready=self.on_pack_ready,
            on_destroy=self.on_destroy,
            on_error=self.on_error,
        )
        self.dpi = w32.get_dpi_for_window(self.window.hwnd)
        self.window.set_opacity(self.opacity)
        new_w, new_h = self.window.set_scale(self.scale, dpi=self.dpi)
        # 高分屏（150%/200% DPI）下首次启动或位置跑出屏幕时，按实际缩放后窗口宽高重新定位
        if not self.config_file.exists() or not config_module.position_visible(
            self.x, self.y, self.virtual, width=new_w, height=new_h
        ):
            self.x, self.y = config_module.default_position(self.work_area, width=new_w, height=new_h)
            self.window.move_to(self.x, self.y)
        else:
            mon = w32.get_monitor_work_area(self.x + new_w // 2, self.y + new_h // 2)
            cx, cy = config_module.clamp_position(self.x, self.y, mon, width=new_w, height=new_h)
            if (cx, cy) != (self.x, self.y):
                self.x, self.y = cx, cy
                self.window.move_to(cx, cy)
        self.window.set_topmost(self.always_on_top)
        if self.click_through:
            self.window.set_click_through(True)
        if not self.window.register_hotkey(
            w32.HOTKEY_TOGGLE_ID, w32.MOD_CONTROL | w32.MOD_ALT | w32.MOD_NOREPEAT, w32.VK_X
        ):
            self.log.info("全局热键 Ctrl+Alt+X 注册失败（可能被其他程序占用）")
        if not self.window.register_hotkey(
            w32.HOTKEY_CLICK_THROUGH_ID, w32.MOD_CONTROL | w32.MOD_ALT | w32.MOD_NOREPEAT, w32.VK_L
        ):
            self.log.info("全局热键 Ctrl+Alt+L 注册失败（可能被其他程序占用）")

        try:
            self.tray = w32.TrayIcon(self.window.hwnd, icon_path, self._tray_tip())
        except Exception as exc:  # noqa: BLE001 - 托盘不可用时桌宠仍可运行
            self.tray = None
            self.log.warning("托盘图标创建失败：%s", exc)

        self._paint(now)
        self.window.show(activate=False)
        self._reschedule_timers(now)

        if not self.first_run_done:
            self.first_run_done = True
            self._save_config()
            if self.tray is not None:
                self.tray.show_balloon(BALLOON_TITLE, BALLOON_FIRST_RUN)

    # ---- 状态属性与工具 ----

    @property
    def quiet_mode(self) -> bool:
        return self.controller.quiet_mode

    @property
    def quiet_key(self) -> str:
        return self.controller.quiet_key if self.controller.quiet_mode else ""

    def _tray_tip(self) -> str:
        if not self.visible:
            return TRAY_TIP_HIDDEN
        if self.click_through:
            return TRAY_TIP_LOCKED
        return TRAY_TIP

    def _update_tray_tip(self) -> None:
        if self.tray is not None:
            self.tray.set_tip(self._tray_tip())

    def _is_rendering_active(self) -> bool:
        return self.visible and not self._auto_hidden_fullscreen and not self._session_locked

    def now(self) -> int:
        return w32.now_ms()

    def _loop_start_frame(self) -> int:
        if self.controller.quiet_mode and self.controller.is_looping:
            return self.controller.quiet_loop_range[0]
        return 0

    def _flash(self, text: str, duration_ms: int, now: int) -> None:
        if text not in self.bubbles:
            self.log.warning("缺少气泡资源：%s", text)
            return
        self.flash_text = text
        self.flash_until = now + int(duration_ms)

    def _tail_blend_target(self, index: int):
        """动作播到最后 5 帧（约 210ms）时，平滑交叉融合到目标首帧，消除切回端坐的瞬移割裂感。"""
        if self.controller.is_looping or self._is_drag_looping():
            return None
        rem = self.pack.count - 1 - index
        if rem >= CROSSFADE_FRAMES or rem < 0:
            return None
        # rem: 4 -> 0.16, 3 -> 0.33, 2 -> 0.50, 1 -> 0.67, 0 -> 0.84
        weight = (CROSSFADE_FRAMES - rem) / float(CROSSFADE_FRAMES + 1)
        if self.controller.quiet_mode:
            target_key = self.controller.quiet_key
            target_idx = self.controller.quiet_loop_range[0]
        elif self.controller.current.key in ("sleep-wake", "curl-sleep") and self.catalog.has("waking"):
            target_key = "waking"
            target_idx = 0
        elif self.controller.current.key == "picked-up" and self.catalog.has("landed"):
            target_key = "landed"
            target_idx = 0
        else:
            target_key = self.catalog.idle.key
            target_idx = 0
        if target_key == self.pack.key or not self.cache.has(target_key):
            return None
        tpack = self.cache.get(target_key)
        tidx = max(0, min(target_idx, tpack.count - 1))
        return (tpack.frame(tidx), tpack.width, tpack.height, weight)

    def _paint(self, now: int) -> None:
        if self.flash_text and now < self.flash_until:
            shown = self.flash_text
        elif self.show_bubbles:
            shown = self.action_bubble
        else:
            shown = ""
        strip = bubbles_module.get_strip(
            self.bubbles, shown, dynamic_renderer=w32.render_dynamic_bubble
        ) if shown else None
        index = max(0, min(self.frame_index, self.pack.count - 1))
        blend_target = self._tail_blend_target(index)
        buf = self.composer.compose(
            self.pack.frame(index),
            strip,
            frame_width=self.pack.width,
            frame_height=self.pack.height,
            blend_target=blend_target,
            flip_horizontal=self._flip_horizontal,
        )
        self.window.paint(buf)

    def _is_near_taskbar_bottom(self) -> bool:
        w, h = self.window.width, self.window.height
        _mx, my, _mw, mh = w32.get_monitor_work_area(self.x + w // 2, self.y + h // 2)
        snap_y = my + mh - h
        return abs(self.y - snap_y) <= TASKBAR_SNAP_PX

    def _start_stroll(self) -> bool:
        """发起一次温和的任务栏横向漫步（自动选空间充裕的方向，朝左时水平镜像）。"""
        w, h = self.window.width, self.window.height
        mx, _my, mw, _mh = w32.get_monitor_work_area(self.x + w // 2, self.y + h // 2)
        min_x = mx
        max_x = mx + mw - w
        if max_x - min_x < 100:
            return False
        left_room = self.x - min_x
        right_room = max_x - self.x
        if right_room >= 120 and (right_room >= left_room or left_room < 120):
            direction = 1
            dist = min(right_room, self.controller._rng.randint(120, 260))
        elif left_room >= 120:
            direction = -1
            dist = min(left_room, self.controller._rng.randint(120, 260))
        else:
            return False
        self._strolling = True
        self._stroll_dir = direction
        self._stroll_target_x = max(min_x, min(max_x, self.x + direction * dist))
        self._flip_horizontal = direction < 0
        return True

    def _stop_stroll(self, save: bool = False) -> None:
        was = self._strolling
        self._strolling = False
        self._flip_horizontal = False
        if was and save:
            self._save_config()

    def _enter_action(self, action, now: int, pack=None, bubble_override: Optional[str] = None) -> None:
        self._afk_sleeping = False
        if action.key != actions_module.WALK_KEY:
            self._stop_stroll(save=False)
        self.pack = pack if pack is not None else self.cache.get(action.key)
        self.frame_index = 0
        self.frame_started_at = now
        if bubble_override is not None:
            self.action_bubble = bubble_override
        else:
            self.action_bubble = self.controller.pick_bubble_text(action)
        self.sound.play_for_action(action.key)
        # 链式动作后台静默预热，让下一段衔接 0ms 零卡顿
        if action.key in ("sleep-wake", "curl-sleep") and self.catalog.has("waking"):
            self.cache.preload_async("waking")
        elif action.key == "picked-up" and self.catalog.has("landed"):
            self.cache.preload_async("landed")
        elif action.key == actions_module.WALK_KEY and self.auto_stroll and not self._strolling:
            self._start_stroll()

    def _enter_quiet_loop(self, action, now: int, pack=None) -> None:
        """切到安静模式的持续动作循环：直接从循环起点帧开始，绝不闪第 0 帧。"""
        self.pack = pack if pack is not None else self.cache.get(action.key)
        self.frame_index = self.controller.quiet_loop_range[0]
        self.frame_started_at = now
        self.action_bubble = ""

    def _finish_action(self, now: int) -> None:
        self.controller.finish_action(now, exclude_keys=self.cache.broken_keys)
        action = self.controller.current
        try:
            self.pack = self.cache.get(action.key)
        except Exception as exc:  # noqa: BLE001
            self.log.warning("回退动作加载失败 %s：%s", action.key, exc)
            self.controller.reset_idle(now)
            self.pack = self.cache.get(self.catalog.idle.key)
            action = self.controller.current
        self.frame_index = self._loop_start_frame()
        self.frame_started_at = now
        self.action_bubble = "" if self.controller.is_looping else action.bubble

    # ---- 动态单发定时（极低功耗） ----

    def _reschedule_timers(self, now: int) -> None:
        if not self._is_rendering_active():
            self.window.kill_timer(TIMER_ANIM)
        else:
            delay = self._compute_next_delay_ms(now)
            if delay is None:
                self.window.kill_timer(TIMER_ANIM)
            else:
                self.window.set_timer(TIMER_ANIM, delay)

        if self.visible and not self._session_locked and (self.auto_hide_fullscreen or self.activity_companion):
            self.window.set_timer(TIMER_FULLSCREEN, FULLSCREEN_POLL_MS)
        else:
            self.window.kill_timer(TIMER_FULLSCREEN)

    def _is_drag_looping(self) -> bool:
        return self._dragging and self.controller.current.key == "picked-up"

    def _is_stroll_looping(self) -> bool:
        return self._strolling and self.controller.current.key == actions_module.WALK_KEY

    def _compute_next_delay_ms(self, now: int) -> Optional[int]:
        if self._afk_sleeping:
            return None
        delays = []
        if self.flash_text and now < self.flash_until:
            delays.append(max(10, self.flash_until - now))
        if self._is_drag_looping():
            s, e = DRAG_LOOP_RANGE
            e = min(e, self.pack.count - 1)
            frame_delay = self.pack.next_frame_delay_ms(
                now - self.frame_started_at, loop=True, start=s, end=e
            )
            if frame_delay is not None:
                delays.append(frame_delay)
        elif self._is_stroll_looping():
            s, e = actions_module.WALK_LOOP_RANGE
            s = min(s, self.pack.count - 1)
            e = min(e, self.pack.count - 1)
            frame_delay = self.pack.next_frame_delay_ms(
                now - self.frame_started_at, loop=True, start=s, end=e
            )
            if frame_delay is not None:
                delays.append(frame_delay)
        elif self.controller.is_looping:
            if self.controller.quiet_mode:
                start, end = self.controller.quiet_loop_range
            else:
                start, end = 0, self.pack.count - 1
            frame_delay = self.pack.next_frame_delay_ms(
                now - self.frame_started_at, loop=True, start=start, end=end
            )
            if frame_delay is not None:
                delays.append(frame_delay)
        else:
            frame_delay = self.pack.next_frame_delay_ms(now - self.frame_started_at, loop=False)
            if frame_delay is not None:
                delays.append(frame_delay)

        if self.controller.is_idle and not self.quiet_mode and not self._dragging:
            delays.append(max(10, self.controller.next_random_at - now))
        if self.controller.reminder_minutes > 0 and self.controller.next_reminder_at > 0:
            delays.append(max(10, self.controller.next_reminder_at - now))
        return min(delays) if delays else None

    # ---- 定时推进与异步加载 ----

    def on_timer(self, timer_id: int = TIMER_ANIM) -> None:
        now = self.now()
        if timer_id == TIMER_FULLSCREEN:
            self._check_fullscreen(now)
            self._check_activity_companion(now)
            return
        self.tick(now)

    def _check_activity_companion(self, now: int) -> None:
        """隐私安全活跃陪伴与离开打盹：仅读取 GetLastInputInfo 空闲毫秒数，不采集按键内容。"""
        if (
            not self.activity_companion
            or not self._is_rendering_active()
            or self.quiet_mode
            or self._dragging
        ):
            return
        idle_ms = w32.get_idle_input_ms()
        if idle_ms < 15000:
            if self._active_since_ms is None:
                self._active_since_ms = now
        elif idle_ms >= 30000:
            self._active_since_ms = None

        if idle_ms >= AFK_SLEEP_MS and not self._afk_sleeping:
            sleep_key = (
                "curl-sleep"
                if self.catalog.has("curl-sleep") and not self.cache.is_broken("curl-sleep")
                else "sleep-wake"
            )
            if self.catalog.has(sleep_key) and not self.cache.is_broken(sleep_key):
                try:
                    pack = self.cache.get(sleep_key)
                    self._stop_stroll(save=False)
                    self.controller.trigger(sleep_key, now)
                    self.pack = pack
                    loop_range = actions_module.QUIET_LOOP_RANGES.get(sleep_key, (0, pack.count - 1))
                    self.frame_index = min(loop_range[0], pack.count - 1)
                    self.frame_started_at = now
                    self.action_bubble = ""
                    self.flash_text = ""
                    self._afk_sleeping = True
                    self._paint(now)
                    self._reschedule_timers(now)
                    if self.catalog.has("waking"):
                        self.cache.preload_async("waking")
                except Exception as exc:  # noqa: BLE001
                    self.log.warning("离开打盹加载失败 %s：%s", sleep_key, exc)
        elif self._afk_sleeping and idle_ms < 2000:
            self._afk_sleeping = False
            self._active_since_ms = now
            if self.catalog.has("waking") and not self.cache.is_broken("waking"):
                self.trigger("waking", now, manual=False)
            else:
                self.controller.reset_idle(now)
                self.pack = self.cache.get(self.catalog.idle.key)
                self.frame_index = 0
                self.frame_started_at = now
                self._paint(now)
                self._reschedule_timers(now)

    def _check_fullscreen(self, now: int) -> None:
        if not self.visible or self._session_locked or not self.auto_hide_fullscreen:
            return
        fs = w32.is_fullscreen_app_active()
        if fs and not self._auto_hidden_fullscreen:
            self._auto_hidden_fullscreen = True
            self.window.hide()
            self.window.kill_timer(TIMER_ANIM)
        elif not fs and self._auto_hidden_fullscreen:
            self._auto_hidden_fullscreen = False
            self._paint(now)
            self.window.show(activate=False)
            self._reschedule_timers(now)

    def _start_or_preload(self, key: str, now: int, manual: bool) -> bool:
        """命中缓存时同步切换；未命中时后台异步加载，不卡主线程。"""
        if self.cache.is_broken(key):
            return False
        if self.cache.has(key):
            return self._apply_loaded_action(key, now, manual)
        self._pending_key = key
        self._pending_manual = manual
        started = self.cache.preload_async(key, on_done=self._on_async_load_done)
        if not started and self.cache.has(key):
            self._pending_key = None
            return self._apply_loaded_action(key, now, manual)
        return False

    def _on_async_load_done(self, _key: str, _ok: bool) -> None:
        self.window.post_pack_ready()

    def on_pack_ready(self) -> None:
        key = self._pending_key
        manual = self._pending_manual
        self._pending_key = None
        if not key or not self._is_rendering_active():
            return
        now = self.now()
        if self.cache.has(key):
            self._apply_loaded_action(key, now, manual)
        else:
            self.controller.postpone_random(now)
            self._reschedule_timers(now)

    def _apply_loaded_action(self, key: str, now: int, manual: bool) -> bool:
        try:
            pack = self.cache.get(key)
        except Exception as exc:  # noqa: BLE001
            self.log.warning("加载动作帧包失败 %s：%s", key, exc)
            self.controller.postpone_random(now)
            return False
        action = self.controller.trigger(key, now)
        self.flash_text = ""
        if action.is_idle:
            self.pack = pack
            self.frame_index = self._loop_start_frame()
            self.frame_started_at = now
            self.action_bubble = ""
            if manual:
                self._flash(FLASH_IDLE, 1600, now)
        else:
            self._enter_action(action, now, pack=pack)
        if self._is_rendering_active():
            self._paint(now)
            self._reschedule_timers(now)
        return True

    def tick(self, now: int) -> None:
        """推进动画、后台预热、随机调度与久坐提醒（测试可直接调用）。"""
        if not self._is_rendering_active():
            return
        if self._afk_sleeping:
            return
        changed = False
        if self.flash_text and now >= self.flash_until:
            self.flash_text = ""
            changed = True

        # 久坐伸懒腰/喝水提醒（有 drink-water 时与 stretch 自动轮换，支持动态时长文案）
        if self.controller.is_reminder_due(now) and not self._dragging:
            self.controller.schedule_next_reminder(now)
            rem_action = self.controller.pick_reminder_action(exclude_keys=self.cache.broken_keys)
            if rem_action is not None:
                try:
                    pack = self.cache.get(rem_action.key)
                    action = self.controller.trigger(rem_action.key, now)
                    rem_text = (
                        "坐了 %d 分钟啦，喝口水吧~" % self.reminder_minutes
                        if rem_action.key == "drink-water"
                        else "坐了 %d 分钟啦，伸个懒腰吧~" % self.reminder_minutes
                    )
                    self._enter_action(action, now, pack=pack, bubble_override=rem_text)
                    changed = True
                except Exception as exc:  # noqa: BLE001
                    self.log.warning("久坐提醒动作加载失败 %s：%s", rem_action.key, exc)

        # 待机提前 3 秒后台静默预热下一个动作，消除自动切换时的 I/O 与解压延迟
        if (
            self.controller.is_idle
            and not self.quiet_mode
            and not self._dragging
            and 0 < self.controller.next_random_at - now <= PREHEAT_LEAD_MS
            and self.controller.planned_next_key is None
        ):
            prefer_working = (
                self.activity_companion
                and self._active_since_ms is not None
                and (now - self._active_since_ms) >= ACTIVE_WORK_MS
            )
            planned = self.controller.plan_next_random(
                exclude_keys=self.cache.broken_keys,
                hour=datetime.now().hour,
                night_mode_auto=self.night_mode_auto,
                prefer_working=prefer_working,
            )
            if planned is not None and not planned.is_idle:
                self.cache.preload_async(planned.key)

        # 自动随机动作（结合深夜作息、活跃陪伴与任务栏散步）
        if (
            self.controller.is_idle
            and now >= self.controller.next_random_at
            and not self.quiet_mode
            and not self._dragging
        ):
            action = None
            if (
                self.auto_stroll
                and not self.click_through
                and self.catalog.has(actions_module.WALK_KEY)
                and not self.cache.is_broken(actions_module.WALK_KEY)
                and self._is_near_taskbar_bottom()
                and self.controller._rng.random() < 0.15
            ):
                action = self.catalog.get(actions_module.WALK_KEY)
            if action is None and self.controller.planned_next_key:
                candidate = self.catalog.get(self.controller.planned_next_key)
                if candidate is not None and not self.cache.is_broken(candidate.key):
                    action = candidate
            if action is None:
                hour = datetime.now().hour
                action = self.controller.pick_random(
                    exclude_keys=self.cache.broken_keys,
                    hour=hour,
                    night_mode_auto=self.night_mode_auto,
                )
            if not action.is_idle:
                try:
                    pack = self.cache.get(action.key)
                    action = self.controller.trigger_random(now, action=action)
                    self._enter_action(action, now, pack=pack)
                    changed = True
                except Exception as exc:  # noqa: BLE001
                    self.log.warning("随机动作加载失败 %s：%s", action.key, exc)
                    self.controller.postpone_random(now)
            else:
                self.controller.postpone_random(now)

        if self._is_drag_looping():
            s, e = DRAG_LOOP_RANGE
            e = min(e, self.pack.count - 1)
            elapsed = now - self.frame_started_at
            # 先正常播完起手 0..s，之后一直在悬空中段 s..e 循环，绝不在半空切回端坐
            if elapsed < self.pack._ends[s]:
                index = self.pack.frame_index(elapsed, loop=False)
            else:
                index = self.pack.frame_index(elapsed - self.pack._ends[s], loop=True, start=s, end=e)
            if index != self.frame_index:
                self.frame_index = index
                changed = True
        elif self._is_stroll_looping():
            s, e = actions_module.WALK_LOOP_RANGE
            s = min(s, self.pack.count - 1)
            e = min(e, self.pack.count - 1)
            elapsed = now - self.frame_started_at
            if elapsed < self.pack._ends[s]:
                index = self.pack.frame_index(elapsed, loop=False)
            else:
                index = self.pack.frame_index(elapsed - self.pack._ends[s], loop=True, start=s, end=e)
            if index != self.frame_index:
                self.frame_index = index
                if index >= s:
                    nx = self.x + self._stroll_dir * STROLL_SPEED_PX
                    reached = (
                        (self._stroll_dir > 0 and nx >= self._stroll_target_x)
                        or (self._stroll_dir < 0 and nx <= self._stroll_target_x)
                    )
                    if reached:
                        self.x = self._stroll_target_x
                        self.window.move_to(self.x, self.y)
                        self._stop_stroll(save=True)
                        self._finish_action(now)
                        self._paint(now)
                        self._reschedule_timers(now)
                        return
                    self.x = nx
                    self.window.move_to(self.x, self.y)
                changed = True
        elif self.controller.is_looping:
            if self.controller.quiet_mode:
                start, end = self.controller.quiet_loop_range
            else:
                start, end = 0, self.pack.count - 1
            index = self.pack.frame_index(
                now - self.frame_started_at, loop=True, start=start, end=end
            )
            if index != self.frame_index:
                self.frame_index = index
                changed = True
        else:
            index = self.pack.frame_index(now - self.frame_started_at, loop=False)
            if index >= self.pack.count:
                self._finish_action(now)
                self._paint(now)
                self._reschedule_timers(now)
                return
            if index != self.frame_index:
                self.frame_index = index
                changed = True
        if changed:
            self._paint(now)
        self._reschedule_timers(now)

    # ---- 动作触发 ----

    def trigger(self, key: str, now: Optional[int] = None, manual: bool = True):
        """手动触发指定动作（24 项全部支持）。"""
        current = self.now() if now is None else now
        if not self.visible:
            self.show(current)
        try:
            pack = self.cache.get(key)
        except Exception as exc:  # noqa: BLE001
            self.log.warning("手动触发动作失败 %s：%s", key, exc)
            return self.controller.current
        action = self.controller.trigger(key, current)
        self.flash_text = ""
        if action.is_idle:
            self.pack = pack
            self.frame_index = self._loop_start_frame()
            self.frame_started_at = current
            self.action_bubble = ""
            if manual:
                self._flash(FLASH_IDLE, 1600, current)
        else:
            self._enter_action(action, current, pack=pack)
        if self._is_rendering_active():
            self._paint(current)
            self._reschedule_timers(current)
        return action

    def trigger_random(self, now: Optional[int] = None):
        """立刻随机表演一个动作。"""
        current = self.now() if now is None else now
        if not self.visible:
            self.show(current)
        action = self.controller.pick_random(exclude_keys=self.cache.broken_keys)
        if action.is_idle:
            return self.controller.current
        try:
            pack = self.cache.get(action.key)
        except Exception as exc:  # noqa: BLE001
            self.log.warning("随机动作加载失败 %s：%s", action.key, exc)
            self.controller.postpone_random(current)
            return self.controller.current
        action = self.controller.trigger_random(current, action=action)
        self.flash_text = ""
        self._enter_action(action, current, pack=pack)
        if self._is_rendering_active():
            self._paint(current)
            self._reschedule_timers(current)
        return action

    # ---- 鼠标、系统事件与托盘回调 ----

    def on_click(self) -> None:
        if not self.visible or self.click_through:
            return
        now = self.now()
        action = self.controller.pick_click_action(now, exclude_keys=self.cache.broken_keys)
        if action.is_idle:
            return
        try:
            pack = self.cache.get(action.key)
        except Exception as exc:  # noqa: BLE001
            self.log.warning("点击动作加载失败 %s：%s", action.key, exc)
            self.controller.postpone_random(now)
            return
        action = self.controller.trigger_random(now, action=action)
        self.flash_text = ""
        self._enter_action(action, now, pack=pack)
        if self._is_rendering_active():
            self._paint(now)
            self._reschedule_timers(now)

    def on_hover(self) -> None:
        if not self._is_rendering_active() or self.click_through or self._dragging:
            return
        now = self.now()
        action = self.controller.pick_hover_action(now, exclude_keys=self.cache.broken_keys)
        if action is not None:
            self._start_or_preload(action.key, now, manual=False)

    def on_drag_start(self) -> None:
        self._dragging = True
        self._afk_sleeping = False
        self._stop_stroll(save=False)
        if self.catalog.has("picked-up") and not self.cache.is_broken("picked-up"):
            now = self.now()
            try:
                pack = self.cache.get("picked-up")
                action = self.controller.trigger("picked-up", now)
                self._enter_action(action, now, pack=pack)
                if self._is_rendering_active():
                    self._paint(now)
                    self._reschedule_timers(now)
            except Exception as exc:  # noqa: BLE001
                self.log.warning("拖拽动作加载失败：%s", exc)

    def on_drag_move(self, x: int, y: int) -> None:
        w, h = self.window.width, self.window.height
        mon = w32.get_monitor_work_area(x + w // 2, y + h // 2)
        cx, cy = config_module.clamp_position(x, y, mon, width=w, height=h)
        self.window.move_to(cx, cy)
        self.x, self.y = cx, cy

    def on_drag_end(self, x: int, y: int) -> None:
        self._dragging = False
        w, h = self.window.width, self.window.height
        mon_x, mon_y, mon_w, mon_h = w32.get_monitor_work_area(int(x) + w // 2, int(y) + h // 2)
        snap_y = mon_y + mon_h - h
        nx, ny = int(x), int(y)
        if abs(ny - snap_y) <= TASKBAR_SNAP_PX:
            ny = snap_y
            self.window.move_to(nx, ny)
        self.x, self.y = nx, ny
        self._save_config()
        now = self.now()
        if self.catalog.has("landed") and not self.cache.is_broken("landed"):
            self.trigger("landed", now, manual=False)
            return
        if self.controller.current.key == "picked-up":
            self._finish_action(now)
            if self._is_rendering_active():
                self._paint(now)
        self._reschedule_timers(now)

    def on_dpi_change(self, dpi: int) -> None:
        if dpi < 96 or dpi == self.dpi:
            return
        self.dpi = int(dpi)
        self.window.set_scale(self.scale, dpi=self.dpi)
        if self._is_rendering_active():
            self._paint(self.now())

    def on_display_change(self) -> None:
        self.work_area = w32.get_work_area()
        self.virtual = w32.get_virtual_screen()
        w, h = self.window.width, self.window.height
        if not config_module.position_visible(self.x, self.y, self.virtual, width=w, height=h):
            nx, ny = config_module.default_position(self.work_area, width=w, height=h)
        else:
            mon = w32.get_monitor_work_area(self.x + w // 2, self.y + h // 2)
            nx, ny = config_module.clamp_position(self.x, self.y, mon, width=w, height=h)
        if (nx, ny) != (self.x, self.y):
            self.x, self.y = nx, ny
            self.window.move_to(nx, ny)
            self._save_config()

    def on_taskbar_created(self) -> None:
        if self.tray is not None:
            self.tray.recreate()

    def on_session_lock(self, locked: bool) -> None:
        self._session_locked = bool(locked)
        now = self.now()
        if not locked and self._is_rendering_active():
            self.frame_started_at = now
            self._paint(now)
        self._reschedule_timers(now)

    def on_hotkey(self, hotkey_id: int) -> None:
        if hotkey_id == w32.HOTKEY_TOGGLE_ID:
            self.toggle_visible()
        elif hotkey_id == w32.HOTKEY_CLICK_THROUGH_ID:
            self.toggle_click_through()

    def _menu_kwargs(self) -> Dict[str, Any]:
        return {
            "opacity": self.opacity,
            "scale": self.scale,
            "frequency": self.frequency,
            "show_bubbles": self.show_bubbles,
            "click_through": self.click_through,
            "auto_hide_fullscreen": self.auto_hide_fullscreen,
            "reminder_minutes": self.reminder_minutes,
            "sound_enabled": self.sound_enabled,
            "night_mode_auto": self.night_mode_auto,
            "activity_companion": self.activity_companion,
            "auto_stroll": self.auto_stroll,
        }

    def on_right_click(self) -> None:
        x, y = w32.cursor_pos()
        entries = menu_model.build_pet_menu(
            self.catalog, self.always_on_top, autostart.is_enabled(), self.quiet_key, **self._menu_kwargs()
        )
        cmd = self._popup(entries, x, y)
        if cmd:
            self.handle_command(cmd)

    def on_tray_click(self) -> None:
        self.toggle_visible()

    def on_tray_menu(self) -> None:
        x, y = w32.cursor_pos()
        entries = menu_model.build_tray_menu(
            self.catalog,
            self.always_on_top,
            autostart.is_enabled(),
            self.visible,
            self.quiet_key,
            **self._menu_kwargs(),
        )
        cmd = self._popup(entries, x, y)
        if cmd:
            self.handle_command(cmd)

    def _popup(self, entries, x: int, y: int) -> Optional[int]:
        try:
            win_menu = w32.WinMenu()
        except Exception as exc:  # noqa: BLE001
            self.log.error("创建菜单失败：%s", exc)
            return None
        try:
            self._fill_win_menu(win_menu, entries)
            return win_menu.track(self.window.hwnd, x, y)
        except Exception as exc:  # noqa: BLE001
            self.log.error("弹出菜单失败：%s", exc)
            return None
        finally:
            win_menu.destroy()

    def _fill_win_menu(self, win_menu, entries) -> None:
        for entry in entries:
            if isinstance(entry, menu_model.SubMenu):
                child = win_menu.add_submenu(entry.label)
                self._fill_win_menu(child, entry.items)
            elif isinstance(entry, menu_model.MenuSeparator):
                win_menu.add_separator()
            else:
                win_menu.add_item(entry.id, entry.label, entry.checked, entry.enabled)

    # ---- 显示状态与设置 ----

    def hide(self, now: Optional[int] = None) -> None:
        current = self.now() if now is None else now
        self._afk_sleeping = False
        self._stop_stroll(save=False)
        self.controller.reset_idle(current)
        self.pack = self.cache.get(self.controller.current.key)
        self.frame_index = self._loop_start_frame()
        self.frame_started_at = current
        self.action_bubble = ""
        self.flash_text = ""
        self.visible = False
        self._auto_hidden_fullscreen = False
        self.window.hide()
        self._reschedule_timers(current)
        self.cache.evict_non_idle()
        self._update_tray_tip()
        if not self.hide_tip_shown:
            self.hide_tip_shown = True
            self._save_config()
            if self.tray is not None:
                self.tray.show_balloon(BALLOON_TITLE, BALLOON_FIRST_HIDE)

    def show(self, now: Optional[int] = None) -> None:
        current = self.now() if now is None else now
        self.controller.start(current)
        self.pack = self.cache.get(self.controller.current.key)
        self.frame_index = self._loop_start_frame()
        self.frame_started_at = current
        self.action_bubble = ""
        self.flash_text = ""
        self.visible = True
        self._auto_hidden_fullscreen = False
        self._paint(current)
        self.window.show(activate=False)
        self._reschedule_timers(current)
        self._update_tray_tip()

    def toggle_visible(self, now: Optional[int] = None) -> None:
        current = self.now() if now is None else now
        if self.visible:
            self.hide(current)
        else:
            self.show(current)

    def _save_config(self) -> None:
        extra = {
            "quiet_key": self.quiet_key,
            "opacity": self.opacity,
            "scale": self.scale,
            "frequency": self.frequency,
            "show_bubbles": self.show_bubbles,
            "click_through": self.click_through,
            "auto_hide_fullscreen": self.auto_hide_fullscreen,
            "reminder_minutes": self.reminder_minutes,
            "sound_enabled": self.sound_enabled,
            "night_mode_auto": self.night_mode_auto,
            "activity_companion": self.activity_companion,
            "auto_stroll": self.auto_stroll,
            "first_run_done": self.first_run_done,
            "hide_tip_shown": self.hide_tip_shown,
        }
        if not config_module.save_state(self.config_file, self.x, self.y, self.always_on_top, extra=extra):
            self.log.warning("保存设置失败：%s", self.config_file)

    def reset_position(self, now: Optional[int] = None) -> None:
        current = self.now() if now is None else now
        self.work_area = w32.get_work_area()
        self.virtual = w32.get_virtual_screen()
        w, h = self.window.width, self.window.height
        x, y = config_module.default_position(self.work_area, width=w, height=h)
        self.x, self.y = x, y
        self.window.move_to(x, y)
        self._save_config()
        self._flash(FLASH_RESET, 2000, current)
        if self._is_rendering_active():
            self._paint(current)
            self._reschedule_timers(current)

    def toggle_topmost(self, now: Optional[int] = None) -> None:
        current = self.now() if now is None else now
        self.always_on_top = not self.always_on_top
        self.window.set_topmost(self.always_on_top)
        self._save_config()
        self._flash(FLASH_TOPMOST_ON if self.always_on_top else FLASH_TOPMOST_OFF, 2000, current)
        if self._is_rendering_active():
            self._paint(current)
            self._reschedule_timers(current)

    def set_quiet_action(self, key: Optional[str], now: Optional[int] = None) -> None:
        current = self.now() if now is None else now
        self._afk_sleeping = False
        self._stop_stroll(save=False)
        if key is not None:
            if key not in actions_module.QUIET_LOOP_RANGES:
                self.log.warning("未知安静模式动作：%s", key)
                return
            pack = self.cache.get(key)
            action = self.controller.set_quiet(True, current, key)
            self._enter_quiet_loop(action, current, pack=pack)
            self.flash_text = ""
            self._flash(FLASH_QUIET_ON, 2000, current)
        else:
            self.controller.set_quiet(False, current)
            if self.controller.is_idle:
                self.pack = self.cache.get(self.catalog.idle.key)
                self.frame_index = 0
                self.frame_started_at = current
                self.action_bubble = ""
            self.flash_text = ""
            self._flash(FLASH_QUIET_OFF, 2000, current)
        self._save_config()
        if self._is_rendering_active():
            self._paint(current)
            self._reschedule_timers(current)

    def set_opacity(self, percent: int, now: Optional[int] = None) -> None:
        if percent not in config_module.VALID_OPACITIES:
            return
        current = self.now() if now is None else now
        self.opacity = int(percent)
        self.window.set_opacity(self.opacity)
        self._save_config()
        if self._is_rendering_active():
            self._paint(current)

    def set_scale(self, percent: int, now: Optional[int] = None) -> None:
        if percent not in config_module.VALID_SCALES:
            return
        current = self.now() if now is None else now
        old_w, old_h = self.window.width, self.window.height
        self.scale = int(percent)
        new_w, new_h = self.window.set_scale(self.scale, dpi=self.dpi)
        # 以右下角为锚点缩放，视觉位置更稳
        nx = self.x + (old_w - new_w)
        ny = self.y + (old_h - new_h)
        mon = w32.get_monitor_work_area(nx + new_w // 2, ny + new_h // 2)
        self.x, self.y = config_module.clamp_position(nx, ny, mon, width=new_w, height=new_h)
        self.window.move_to(self.x, self.y)
        self._save_config()
        if self._is_rendering_active():
            self._paint(current)

    def set_frequency(self, freq: str, now: Optional[int] = None) -> None:
        if freq not in config_module.VALID_FREQUENCIES:
            return
        current = self.now() if now is None else now
        self.frequency = freq
        self.controller.set_frequency(freq, current)
        self._save_config()
        self._reschedule_timers(current)

    def toggle_bubbles(self, now: Optional[int] = None) -> None:
        current = self.now() if now is None else now
        self.show_bubbles = not self.show_bubbles
        self._save_config()
        if self._is_rendering_active():
            self._paint(current)

    def toggle_click_through(self, now: Optional[int] = None) -> None:
        self.click_through = not self.click_through
        self.window.set_click_through(self.click_through)
        self._save_config()
        self._update_tray_tip()
        if self.click_through and self.tray is not None:
            self.tray.show_balloon(BALLOON_TITLE, BALLOON_CLICK_THROUGH_ON)

    def toggle_auto_hide_fullscreen(self, now: Optional[int] = None) -> None:
        current = self.now() if now is None else now
        self.auto_hide_fullscreen = not self.auto_hide_fullscreen
        if not self.auto_hide_fullscreen and self._auto_hidden_fullscreen:
            self._auto_hidden_fullscreen = False
            if self.visible:
                self._paint(current)
                self.window.show(activate=False)
        self._save_config()
        self._reschedule_timers(current)

    def set_reminder(self, minutes: int, now: Optional[int] = None) -> None:
        if minutes not in config_module.VALID_REMINDERS:
            return
        current = self.now() if now is None else now
        self.reminder_minutes = int(minutes)
        self.controller.set_reminder(self.reminder_minutes, current)
        self._save_config()
        self._reschedule_timers(current)

    def toggle_sound(self, now: Optional[int] = None) -> None:
        self.sound_enabled = not self.sound_enabled
        self.sound.enabled = self.sound_enabled
        self._save_config()
        if self.sound_enabled:
            self.sound.play_for_action("meow")

    def toggle_night_mode(self, now: Optional[int] = None) -> None:
        self.night_mode_auto = not self.night_mode_auto
        self._save_config()

    def toggle_activity_companion(self, now: Optional[int] = None) -> None:
        current = self.now() if now is None else now
        self.activity_companion = not self.activity_companion
        if not self.activity_companion and self._afk_sleeping:
            self._afk_sleeping = False
            self.controller.reset_idle(current)
            self.pack = self.cache.get(self.catalog.idle.key)
            self.frame_index = 0
            self.frame_started_at = current
            if self._is_rendering_active():
                self._paint(current)
        self._save_config()
        self._reschedule_timers(current)

    def toggle_auto_stroll(self, now: Optional[int] = None) -> None:
        current = self.now() if now is None else now
        self.auto_stroll = not self.auto_stroll
        if not self.auto_stroll and self._strolling:
            self._stop_stroll(save=True)
            self._finish_action(current)
            if self._is_rendering_active():
                self._paint(current)
                self._reschedule_timers(current)
        self._save_config()

    def open_settings(self) -> None:
        if self._settings_dlg is not None and self._settings_dlg.hwnd:
            self._settings_dlg.show()
            return
        quiet_choices = [("", "关闭（正常随机）")] + [
            (key, label) for key, label, _r in self.catalog.quiet_actions
        ]
        current = dict(self._menu_kwargs())
        current["always_on_top"] = self.always_on_top
        current["quiet_key"] = self.quiet_key
        current["autostart"] = autostart.is_enabled()
        self._settings_dlg = settings_ui.SettingsDialog(
            self.window.hwnd, current, quiet_choices, self.apply_settings, dpi=self.dpi
        )
        self._settings_dlg.show()

    def apply_settings(self, values: Dict[str, Any], now: Optional[int] = None) -> None:
        current = self.now() if now is None else now
        if values.get("opacity") != self.opacity:
            self.set_opacity(int(values["opacity"]), current)
        if values.get("scale") != self.scale:
            self.set_scale(int(values["scale"]), current)
        if values.get("frequency") != self.frequency:
            self.set_frequency(str(values["frequency"]), current)
        if values.get("reminder_minutes") != self.reminder_minutes:
            self.set_reminder(int(values["reminder_minutes"]), current)
        want_quiet = str(values.get("quiet_key", ""))
        if want_quiet != self.quiet_key:
            self.set_quiet_action(want_quiet or None, current)
        if bool(values.get("show_bubbles", True)) != self.show_bubbles:
            self.toggle_bubbles(current)
        if bool(values.get("sound_enabled", False)) != self.sound_enabled:
            self.toggle_sound(current)
        if bool(values.get("night_mode_auto", True)) != self.night_mode_auto:
            self.toggle_night_mode(current)
        if bool(values.get("activity_companion", True)) != self.activity_companion:
            self.toggle_activity_companion(current)
        if bool(values.get("auto_stroll", True)) != self.auto_stroll:
            self.toggle_auto_stroll(current)
        if bool(values.get("always_on_top", True)) != self.always_on_top:
            self.toggle_topmost(current)
        if bool(values.get("auto_hide_fullscreen", True)) != self.auto_hide_fullscreen:
            self.toggle_auto_hide_fullscreen(current)
        if bool(values.get("click_through", False)) != self.click_through:
            self.toggle_click_through(current)
        if "autostart" in values and bool(values["autostart"]) != autostart.is_enabled():
            autostart.set_enabled(bool(values["autostart"]), self.app_dir)

    def toggle_autostart(self, now: Optional[int] = None) -> None:
        current = self.now() if now is None else now
        want = not autostart.is_enabled()
        ok = autostart.set_enabled(want, self.app_dir)
        text = FLASH_AUTOSTART_FAIL if not ok else (FLASH_AUTOSTART_ON if want else FLASH_AUTOSTART_OFF)
        self._flash(text, 2400, current)
        if self._is_rendering_active():
            self._paint(current)
            self._reschedule_timers(current)

    def show_about(self, now: Optional[int] = None) -> None:
        current = self.now() if now is None else now
        if not self.visible:
            self.show(current)
        self._flash(FLASH_ABOUT, 3200, current)
        if self._is_rendering_active():
            self._paint(current)
            self._reschedule_timers(current)

    # ---- 菜单命令分发 ----

    def handle_command(self, cmd_id: int, now: Optional[int] = None) -> None:
        current = self.now() if now is None else now
        if cmd_id == menu_model.CMD_RANDOM:
            self.trigger_random(current)
            return
        index = menu_model.action_index_from_command(cmd_id, len(self.catalog))
        if index is not None:
            self.trigger(self.catalog.actions[index].key, current, manual=True)
            return
        quiet_index = menu_model.quiet_index_from_command(cmd_id, len(actions_module.QUIET_ACTIONS))
        if quiet_index is not None:
            self.set_quiet_action(actions_module.QUIET_ACTIONS[quiet_index][0], current)
            return

        handlers = {
            menu_model.CMD_RESET: lambda: self.reset_position(current),
            menu_model.CMD_TOPMOST: lambda: self.toggle_topmost(current),
            menu_model.CMD_AUTOSTART: lambda: self.toggle_autostart(current),
            menu_model.CMD_QUIET_OFF: lambda: self.set_quiet_action(None, current),
            menu_model.CMD_HIDE: lambda: self.hide(current),
            menu_model.CMD_TOGGLE: lambda: self.toggle_visible(current),
            menu_model.CMD_ABOUT: lambda: self.show_about(current),
            menu_model.CMD_EXIT: self.quit,
            menu_model.CMD_OPACITY_100: lambda: self.set_opacity(100, current),
            menu_model.CMD_OPACITY_75: lambda: self.set_opacity(75, current),
            menu_model.CMD_OPACITY_50: lambda: self.set_opacity(50, current),
            menu_model.CMD_SCALE_75: lambda: self.set_scale(75, current),
            menu_model.CMD_SCALE_100: lambda: self.set_scale(100, current),
            menu_model.CMD_SCALE_125: lambda: self.set_scale(125, current),
            menu_model.CMD_FREQ_QUIET: lambda: self.set_frequency("quiet", current),
            menu_model.CMD_FREQ_NORMAL: lambda: self.set_frequency("normal", current),
            menu_model.CMD_FREQ_ACTIVE: lambda: self.set_frequency("active", current),
            menu_model.CMD_SHOW_BUBBLES: lambda: self.toggle_bubbles(current),
            menu_model.CMD_CLICK_THROUGH: lambda: self.toggle_click_through(current),
            menu_model.CMD_AUTO_HIDE_FULLSCREEN: lambda: self.toggle_auto_hide_fullscreen(current),
            menu_model.CMD_REMINDER_0: lambda: self.set_reminder(0, current),
            menu_model.CMD_REMINDER_45: lambda: self.set_reminder(45, current),
            menu_model.CMD_REMINDER_60: lambda: self.set_reminder(60, current),
            menu_model.CMD_SETTINGS: self.open_settings,
            menu_model.CMD_SOUND: lambda: self.toggle_sound(current),
            menu_model.CMD_NIGHT_MODE: lambda: self.toggle_night_mode(current),
            menu_model.CMD_ACTIVITY_COMPANION: lambda: self.toggle_activity_companion(current),
            menu_model.CMD_AUTO_STROLL: lambda: self.toggle_auto_stroll(current),
        }
        fn = handlers.get(cmd_id)
        if fn is not None:
            fn()
        else:
            self.log.warning("未知菜单命令：%s", cmd_id)

    # ---- 生命周期 ----

    def quit(self) -> None:
        self.window.destroy()

    def on_destroy(self) -> None:
        if self._settings_dlg is not None:
            self._settings_dlg.close()
            self._settings_dlg = None
        self.cache.shutdown()
        if self.tray is not None:
            try:
                self.tray.remove()
            finally:
                self.tray = None

    def on_error(self, text: str) -> None:
        self.log.error("窗口回调异常：\n%s", text)

    def run(self) -> None:
        w32.run_message_loop()


def _setup_logging(config_dir: Path) -> logging.Logger:
    logger = logging.getLogger("xiaobo")
    logger.setLevel(logging.INFO)
    if logger.handlers:
        return logger
    try:
        config_dir.mkdir(parents=True, exist_ok=True)
        handler = logging.handlers.RotatingFileHandler(
            config_dir / "xiaobo.log", maxBytes=256 * 1024, backupCount=1, encoding="utf-8"
        )
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        logger.addHandler(handler)
    except OSError:
        logger.addHandler(logging.NullHandler())
    return logger


def main(app_dir: Path) -> int:
    """应用入口：DPI 感知、单实例检查、日志与主循环。"""
    app_dir = Path(app_dir).resolve()
    w32.enable_dpi_awareness()
    mutex = w32.acquire_single_instance()
    if mutex is None:
        return 0
    config_dir = config_module.default_config_dir()
    logger = _setup_logging(config_dir)
    logger.info("小波桌宠启动：%s", app_dir)
    try:
        app = XiaoboApp(app_dir, config_dir=config_dir, logger=logger)
        app.run()
    finally:
        w32.release_single_instance(mutex)
        logger.info("小波桌宠退出")
    return 0
