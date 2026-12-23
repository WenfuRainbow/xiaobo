"""动作目录：读取 assets/actions.json 里的 24 条动作素材信息。"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Optional

# 右键菜单里的分组（保持素材编号顺序，键必须覆盖全部动作）
GROUPS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("基础", ("idle", "sleep-wake")),
    (
        "日常小动作",
        (
            "meow",
            "paw-wave",
            "stretch",
            "wash-face",
            "head-tilt",
            "kneading",
            "roll-over",
            "pounce-play",
            "yawn",
            "shake-head",
        ),
    ),
    (
        "其他动作",
        ("making", "milestone", "waking", "working", "connecting", "waiting"),
    ),
    (
        "新增动作",
        ("scratch-ear", "sniff-camera", "reach-paw", "chase-tail", "loaf-rest", "airplane-ears"),
    ),
)

# 挂机时自动随机的动作：只挑安静、自然、不带道具和镜头突变的日常动作。
# 其余动作（道具/剧情类、镜头贴脸、大动作互动）只能从「手动触发动作」菜单触发。
# 注意：这里按动作编号升序排列。
AMBIENT_KEYS: tuple[str, ...] = (
    "meow",
    "stretch",
    "wash-face",
    "head-tilt",
    "kneading",
    "yawn",
    "sleep-wake",
    "waking",
    "scratch-ear",
    "loaf-rest",
    "airplane-ears",
)

EXPECTED_ACTION_COUNT = 24
IDLE_KEY = "idle"

# 安静模式可维持的持续动作：(key, 菜单标签, 循环帧范围)。
# 帧范围为闭区间 [start, end]，取动作中段姿态最稳定的片段做循环，
# 避开每个视频开头的预备和结尾的收势，让安静模式下一直保持同一个状态。
# 打盹 / 趴下休息用单帧静止：闭眼或眯眼时眼周细微抖动在短循环里会被放大成
# 「眼睛一直抽搐」，固定一帧可以彻底避免；忙一会儿保留敲键盘的循环。
QUIET_ACTIONS: tuple[tuple[str, str, tuple[int, int]], ...] = (
    ("idle", "端坐", (0, 95)),
    ("working", "忙一会儿", (45, 53)),
    ("sleep-wake", "打盹", (55, 55)),
    ("loaf-rest", "趴下休息", (55, 55)),
)
QUIET_LOOP_RANGES: dict[str, tuple[int, int]] = {
    key: loop_range for key, _label, loop_range in QUIET_ACTIONS
}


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
    def is_idle(self) -> bool:
        return self.key == IDLE_KEY

    @property
    def menu_label(self) -> str:
        """菜单里显示的标签，例如「01 端坐（待机）」。"""
        if self.is_idle:
            return "%02d %s（待机）" % (self.num, self.label)
        return "%02d %s" % (self.num, self.label)


class ActionCatalog:
    """24 条动作的只读索引。"""

    def __init__(self, actions: Iterable[Action]) -> None:
        items = tuple(actions)
        if len(items) != EXPECTED_ACTION_COUNT:
            raise ValueError(
                "actions.json 应有 %d 条动作，实际 %d 条" % (EXPECTED_ACTION_COUNT, len(items))
            )
        keys = [a.key for a in items]
        if len(set(keys)) != len(keys):
            raise ValueError("动作 key 有重复：%s" % keys)
        if len({a.num for a in items}) != len(items):
            raise ValueError("动作编号有重复")
        if IDLE_KEY not in keys:
            raise ValueError("缺少 idle 动作")
        grouped = [k for _title, group in GROUPS for k in group]
        if sorted(grouped) != sorted(keys):
            raise ValueError("GROUPS 分组与动作列表不一致")
        unknown_ambient = [k for k in AMBIENT_KEYS if k not in keys]
        if unknown_ambient:
            raise ValueError("AMBIENT_KEYS 包含未知动作：%s" % unknown_ambient)
        if len(set(AMBIENT_KEYS)) != len(AMBIENT_KEYS):
            raise ValueError("AMBIENT_KEYS 有重复")
        if IDLE_KEY in AMBIENT_KEYS:
            raise ValueError("AMBIENT_KEYS 不应包含待机动作 idle")
        quiet_keys = [k for k, _label, _range in QUIET_ACTIONS]
        unknown_quiet = [k for k in quiet_keys if k not in keys]
        if unknown_quiet:
            raise ValueError("QUIET_ACTIONS 包含未知动作：%s" % unknown_quiet)
        if len(set(quiet_keys)) != len(quiet_keys):
            raise ValueError("QUIET_ACTIONS 有重复")
        for key, _label, (start, end) in QUIET_ACTIONS:
            if start < 0 or end < start or end >= 96:
                raise ValueError("QUIET_ACTIONS 循环帧范围无效：%s %s" % (key, (start, end)))

        self.actions: tuple[Action, ...] = tuple(sorted(items, key=lambda a: a.num))
        self._by_key = {a.key: a for a in self.actions}
        self._by_num = {a.num: a for a in self.actions}

    def __len__(self) -> int:
        return len(self.actions)

    def __iter__(self):
        return iter(self.actions)

    @property
    def idle(self) -> Action:
        return self._by_key[IDLE_KEY]

    @property
    def random_pool(self) -> tuple[Action, ...]:
        """自动随机动作的候选：只包含挂机动作池（AMBIENT_KEYS）里的动作。"""
        ambient = set(AMBIENT_KEYS)
        return tuple(a for a in self.actions if a.key in ambient)

    @property
    def manual_only_pool(self) -> tuple[Action, ...]:
        """不会自动随机、只能手动触发的动作。"""
        ambient = set(AMBIENT_KEYS)
        return tuple(a for a in self.actions if not a.is_idle and a.key not in ambient)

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
