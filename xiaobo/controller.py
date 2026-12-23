"""小波的动作状态机（纯逻辑，不依赖窗口和真实时钟，方便测试）。

规则：
- 端坐待机 8～20 秒后，从挂机动作池（11 个安静日常动作）里随机挑一个表演；
- 刚随机过的动作下一轮不会再被随机选中，手动刚播过的动作也会避开；
- 动作播完（由播放层根据帧时长判断）回到端坐，并重新计时；
- 24 个动作都可以手动触发（其中 12 个道具/大动作只能手动）；手动选「端坐」会重新计时。
"""

from __future__ import annotations

import random
from typing import Optional

from .actions import Action, ActionCatalog

IDLE_MIN_MS = 8000
IDLE_MAX_MS = 20000


class Controller:
    def __init__(
        self,
        catalog: ActionCatalog,
        rng: Optional[random.Random] = None,
        idle_min_ms: int = IDLE_MIN_MS,
        idle_max_ms: int = IDLE_MAX_MS,
    ) -> None:
        if idle_min_ms <= 0 or idle_max_ms < idle_min_ms:
            raise ValueError("待机等待时间范围无效")
        self.catalog = catalog
        self._rng = rng or random.Random()
        self._idle_min_ms = int(idle_min_ms)
        self._idle_max_ms = int(idle_max_ms)
        self.current: Action = catalog.idle
        self.last_random_key: str = ""
        self.next_random_at: int = 0

    @property
    def is_idle(self) -> bool:
        return self.current.is_idle

    def start(self, now_ms: int) -> None:
        """窗口首次显示：从端坐开始并安排第一次随机动作。"""
        self._go_idle(now_ms)

    def _schedule(self, now_ms: int) -> None:
        self.next_random_at = now_ms + self._rng.randint(self._idle_min_ms, self._idle_max_ms)

    def _go_idle(self, now_ms: int) -> None:
        self.current = self.catalog.idle
        self._schedule(now_ms)

    def pick_random(self) -> Action:
        pool = [a for a in self.catalog.random_pool if a.key != self.last_random_key]
        if not self.is_idle:
            pool = [a for a in pool if a.key != self.current.key]
        if not pool:
            pool = list(self.catalog.random_pool)
        return self._rng.choice(pool)

    def _enter_action(self, action: Action) -> Action:
        self.current = action
        self.last_random_key = action.key
        return action

    def trigger_random(self, now_ms: int, action: Optional[Action] = None) -> Action:
        """立刻随机表演一个动作（用于定时到点、左键点击、菜单「随机」）。

        ``action`` 可传入 :meth:`pick_random` 预先选好的动作，避免调用方为了先加载帧包
        而重复抽取随机数。
        """
        if action is None:
            action = self.pick_random()
        return self._enter_action(action)

    def trigger(self, key: str, now_ms: int) -> Action:
        """手动触发指定动作（菜单里选 24 个动作之一）。"""
        action = self.catalog.get(key)
        if action is None:
            raise KeyError("未知动作：%s" % key)
        if action.is_idle:
            self._go_idle(now_ms)
            return action
        return self._enter_action(action)

    def due_random(self, now_ms: int) -> Optional[Action]:
        """由定时器调用：还处于端坐且到时间了，就随机开始一个动作。"""
        if now_ms < 0:
            raise ValueError("时间不能为负")
        if not self.is_idle or now_ms < self.next_random_at:
            return None
        return self.trigger_random(now_ms)

    def finish_action(self, now_ms: int) -> Action:
        """当前动作播放结束：回到端坐并重新计时。"""
        self._go_idle(now_ms)
        return self.current

    def reset_idle(self, now_ms: int) -> Action:
        """隐藏 / 重新显示时回到端坐并重新计时。"""
        self._go_idle(now_ms)
        return self.current
