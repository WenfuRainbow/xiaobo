"""右键菜单与托盘菜单的结构定义（纯数据，便于离线测试）。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import List, Optional, Sequence, Tuple, Union

from .actions import ActionCatalog, QUIET_ACTIONS

CMD_RANDOM = 1000
CMD_ACTION_BASE = 1100
CMD_RESET = 1200
CMD_TOPMOST = 1201
CMD_AUTOSTART = 1202
CMD_HIDE = 1203
CMD_ABOUT = 1204
CMD_EXIT = 1205
CMD_TOGGLE = 1206
CMD_QUIET_OFF = 1207
CMD_QUIET_BASE = 1210

# 外观与防打扰设置命令
CMD_OPACITY_100 = 1300
CMD_OPACITY_75 = 1301
CMD_OPACITY_50 = 1302
CMD_SCALE_75 = 1310
CMD_SCALE_100 = 1311
CMD_SCALE_125 = 1312
CMD_FREQ_QUIET = 1320
CMD_FREQ_NORMAL = 1321
CMD_FREQ_ACTIVE = 1322
CMD_SHOW_BUBBLES = 1330
CMD_CLICK_THROUGH = 1331
CMD_AUTO_HIDE_FULLSCREEN = 1332
CMD_REMINDER_0 = 1340
CMD_REMINDER_45 = 1341
CMD_REMINDER_60 = 1342
CMD_SETTINGS = 1350
CMD_SOUND = 1351
CMD_NIGHT_MODE = 1352
CMD_ACTIVITY_COMPANION = 1353
CMD_AUTO_STROLL = 1354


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
    offset = cmd_id - CMD_ACTION_BASE
    if 0 <= offset < count:
        return offset
    return None


def quiet_command_id(index: int) -> int:
    return CMD_QUIET_BASE + int(index)


def quiet_index_from_command(cmd_id: int, count: int) -> Optional[int]:
    offset = cmd_id - CMD_QUIET_BASE
    if 0 <= offset < count:
        return offset
    return None


def _manual_submenu(catalog: ActionCatalog) -> SubMenu:
    """按用户心智动态分为二级子菜单，新增动作自动归组显示。"""
    group_menus: List[MenuEntry] = []
    for title, group_actions in catalog.menu_groups:
        items = tuple(
            MenuItem(action_command_id(catalog.index_of(action.key)), action.menu_label)
            for action in group_actions
        )
        group_menus.append(SubMenu(title, items))
    return SubMenu("手动触发动作（%d）" % len(catalog), tuple(group_menus))


def _quiet_submenu(catalog: ActionCatalog, quiet_key: str) -> SubMenu:
    entries: List[MenuEntry] = [
        MenuItem(CMD_QUIET_OFF, "关闭（正常随机）", checked=not quiet_key),
        SEP,
    ]
    for index, (key, label, _loop_range) in enumerate(QUIET_ACTIONS):
        if not catalog.has(key):
            continue
        entries.append(MenuItem(quiet_command_id(index), label, checked=quiet_key == key))
    return SubMenu("安静模式", tuple(entries))


def _settings_submenu(
    *,
    opacity: int = 100,
    scale: int = 100,
    frequency: str = "normal",
    show_bubbles: bool = True,
    click_through: bool = False,
    auto_hide_fullscreen: bool = True,
    reminder_minutes: int = 0,
    sound_enabled: bool = False,
    night_mode_auto: bool = True,
    activity_companion: bool = True,
    auto_stroll: bool = True,
) -> SubMenu:
    return SubMenu(
        "外观与防打扰",
        (
            SubMenu(
                "透明度",
                (
                    MenuItem(CMD_OPACITY_100, "100%（不透明）", checked=opacity == 100),
                    MenuItem(CMD_OPACITY_75, "75%（柔和）", checked=opacity == 75),
                    MenuItem(CMD_OPACITY_50, "50%（半透明）", checked=opacity == 50),
                ),
            ),
            SubMenu(
                "缩放大小",
                (
                    MenuItem(CMD_SCALE_75, "75%（小巧）", checked=scale == 75),
                    MenuItem(CMD_SCALE_100, "100%（标准）", checked=scale == 100),
                    MenuItem(CMD_SCALE_125, "125%（放大）", checked=scale == 125),
                ),
            ),
            SubMenu(
                "随机互动频率",
                (
                    MenuItem(CMD_FREQ_QUIET, "安静（90～180 秒）", checked=frequency == "quiet"),
                    MenuItem(CMD_FREQ_NORMAL, "适中（45～90 秒）", checked=frequency == "normal"),
                    MenuItem(CMD_FREQ_ACTIVE, "活跃（15～30 秒）", checked=frequency == "active"),
                ),
            ),
            SubMenu(
                "久坐伸懒腰提醒",
                (
                    MenuItem(CMD_REMINDER_0, "关闭", checked=reminder_minutes == 0),
                    MenuItem(CMD_REMINDER_45, "每 45 分钟", checked=reminder_minutes == 45),
                    MenuItem(CMD_REMINDER_60, "每 60 分钟", checked=reminder_minutes == 60),
                ),
            ),
            SEP,
            MenuItem(CMD_SHOW_BUBBLES, "显示动作气泡", checked=show_bubbles),
            MenuItem(CMD_SOUND, "开启轻音效", checked=sound_enabled),
            MenuItem(CMD_NIGHT_MODE, "深夜作息陪伴", checked=night_mode_auto),
            MenuItem(CMD_ACTIVITY_COMPANION, "活跃陪伴与离开打盹", checked=activity_companion),
            MenuItem(CMD_AUTO_STROLL, "任务栏偶尔散步", checked=auto_stroll),
            MenuItem(CMD_CLICK_THROUGH, "鼠标穿透并锁定位置 (Ctrl+Alt+L)", checked=click_through),
            MenuItem(CMD_AUTO_HIDE_FULLSCREEN, "全屏/投屏时自动隐藏", checked=auto_hide_fullscreen),
        ),
    )


def build_pet_menu(
    catalog: ActionCatalog,
    always_on_top: bool,
    autostart: bool,
    quiet_key: str = "",
    *,
    opacity: int = 100,
    scale: int = 100,
    frequency: str = "normal",
    show_bubbles: bool = True,
    click_through: bool = False,
    auto_hide_fullscreen: bool = True,
    reminder_minutes: int = 0,
    sound_enabled: bool = False,
    night_mode_auto: bool = True,
    activity_companion: bool = True,
    auto_stroll: bool = True,
) -> Tuple[MenuEntry, ...]:
    """桌宠窗口的右键菜单。"""
    return (
        MenuItem(CMD_RANDOM, "随机来一个动作"),
        _quiet_submenu(catalog, quiet_key),
        _manual_submenu(catalog),
        SEP,
        _settings_submenu(
            opacity=opacity,
            scale=scale,
            frequency=frequency,
            show_bubbles=show_bubbles,
            click_through=click_through,
            auto_hide_fullscreen=auto_hide_fullscreen,
            reminder_minutes=reminder_minutes,
            sound_enabled=sound_enabled,
            night_mode_auto=night_mode_auto,
            activity_companion=activity_companion,
            auto_stroll=auto_stroll,
        ),
        MenuItem(CMD_SETTINGS, "偏好设置…"),
        MenuItem(CMD_RESET, "回到右下角"),
        MenuItem(CMD_TOPMOST, "始终置顶", checked=always_on_top),
        MenuItem(CMD_AUTOSTART, "开机自动启动", checked=autostart),
        SEP,
        MenuItem(CMD_HIDE, "隐藏小波 (Ctrl+Alt+X)"),
        MenuItem(CMD_ABOUT, "关于小波"),
        MenuItem(CMD_EXIT, "退出小波"),
    )


def build_tray_menu(
    catalog: ActionCatalog,
    always_on_top: bool,
    autostart: bool,
    visible: bool,
    quiet_key: str = "",
    *,
    opacity: int = 100,
    scale: int = 100,
    frequency: str = "normal",
    show_bubbles: bool = True,
    click_through: bool = False,
    auto_hide_fullscreen: bool = True,
    reminder_minutes: int = 0,
    sound_enabled: bool = False,
    night_mode_auto: bool = True,
    activity_companion: bool = True,
    auto_stroll: bool = True,
) -> Tuple[MenuEntry, ...]:
    """托盘图标的右键菜单。"""
    toggle_label = "隐藏小波 (Ctrl+Alt+X)" if visible else "显示小波 (Ctrl+Alt+X)"
    return (
        MenuItem(CMD_TOGGLE, toggle_label),
        MenuItem(CMD_RANDOM, "随机来一个动作"),
        _quiet_submenu(catalog, quiet_key),
        _manual_submenu(catalog),
        SEP,
        _settings_submenu(
            opacity=opacity,
            scale=scale,
            frequency=frequency,
            show_bubbles=show_bubbles,
            click_through=click_through,
            auto_hide_fullscreen=auto_hide_fullscreen,
            reminder_minutes=reminder_minutes,
            sound_enabled=sound_enabled,
            night_mode_auto=night_mode_auto,
            activity_companion=activity_companion,
            auto_stroll=auto_stroll,
        ),
        MenuItem(CMD_SETTINGS, "偏好设置…"),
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
