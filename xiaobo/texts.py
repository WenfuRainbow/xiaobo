"""界面文案、多变体台词与临时气泡文字（构建资源与运行时共用）。"""

from __future__ import annotations

from typing import Dict, Tuple

TRAY_TIP = "小波桌宠"
TRAY_TIP_HIDDEN = "小波桌宠（已隐藏）"
TRAY_TIP_LOCKED = "小波桌宠（鼠标穿透）"

FLASH_IDLE = "乖乖坐好~"
FLASH_RESET = "回到右下角啦"
FLASH_TOPMOST_ON = "已经置顶啦"
FLASH_TOPMOST_OFF = "取消置顶"
FLASH_AUTOSTART_ON = "已开启开机自启"
FLASH_AUTOSTART_OFF = "已关闭开机自启"
FLASH_AUTOSTART_FAIL = "开机自启设置失败"
FLASH_QUIET_ON = "进入安静模式"
FLASH_QUIET_OFF = "退出安静模式"
FLASH_ABOUT = "我是小波，爱随机做动作的小猫"

# 系统托盘原生通知文案（不依赖 bubbles.bin 预渲染）
BALLOON_TITLE = "小波桌宠"
BALLOON_FIRST_RUN = "左键互动、按住拖动、右键打开设置，按 Ctrl+Alt+X 可随时显隐。"
BALLOON_FIRST_HIDE = "小波已藏到系统托盘，点击右下角爪印或按 Ctrl+Alt+X 可重新显示。"
BALLOON_CLICK_THROUGH_ON = "已开启鼠标穿透并锁定位置，按 Ctrl+Alt+L 或右键托盘爪印可随时取消。"

# 动态台词与作息文案（支持运行时原生 GDI 气泡渲染，突破 bubbles.bin 单一固定文案限制）
MORNING_GREETING = "早安呀，新的一天加油~"
NIGHT_GREETING = "夜深啦，早点休息哦…"

ACTION_BUBBLE_VARIANTS: Dict[str, Tuple[str, ...]] = {
    "meow": ("喵~", "喵呜~", "在叫我嘛？"),
    "stretch": ("伸个懒腰~", "活动一下筋骨~", "舒展一下！"),
    "drink-water": ("记得喝口水~", "补水时间到啦~"),
    "petted": ("呼噜呼噜~", "好舒服呀~", "再摸两下嘛~"),
    "eat-snack": ("真香！", "小鱼干最棒了~", "吧唧吧唧~"),
    "cool-shades": ("小菜一碟~", "酷不酷？"),
    "picked-up": ("别拎我呀~", "脚离地啦~"),
    "landed": ("稳稳落地！", "站好啦~"),
    "startled": ("吓我一跳！", "呀！别突然戳我~"),
    "peek": ("在忙什么呢？", "偷偷看一眼~"),
    "curl-sleep": ("夜深了，早点睡…", "蜷成一团睡会儿…"),
    "walk": ("溜达一下~", "巡逻桌面中~", "散散步~"),
}
