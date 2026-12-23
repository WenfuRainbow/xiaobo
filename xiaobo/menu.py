"""右键菜单与托盘菜单的结构定义（纯数据，便于离线测试）。

win32 层只负责把这份结构翻译成 Win32 菜单并返回被点中的命令 id。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import List, Optional, Sequence, Tuple, Union

from .actions import ActionCatalog, GROUPS

CMD_RANDOM = 1000
CMD_ACTION_BASE = 1100
CMD_RESET = 1200
CMD_TOPMOST = 1201
CMD_AUTOSTART = 1202
CMD_HIDE = 1203
CMD_ABOUT = 1204
CMD_EXIT = 1205
CMD_TOGGLE = 1206


@dataclass(frozen=True)
class MenuItem:
    id: int
    label: str
    checked: bool = False
    enabled: bool = True


@dataclass(frozen=True)
class MenuSeparator:
    pass


@dataclass(frozen=True)
class SubMenu:
    label: str
    items: Tuple["MenuEntry", ...]


MenuEntry = Union[MenuItem, MenuSeparator, SubMenu]

SEP = MenuSeparator()


def action_command_id(index: int) -> int:
    return CMD_ACTION_BASE + int(index)


def action_index_from_command(cmd_id: int, count: int) -> Optional[int]:
    """命令 id 对应到动作下标（0..count-1）；不是动作命令时返回 None。"""
    offset = cmd_id - CMD_ACTION_BASE
    if 0 <= offset < count:
        return offset
    return None


def _manual_action_items(catalog: ActionCatalog) -> Tuple[MenuEntry, ...]:
    """「手动触发动作」子菜单：24 条动作全部列出，按编号顺序并用分隔线分组。"""
    by_key = {action.key: action for action in catalog}
    entries: List[MenuEntry] = []
    first = True
    for _title, keys in GROUPS:
        if not first:
            entries.append(SEP)
        first = False
        for key in keys:
            action = by_key[key]
            index = catalog.index_of(key)
            entries.append(MenuItem(action_command_id(index), action.menu_label))
    return tuple(entries)


def _manual_submenu(catalog: ActionCatalog) -> SubMenu:
    return SubMenu("手动触发动作（%d）" % len(catalog), _manual_action_items(catalog))


def build_pet_menu(catalog: ActionCatalog, always_on_top: bool, autostart: bool) -> Tuple[MenuEntry, ...]:
    """桌宠窗口的右键菜单。"""
    return (
        MenuItem(CMD_RANDOM, "随机来一个动作"),
        SEP,
        _manual_submenu(catalog),
        SEP,
        MenuItem(CMD_RESET, "回到右下角"),
        MenuItem(CMD_TOPMOST, "始终置顶", checked=always_on_top),
        MenuItem(CMD_AUTOSTART, "开机自动启动", checked=autostart),
        SEP,
        MenuItem(CMD_HIDE, "隐藏小波"),
        MenuItem(CMD_ABOUT, "关于小波"),
        MenuItem(CMD_EXIT, "退出小波"),
    )


def build_tray_menu(
    catalog: ActionCatalog,
    always_on_top: bool,
    autostart: bool,
    visible: bool,
) -> Tuple[MenuEntry, ...]:
    """托盘图标的右键菜单。"""
    toggle_label = "隐藏小波" if visible else "显示小波"
    return (
        MenuItem(CMD_TOGGLE, toggle_label),
        MenuItem(CMD_RANDOM, "随机来一个动作"),
        _manual_submenu(catalog),
        SEP,
        MenuItem(CMD_RESET, "回到右下角"),
        MenuItem(CMD_TOPMOST, "始终置顶", checked=always_on_top),
        MenuItem(CMD_AUTOSTART, "开机自动启动", checked=autostart),
        SEP,
        MenuItem(CMD_ABOUT, "关于小波"),
        MenuItem(CMD_EXIT, "退出小波"),
    )


def iter_items(entries: Sequence[MenuEntry]):
    """深度遍历所有 MenuItem（测试与菜单转换用）。"""
    for entry in entries:
        if isinstance(entry, SubMenu):
            yield from iter_items(entry.items)
        elif isinstance(entry, MenuItem):
            yield entry
