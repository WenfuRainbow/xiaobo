"""小波的动作状态机（纯逻辑，不依赖窗口和真实时钟，方便测试）。

规则：
- 待机频率三档：安静（90~180s）、适中（45~90s，默认）、活跃（15~30s）；
- 刚随机或手动播过的动作下一轮避开；已损坏动作自动排除；
- 动作逻辑链：sleep-wake（打盹）播完后自然衔接 waking（醒来），waking 不再独立随机；
- 支持鼠标悬停微交互（带 30s 冷却）与轻量久坐伸懒腰提醒；
- 安静模式维持指定持续动作循环，不触发自动随机与悬停微交互。
"""

from __future__ import annotations

import random
from typing import Collection, Optional

from .actions import tagged, Action, ActionCatalog, HOVER_KEYS, QUIET_LOOP_RANGES, REMINDER_KEYS
from .texts import ACTION_BUBBLE_VARIANTS

FREQUENCY_RANGES: dict[str, tuple[int, int]] = {
    "quiet": (90000, 180000),
    "normal": (45000, 90000),
    "active": (15000, 30000),
}

IDLE_MIN_MS, IDLE_MAX_MS = FREQUENCY_RANGES["normal"]
HOVER_COOLDOWN_MS = 30000
RAPID_CLICK_WINDOW_MS = 3000
RAPID_CLICK_COUNT = 3
NIGHT_PREFERRED_KEYS = tagged("night")


