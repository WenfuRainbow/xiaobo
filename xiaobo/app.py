"""小波桌宠主程序：把动作状态机、帧包、分层窗口、托盘与菜单串起来。"""

from __future__ import annotations

import logging
import logging.handlers
import random
from pathlib import Path
from typing import Optional

from . import actions as actions_module
from . import autostart
from . import config as config_module
from . import menu as menu_model
from . import win32 as w32
from .actions import load_catalog
from .bubbles import load_bubbles
from .controller import Controller
from .frames import FrameCache
from .render import Composer, HEIGHT, WIDTH
from .texts import (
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
)

TIMER_ID = 1
TIMER_INTERVAL_MS = 10


class XiaoboApp:
    """独立的桌面宠物应用（不依赖 OpenCode 或其它应用）。"""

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
        self.controller = Controller(self.catalog, rng)

        self.work_area = w32.get_work_area()
        self.virtual = w32.get_virtual_screen()
        self.config_dir = Path(config_dir) if config_dir else config_module.default_config_dir()
        self.config_file = self.config_dir / "config.json"
        state = config_module.load_state(self.config_file, self.work_area, self.virtual)
        self.always_on_top = bool(state["always_on_top"])
        self.x = int(state["x"])
        self.y = int(state["y"])

        self.visible = True
        self.pack = self.cache.get("idle")
        self.frame_index = 0
        self.frame_started_at = self.now()
        self.action_bubble = ""
        self.flash_text = ""
        self.flash_until = 0
        self.controller.start(self.frame_started_at)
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
            on_drag_move=self.on_drag_move,
            on_drag_end=self.on_drag_end,
            on_timer=self.on_timer,
            on_right_click=self.on_right_click,
            on_tray_click=self.on_tray_click,
            on_tray_menu=self.on_tray_menu,
            on_destroy=self.on_destroy,
            on_error=self.on_error,
        )
        self.window.set_topmost(self.always_on_top)
        try:
            self.tray = w32.TrayIcon(self.window.hwnd, icon_path, TRAY_TIP)
        except Exception as exc:  # noqa: BLE001 - 托盘不可用时桌宠仍可运行
            self.tray = None
            self.log.warning("托盘图标创建失败：%s", exc)
        self.window.set_timer(TIMER_ID, TIMER_INTERVAL_MS)
        self._paint(self.frame_started_at)
        self.window.show(activate=False)

    # ---- 时间与绘制 ----

    @property
    def quiet_mode(self) -> bool:
        """安静模式：只存在本次运行，不写入配置；重启后恢复普通随机。"""
        return self.controller.quiet_mode

    @property
    def quiet_key(self) -> str:
        """安静模式当前维持的持续动作 key；未开启时为空字符串。"""
        return self.controller.quiet_key if self.controller.quiet_mode else ""

    def now(self) -> int:
        return w32.now_ms()

    def _flash(self, text: str, duration_ms: int, now: int) -> None:
        if text not in self.bubbles:
            self.log.warning("缺少气泡资源：%s", text)
            return
        self.flash_text = text
        self.flash_until = now + int(duration_ms)

    def _paint(self, now: int) -> None:
        if self.flash_text and now < self.flash_until:
            shown = self.flash_text
        else:
            shown = self.action_bubble
        strip = self.bubbles.get(shown) if shown else None
        index = max(0, min(self.frame_index, self.pack.count - 1))
        buf = self.composer.compose(self.pack.frame(index), strip)
        self.window.paint(buf)

    def _enter_action(self, action, now: int, pack=None) -> None:
        self.pack = pack if pack is not None else self.cache.get(action.key)
        self.frame_index = 0
        self.frame_started_at = now
        self.action_bubble = action.bubble

    def _enter_quiet_loop(self, action, now: int, pack=None) -> None:
        """切到安静模式的持续动作循环：不显示常驻气泡，保持安静。"""
        self.pack = pack if pack is not None else self.cache.get(action.key)
        self.frame_index = 0
        self.frame_started_at = now
        self.action_bubble = ""

    def _finish_action(self, now: int) -> None:
        self.controller.finish_action(now)
        action = self.controller.current
        self.pack = self.cache.get(action.key)
        self.frame_index = 0
        self.frame_started_at = now
        self.action_bubble = "" if self.controller.is_looping else action.bubble

    # ---- 定时推进 ----

    def on_timer(self) -> None:
        self.tick(self.now())

    def tick(self, now: int) -> None:
        """推进动画与随机调度；每 10ms 由窗口定时器调用一次（测试可直接调用）。"""
        if not self.visible:
            return
        changed = False
        if self.flash_text and now >= self.flash_until:
            self.flash_text = ""
            changed = True
        if self.controller.is_idle and now >= self.controller.next_random_at and not self.quiet_mode:
            # 先加载帧包再切换状态，加载期间画面仍是端坐，不会出现状态与画面不一致
            action = self.controller.pick_random()
            pack = self.cache.get(action.key)
            action = self.controller.trigger_random(now, action=action)
            self._enter_action(action, now, pack=pack)
            changed = True
        if self.controller.is_looping:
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
                return
            if index != self.frame_index:
                self.frame_index = index
                changed = True
        if changed:
            self._paint(now)

    # ---- 动作触发 ----

    def trigger(self, key: str, now: Optional[int] = None, manual: bool = True):
        """手动触发指定动作（右键菜单「手动触发动作」里的 24 项）。"""
        current = self.now() if now is None else now
        if not self.visible:
            self.show(current)
        # 先加载帧包，再切换状态机：首次切换大动作的加载耗时不会让“状态已变、画面未变”
        pack = self.cache.get(key)
        action = self.controller.trigger(key, current)
        self.flash_text = ""
        if action.is_idle:
            self.pack = pack
            self.frame_index = 0
            self.frame_started_at = current
            self.action_bubble = ""
            if manual:
                self._flash(FLASH_IDLE, 1600, current)
        else:
            self._enter_action(action, current, pack=pack)
        if self.visible:
            self._paint(current)
        return action

    def trigger_random(self, now: Optional[int] = None):
        """立刻随机表演一个动作（左键点击、菜单「随机」、随机计时到点）。"""
        current = self.now() if now is None else now
        if not self.visible:
            self.show(current)
        # 先选动作并加载帧包，再写入状态机
        action = self.controller.pick_random()
        pack = self.cache.get(action.key)
        action = self.controller.trigger_random(current, action=action)
        self.flash_text = ""
        self._enter_action(action, current, pack=pack)
        if self.visible:
            self._paint(current)
        return action

    # ---- 鼠标与托盘回调 ----

    def on_click(self) -> None:
        if self.visible:
            self.trigger_random()

    def on_drag_move(self, x: int, y: int) -> None:
        cx, cy = config_module.clamp_position(x, y, self.virtual)
        self.window.move_to(cx, cy)
        self.x, self.y = cx, cy

    def on_drag_end(self, x: int, y: int) -> None:
        self.x, self.y = int(x), int(y)
        self._save_config()

    def on_right_click(self) -> None:
        x, y = w32.cursor_pos()
        entries = menu_model.build_pet_menu(
            self.catalog, self.always_on_top, autostart.is_enabled(), self.quiet_key
        )
        cmd = self._popup(entries, x, y)
        if cmd:
            self.handle_command(cmd)

    def on_tray_click(self) -> None:
        self.toggle_visible()

    def on_tray_menu(self) -> None:
        x, y = w32.cursor_pos()
        entries = menu_model.build_tray_menu(
            self.catalog, self.always_on_top, autostart.is_enabled(), self.visible, self.quiet_key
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
        self.controller.reset_idle(current)
        self.pack = self.cache.get(self.controller.current.key)
        self.frame_index = 0
        self.frame_started_at = current
        self.action_bubble = ""
        self.flash_text = ""
        self.visible = False
        self.window.hide()
        if self.tray is not None:
            self.tray.set_tip(TRAY_TIP_HIDDEN)

    def show(self, now: Optional[int] = None) -> None:
        current = self.now() if now is None else now
        self.controller.start(current)
        self.pack = self.cache.get(self.controller.current.key)
        self.frame_index = 0
        self.frame_started_at = current
        self.action_bubble = ""
        self.flash_text = ""
        self.visible = True
        # 先画好首帧再显示窗口（与启动时一致），避免显示瞬间闪出隐藏前的旧画面
        self._paint(current)
        self.window.show(activate=False)
        if self.tray is not None:
            self.tray.set_tip(TRAY_TIP)

    def toggle_visible(self, now: Optional[int] = None) -> None:
        current = self.now() if now is None else now
        if self.visible:
            self.hide(current)
        else:
            self.show(current)

    def _save_config(self) -> None:
        if not config_module.save_state(self.config_file, self.x, self.y, self.always_on_top):
            self.log.warning("保存设置失败：%s", self.config_file)

    def reset_position(self, now: Optional[int] = None) -> None:
        current = self.now() if now is None else now
        x, y = config_module.default_position(self.work_area)
        self.x, self.y = x, y
        self.window.move_to(x, y)
        self._save_config()
        self._flash(FLASH_RESET, 2000, current)
        if self.visible:
            self._paint(current)

    def toggle_topmost(self, now: Optional[int] = None) -> None:
        current = self.now() if now is None else now
        self.always_on_top = not self.always_on_top
        self.window.set_topmost(self.always_on_top)
        self._save_config()
        self._flash(FLASH_TOPMOST_ON if self.always_on_top else FLASH_TOPMOST_OFF, 2000, current)
        if self.visible:
            self._paint(current)

    def set_quiet_action(self, key: Optional[str], now: Optional[int] = None) -> None:
        """开启/切换/关闭安静模式。

        ``key`` 为持续动作 key（端坐 / 忙一会儿 / 打盹 / 趴下休息）时进入安静模式并一直循环该动作；
        为 ``None`` 时关闭安静模式，恢复 8～20 秒随机。
        """
        current = self.now() if now is None else now
        if key is not None:
            if key not in actions_module.QUIET_LOOP_RANGES:
                self.log.warning("未知安静模式动作：%s", key)
                return
            # 先加载持续动作帧包再改状态，避免加载期间状态与画面不一致
            pack = self.cache.get(key)
            action = self.controller.set_quiet(True, current, key)
            self._enter_quiet_loop(action, current, pack=pack)
            self.flash_text = ""
            self._flash(FLASH_QUIET_ON, 2000, current)
        else:
            self.controller.set_quiet(False, current)
            if self.controller.is_idle:
                # 从持续动作循环退出：画面同步回端坐首帧并重新计时
                self.pack = self.cache.get(self.catalog.idle.key)
                self.frame_index = 0
                self.frame_started_at = current
                self.action_bubble = ""
            self.flash_text = ""
            self._flash(FLASH_QUIET_OFF, 2000, current)
        if self.visible:
            self._paint(current)

    def toggle_autostart(self, now: Optional[int] = None) -> None:
        current = self.now() if now is None else now
        want = not autostart.is_enabled()
        ok = autostart.set_enabled(want, self.app_dir)
        if not ok:
            text = FLASH_AUTOSTART_FAIL
        else:
            text = FLASH_AUTOSTART_ON if want else FLASH_AUTOSTART_OFF
        self._flash(text, 2400, current)
        if self.visible:
            self._paint(current)

    def show_about(self, now: Optional[int] = None) -> None:
        current = self.now() if now is None else now
        if not self.visible:
            self.show(current)
        self._flash(FLASH_ABOUT, 3200, current)
        if self.visible:
            self._paint(current)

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
        if cmd_id == menu_model.CMD_RESET:
            self.reset_position(current)
        elif cmd_id == menu_model.CMD_TOPMOST:
            self.toggle_topmost(current)
        elif cmd_id == menu_model.CMD_AUTOSTART:
            self.toggle_autostart(current)
        elif cmd_id == menu_model.CMD_QUIET_OFF:
            self.set_quiet_action(None, current)
        else:
            quiet_index = menu_model.quiet_index_from_command(cmd_id, len(actions_module.QUIET_ACTIONS))
            if quiet_index is not None:
                self.set_quiet_action(actions_module.QUIET_ACTIONS[quiet_index][0], current)
                return
            self._dispatch_misc_command(cmd_id, current)

    def _dispatch_misc_command(self, cmd_id: int, current: int) -> None:
        if cmd_id == menu_model.CMD_HIDE:
            self.hide(current)
        elif cmd_id == menu_model.CMD_TOGGLE:
            self.toggle_visible(current)
        elif cmd_id == menu_model.CMD_ABOUT:
            self.show_about(current)
        elif cmd_id == menu_model.CMD_EXIT:
            self.quit()
        else:
            self.log.warning("未知菜单命令：%s", cmd_id)

    # ---- 生命周期 ----

    def quit(self) -> None:
        self.window.destroy()

    def on_destroy(self) -> None:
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
        logger.info("小波桌宠退出")
    return 0
