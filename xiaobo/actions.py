"""动作目录：动态读取 assets/actions.json 里的动作素材信息（不硬编码数量，随时可扩展）。"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Optional

# 构建工具与运行时共享同一份动作定义。缺少素材的预留项不会进入菜单。
IDLE_KEY = "idle"
WALK_KEY = "walk"
BEHAVIORS = json.loads(
    (Path(__file__).resolve().parents[1] / "assets" / "behaviors.json").read_text(encoding="utf-8")
)


def tagged(tag: str) -> tuple[str, ...]:
    return tuple(k for k, spec in BEHAVIORS.items() if tag in spec.get("tags", ()))


_titles = dict.fromkeys(
    spec.get("group", "更多动作")
    for spec in sorted(BEHAVIORS.values(), key=lambda b: b.get("group_order", 100))
)
GROUPS = tuple(
    (title, tuple(k for k, spec in BEHAVIORS.items() if spec.get("group", "更多动作") == title))
    for title in _titles
)
AMBIENT_KEYS = tagged("ambient")
HOVER_KEYS = tagged("hover")
REMINDER_KEYS = tagged("reminder")
WALK_LOOP_RANGE = tuple(BEHAVIORS[WALK_KEY]["loop"])
QUIET_ACTIONS = tuple(
    (key, spec["label"], tuple(spec["quiet"]))
    for key, spec in sorted(BEHAVIORS.items(), key=lambda pair: pair[1].get("quiet_order", 100))
    if "quiet" in spec
)
QUIET_LOOP_RANGES = {key: bounds for key, _, bounds in QUIET_ACTIONS}


@dataclass(frozen=True)
class Action:
    """一条动作素材。"""

    key: str
    num: int
    file: str
    label: str
    bubble: str
    aliases: tuple[str, ...] = ()

    @property
    def spec(self) -> dict:
        return BEHAVIORS.get(self.key, {})

    @property
    def successor(self) -> Optional[str]:
        return self.spec.get("next")

    @property
    def is_idle(self) -> bool:
        return self.key == IDLE_KEY

    @property
    def menu_label(self) -> str:
        """菜单里显示的标签（去掉内部开发编号）。"""
        if self.is_idle:
            return "%s（待机）" % self.label
        return self.label


class ActionCatalog:
    """动作只读索引（动态支持任意数量动作，不写死 24 个）。"""

    def __init__(self, actions: Iterable[Action]) -> None:
        items = tuple(actions)
        if not items:
            raise ValueError("actions.json 不能为空")
        keys = [a.key for a in items]
        if len(set(keys)) != len(keys):
            raise ValueError("动作 key 有重复：%s" % keys)
        if len({a.num for a in items}) != len(items):
            raise ValueError("动作编号有重复")
        if IDLE_KEY not in keys:
            raise ValueError("缺少 idle 动作")
        if len(set(AMBIENT_KEYS)) != len(AMBIENT_KEYS):
            raise ValueError("AMBIENT_KEYS 有重复")
        if IDLE_KEY in AMBIENT_KEYS:
            raise ValueError("AMBIENT_KEYS 不应包含待机动作 idle")
        quiet_keys = [k for k, _label, _range in QUIET_ACTIONS]
        if len(set(quiet_keys)) != len(quiet_keys):
            raise ValueError("QUIET_ACTIONS 有重复")
        for key, _label, (start, end) in QUIET_ACTIONS:
            if start < 0 or end < start:
                raise ValueError("QUIET_ACTIONS 循环帧范围无效：%s %s" % (key, (start, end)))

        for action in items:
            weight = action.spec.get("weight", 1)
            if not isinstance(weight, (int, float)) or not 0 < weight <= 1e6:
                raise ValueError("动作权重无效：" + action.key)
            path = Path(action.file)
            if path.is_absolute() or path.drive or ".." in path.parts:
                raise ValueError("帧包路径必须位于 assets 下")
        self.actions: tuple[Action, ...] = tuple(sorted(items, key=lambda a: a.num))
        self._by_key = {a.key: a for a in self.actions}
        self._by_num = {a.num: a for a in self.actions}

    def __len__(self) -> int:
        return len(self.actions)

    def __iter__(self):
        return iter(self.actions)

    def has(self, key: str) -> bool:
        return key in self._by_key

    @property
    def idle(self) -> Action:
        return self._by_key[IDLE_KEY]

    @property
    def random_pool(self) -> tuple[Action, ...]:
        """自动随机动作的候选：AMBIENT_KEYS 中当前已安装素材的交集。"""
        ambient = set(AMBIENT_KEYS)
        return tuple(a for a in self.actions if a.key in ambient)

    @property
    def manual_only_pool(self) -> tuple[Action, ...]:
        """不会自动随机、只能手动触发的动作。"""
        ambient = set(AMBIENT_KEYS)
        return tuple(a for a in self.actions if not a.is_idle and a.key not in ambient)

    @property
    def quiet_actions(self) -> tuple[tuple[str, str, tuple[int, int]], ...]:
        """当前素材库中可用的安静模式持续动作。"""
        return tuple(item for item in QUIET_ACTIONS if item[0] in self._by_key)

    @property
    def menu_groups(self) -> tuple[tuple[str, tuple[Action, ...]], ...]:
        """按预设分组返回实际存在的动作；未在预设分组里的扩展动作自动归入「更多动作」。"""
        result = []
        placed = set()
        for title, keys in GROUPS:
            group_actions = tuple(self._by_key[k] for k in keys if k in self._by_key)
            if group_actions:
                result.append((title, group_actions))
                placed.update(a.key for a in group_actions)
        extras = tuple(a for a in self.actions if a.key not in placed)
        if extras:
            result.append(("更多动作", extras))
        return tuple(result)

    def get(self, key: str) -> Optional[Action]:
        return self._by_key.get(key)

    def by_number(self, num: int) -> Optional[Action]:
        return self._by_num.get(num)

    def index_of(self, key: str) -> int:
        for i, action in enumerate(self.actions):
            if action.key == key:
                return i
        return -1


def load_catalog(assets_dir: Path) -> ActionCatalog:
    """从 assets/actions.json 载入动作目录。"""
    path = Path(assets_dir) / "actions.json"
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, list):
        raise ValueError("actions.json 格式不正确：应为列表")
    actions = []
    for item in raw:
        actions.append(
            Action(
                key=str(item["key"]),
                num=int(item["num"]),
                file=str(item["file"]),
                label=str(item["label"]),
                bubble=str(item.get("bubble", "")),
                aliases=tuple(str(a) for a in item.get("aliases", ())),
            )
        )
    return ActionCatalog(actions)