class Controller:
    def __init__(
        self,
        catalog: ActionCatalog,
        rng: Optional[random.Random] = None,
        idle_min_ms: Optional[int] = None,
        idle_max_ms: Optional[int] = None,
        frequency: str = "normal",
        reminder_minutes: int = 0,
    ) -> None:
        self.catalog = catalog
        self._rng = rng or random.Random()
        self.frequency = frequency if frequency in FREQUENCY_RANGES else "normal"
        if idle_min_ms is not None and idle_max_ms is not None:
            if idle_min_ms <= 0 or idle_max_ms < idle_min_ms:
                raise ValueError("待机等待时间范围无效")
            self._idle_min_ms = int(idle_min_ms)
            self._idle_max_ms = int(idle_max_ms)
        else:
            self._idle_min_ms, self._idle_max_ms = FREQUENCY_RANGES[self.frequency]

        self.current: Action = catalog.idle
        self.last_random_key: str = ""
        self.planned_next_key: Optional[str] = None
        self.next_random_at: int = 0
        self.quiet_mode: bool = False
        self.quiet_key: str = "idle"
        self.quiet_looping: bool = False
        self.last_hover_at: int = -HOVER_COOLDOWN_MS
        self.reminder_minutes: int = int(reminder_minutes) if reminder_minutes in (0, 45, 60) else 0
        self.next_reminder_at: int = 0
        self._reminder_cursor: int = 0
        self._recent_clicks: list[int] = []

    @property
    def is_idle(self) -> bool:
        return self.current.is_idle

    @property
    def is_looping(self) -> bool:
        """当前是否需要循环播放：普通模式的端坐，或安静模式维持的持续动作。"""
        if self.quiet_mode:
            return self.quiet_looping
        return self.is_idle

    @property
    def quiet_loop_range(self) -> tuple[int, int]:
        """安静模式持续动作的循环帧范围（闭区间）。"""
        return QUIET_LOOP_RANGES.get(self.quiet_key, (0, 95))

    def set_frequency(self, frequency: str, now_ms: int) -> None:
        if frequency not in FREQUENCY_RANGES:
            raise ValueError("未知频率档位：%s" % frequency)
        self.frequency = frequency
        self._idle_min_ms, self._idle_max_ms = FREQUENCY_RANGES[frequency]
        if self.is_idle and not self.quiet_mode:
            self._schedule(now_ms)

    def set_reminder(self, minutes: int, now_ms: int) -> None:
        self.reminder_minutes = int(minutes) if minutes in (0, 45, 60) else 0
        self.schedule_next_reminder(now_ms)

    def schedule_next_reminder(self, now_ms: int) -> None:
        if self.reminder_minutes > 0:
            self.next_reminder_at = now_ms + self.reminder_minutes * 60 * 1000
        else:
            self.next_reminder_at = 0

    def is_reminder_due(self, now_ms: int) -> bool:
        return (
            self.reminder_minutes > 0
            and self.next_reminder_at > 0
            and now_ms >= self.next_reminder_at
        )

    def pick_reminder_action(self, exclude_keys: Collection[str] = ()) -> Optional[Action]:
        """在可用的久坐/喝水提醒动作之间轮换（如 stretch / drink-water）。"""
        excluded = set(exclude_keys)
        available = [
            self.catalog.get(k)
            for k in REMINDER_KEYS
            if k not in excluded and self.catalog.get(k) is not None
        ]
        if not available:
            return None
        chosen = available[self._reminder_cursor % len(available)]
        self._reminder_cursor += 1
        return chosen

    def pick_click_action(self, now_ms: int, exclude_keys: Collection[str] = ()) -> Action:
        """左键点击交互：3 秒内连点 3 次若存在 startled 触发炸毛彩蛋；否则常规随机。"""
        excluded = set(exclude_keys)
        self._recent_clicks = [t for t in self._recent_clicks if now_ms - t <= RAPID_CLICK_WINDOW_MS]
        self._recent_clicks.append(now_ms)
        if len(self._recent_clicks) >= RAPID_CLICK_COUNT:
            startled = self.catalog.get("startled")
            if startled is not None and startled.key not in excluded:
                self._recent_clicks.clear()
                return startled
        if self.is_idle:
            petted = self.catalog.get("petted")
            if petted is not None and petted.key not in excluded and self.last_random_key != "petted":
                return petted
        return self.pick_random(exclude_keys=exclude_keys)

    def start(self, now_ms: int) -> None:
        """窗口首次显示：普通模式从端坐开始计时；安静模式回到持续动作。"""
        self.schedule_next_reminder(now_ms)
        if self.quiet_mode:
            self._enter_quiet_loop()
        else:
            self._go_idle(now_ms)

    def _schedule(self, now_ms: int) -> None:
        self.next_random_at = now_ms + self._rng.randint(self._idle_min_ms, self._idle_max_ms)

    def postpone_random(self, now_ms: int) -> None:
        """资源加载失败或拖拽中推后下一次随机，防止死循环重试。"""
        self.planned_next_key = None
        self._schedule(now_ms)

    def _go_idle(self, now_ms: int) -> None:
        self.current = self.catalog.idle
        self.quiet_looping = False
        self.planned_next_key = None
        self._schedule(now_ms)

    def _enter_quiet_loop(self) -> Action:
        action = self.catalog.get(self.quiet_key) or self.catalog.idle
        self.current = action
        self.quiet_looping = True
        self.planned_next_key = None
        return action

    def pick_random(
        self,
        exclude_keys: Collection[str] = (),
        hour: Optional[int] = None,
        night_mode_auto: bool = False,
    ) -> Action:
        excluded = set(exclude_keys)
        pool = [
            a
            for a in self.catalog.random_pool
            if a.key != self.last_random_key and a.key not in excluded
        ]
        if not self.is_idle:
            pool = [a for a in pool if a.key != self.current.key]
        if not pool:
            pool = [a for a in self.catalog.random_pool if a.key not in excluded]
        if not pool:
            return self.catalog.idle
        # 深夜作息感知（23:00~05:59）：提高安静/打盹/蜷睡动作权重
        if night_mode_auto and hour is not None and (hour >= 23 or hour < 6):
            night_pool = [
                a for a in self.catalog if a.key in NIGHT_PREFERRED_KEYS
                and a.key not in excluded and a.key not in (self.last_random_key, self.current.key)
            ]
            if night_pool and self._rng.random() < 0.7:
                return self._rng.choice(night_pool)
        weights = [a.spec.get("weight", 1) for a in pool]
        if len(set(weights)) > 1:
            return self._rng.choices(pool, weights=weights)[0]
        return self._rng.choice(pool)

    def plan_next_random(
        self,
        exclude_keys: Collection[str] = (),
        hour: Optional[int] = None,
        night_mode_auto: bool = False,
        prefer_working: bool = False,
    ) -> Optional[Action]:
        """提前 2~3 秒锁定下一次待机随机动作，便于后台静默预热帧包。"""
        excluded = set(exclude_keys)
        if self.planned_next_key:
            existing = self.catalog.get(self.planned_next_key)
            if existing is not None and not existing.is_idle and existing.key not in excluded:
                return existing
            self.planned_next_key = None
        if (
            prefer_working
            and self.last_random_key != "working"
            and "working" not in excluded
            and self.catalog.has("working")
            and self._rng.random() < 0.45
        ):
            action = self.catalog.get("working")
        else:
            action = self.pick_random(
                exclude_keys=excluded, hour=hour, night_mode_auto=night_mode_auto
            )
        if action is not None and not action.is_idle:
            self.planned_next_key = action.key
            return action
        return None

    def pick_bubble_text(self, action: Action) -> str:
        """为动作挑选气泡文案（支持多变体随机台词，避免长期单一重复）。"""
        if not action.bubble:
            return ""
        variants = ACTION_BUBBLE_VARIANTS.get(action.key)
        if variants:
            return self._rng.choice(variants)
        return action.bubble

    def pick_hover_action(self, now_ms: int, exclude_keys: Collection[str] = ()) -> Optional[Action]:
        """鼠标悬停微交互：仅在普通待机且冷却结束后触发。"""
        if self.quiet_mode or not self.is_idle:
            return None
        if now_ms - self.last_hover_at < HOVER_COOLDOWN_MS:
            return None
        excluded = set(exclude_keys)
        candidates = [
            self.catalog.get(k)
            for k in HOVER_KEYS
            if k not in excluded and self.catalog.get(k) is not None
        ]
        if not candidates:
            return None
        self.last_hover_at = now_ms
        return self._rng.choice(candidates)

    def _enter_action(self, action: Action) -> Action:
        self.current = action
        self.last_random_key = action.key
        self.quiet_looping = False
        self.planned_next_key = None
        return action

    def trigger_random(
        self,
        now_ms: int,
        action: Optional[Action] = None,
        exclude_keys: Collection[str] = (),
    ) -> Action:
        if action is None:
            action = self.pick_random(exclude_keys=exclude_keys)
        if action.is_idle:
            self._go_idle(now_ms)
            return action
        return self._enter_action(action)

    def trigger(self, key: str, now_ms: int) -> Action:
        action = self.catalog.get(key)
        if action is None:
            raise KeyError("未知动作：%s" % key)
        if self.quiet_mode:
            return self._enter_action(action)
        if action.is_idle:
            self._go_idle(now_ms)
            return action
        return self._enter_action(action)

    def due_random(self, now_ms: int, exclude_keys: Collection[str] = ()) -> Optional[Action]:
        if now_ms < 0:
            raise ValueError("时间不能为负")
        if self.quiet_mode:
            return None
        if not self.is_idle or now_ms < self.next_random_at:
            return None
        return self.trigger_random(now_ms, exclude_keys=exclude_keys)

    def set_quiet(self, enabled: bool, now_ms: int, key: Optional[str] = None) -> Action:
        if now_ms < 0:
            raise ValueError("时间不能为负")
        if enabled:
            target_key = self.quiet_key if key is None else key
            if target_key not in QUIET_LOOP_RANGES:
                raise KeyError("不支持的安静模式动作：%s" % target_key)
            self.quiet_mode = True
            self.quiet_key = target_key
            return self._enter_quiet_loop()
        was_looping = self.quiet_mode and self.quiet_looping
        self.quiet_mode = False
        self.quiet_looping = False
        if was_looping or self.is_idle:
            self._go_idle(now_ms)
        return self.current

    def should_stroll(self):
        return self._rng.random() < 0.15

    def stroll_distance(self):
        return self._rng.randint(120, 260)

    def can_interrupt(self, kind):
        # 用户操作、落地和自然结束始终优先于自动行为。
        if kind in ("auto", "reminder", "hover", "sleep") and not self.is_looping:
            return self.current.spec.get("interruptible", True)
        return True

    def next_key(self, exclude_keys=()):
        if self.quiet_mode:
            return self.quiet_key
        key = self.current.successor
        if key and self.catalog.has(key) and key not in exclude_keys:
            return key
        return self.catalog.idle.key

    def finish_action(self, now_ms: int, exclude_keys: Collection[str] = ()) -> Action:
        """当前动作播放结束：按自然动作链衔接（打盹/蜷睡→醒来，被拎起→落地），其余回到端坐或安静持续动作。"""
        if self.quiet_mode:
            return self._enter_quiet_loop()
        target = self.catalog.get(self.next_key(exclude_keys))
        if not target.is_idle:
            self.current = target
            self.quiet_looping = False
            return target
        self._go_idle(now_ms)
        return self.current

    def reset_idle(self, now_ms: int) -> Action:
        if self.quiet_mode:
            return self._enter_quiet_loop()
        self._go_idle(now_ms)
        return self.current
