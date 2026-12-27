"""轻量原生 Win32 偏好设置面板（零第三方依赖，不使用 tkinter）。

一次弹出窗口即可同时调整透明度、缩放、随机频率、久坐提醒、安静模式、
气泡、轻音效、深夜作息、鼠标穿透、全屏自动隐藏与开机自启。
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
from typing import Any, Callable, Dict, List, Optional, Tuple

from . import win32 as w32

user32 = w32.user32
gdi32 = w32.gdi32
kernel32 = w32.kernel32

WS_OVERLAPPED = 0x00000000
WS_CAPTION = 0x00C00000
WS_SYSMENU = 0x00080000
WS_VISIBLE = 0x10000000
WS_CHILD = 0x40000000
WS_TABSTOP = 0x00010000
WS_VSCROLL = 0x00200000
BS_AUTOCHECKBOX = 0x00000003
BS_DEFPUSHBUTTON = 0x00000001
BS_PUSHBUTTON = 0x00000000
CBS_DROPDOWNLIST = 0x0003
WM_COMMAND = 0x0111
WM_SETFONT = 0x0030
BM_GETCHECK = 0x00F0
BM_SETCHECK = 0x00F1
BST_CHECKED = 1
CB_ADDSTRING = 0x0143
CB_GETCURSEL = 0x0147
CB_SETCURSEL = 0x014E
COLOR_BTNFACE = 15

ID_OK = 1
ID_CANCEL = 2
ID_COMBO_OPACITY = 201
ID_COMBO_SCALE = 202
ID_COMBO_FREQ = 203
ID_COMBO_REMINDER = 204
ID_COMBO_QUIET = 205
ID_CHK_BUBBLES = 301
ID_CHK_SOUND = 302
ID_CHK_NIGHT = 303
ID_CHK_TOPMOST = 304
ID_CHK_FULLSCREEN = 305
ID_CHK_CLICK_THROUGH = 306
ID_CHK_AUTOSTART = 307
ID_CHK_COMPANION = 308
ID_CHK_STROLL = 309

_SendMessageW = ctypes.WINFUNCTYPE(
    w32.LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, ctypes.c_void_p
)(("SendMessageW", user32))
_SendMessageStrW = ctypes.WINFUNCTYPE(
    w32.LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPCWSTR
)(("SendMessageW", user32))
_GetDlgItem = w32._proto(user32, "GetDlgItem", wintypes.HWND, wintypes.HWND, ctypes.c_int)
_EnableWindow = w32._proto(user32, "EnableWindow", wintypes.BOOL, wintypes.HWND, wintypes.BOOL)
_GetSysColorBrush = w32._proto(user32, "GetSysColorBrush", w32.HGDIOBJ, ctypes.c_int)


class SettingsDialog:
    """非阻塞原生 Win32 偏好设置窗口。"""

    def __init__(
        self,
        parent_hwnd: Optional[int],
        current: Dict[str, Any],
        quiet_choices: List[Tuple[str, str]],
        on_apply: Callable[[Dict[str, Any]], None],
        dpi: int = 96,
    ) -> None:
        self._parent = parent_hwnd
        self._current = dict(current)
        self._quiet_choices = quiet_choices  # [(key, label), ...], "" 表示关闭
        self._on_apply = on_apply
        self._dpi = max(96, int(dpi))
        self.hwnd: Optional[int] = None
        self._font = None
        self._children = []
        self._registered = False
        self._class_name = "XiaoboSettingsDlg.%d" % id(self)
        self._hinstance = w32._GetModuleHandleW(None)
        self._wndproc = w32.WNDPROC(self._handle_msg)
        self._opacities = [(100, "100%（不透明）"), (75, "75%（柔和）"), (50, "50%（半透明）")]
        self._scales = [(75, "75%（小巧）"), (100, "100%（标准）"), (125, "125%（放大）")]
        self._freqs = [("quiet", "安静（90～180 秒）"), ("normal", "适中（45～90 秒）"), ("active", "活跃（15～30 秒）")]
        self._reminders = [(0, "关闭"), (45, "每 45 分钟"), (60, "每 60 分钟")]

    def _s(self, px: int) -> int:
        return int(round(px * self._dpi / 96.0))

    def close(self) -> None:
        if self.hwnd:
            w32._DestroyWindow(self.hwnd)
        if self._registered and not self.hwnd:
            self._registered = not w32._UnregisterClassW(self._class_name, self._hinstance)

    def show(self) -> None:
        if self.hwnd:
            w32._SetForegroundWindow(self.hwnd)
            return
        wc = w32.WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(w32.WNDCLASSEXW)
        wc.lpfnWndProc = self._wndproc
        wc.hInstance = self._hinstance
        wc.hCursor = w32._LoadCursorW(None, ctypes.c_void_p(w32.IDC_ARROW))
        wc.hbrBackground = _GetSysColorBrush(COLOR_BTNFACE)
        wc.lpszClassName = self._class_name
        if not self._registered and not w32._RegisterClassExW(ctypes.byref(wc)):
            raise ctypes.WinError(ctypes.get_last_error())
        self._registered = True

        wx, wy, ww, wh = w32.get_monitor_work_area(*w32.cursor_pos())
        dw, dh = self._s(372), self._s(452)
        x = wx + (ww - dw) // 2
        y = wy + (wh - dh) // 2
        self.hwnd = w32._CreateWindowExW(
            w32.WS_EX_TOPMOST,
            self._class_name,
            "小波桌宠 - 偏好设置",
            WS_OVERLAPPED | WS_CAPTION | WS_SYSMENU | WS_VISIBLE,
            x,
            y,
            dw,
            dh,
            self._parent,
            None,
            self._hinstance,
            None,
        )
        if not self.hwnd:
            self.close()
            return
        actual = w32.get_dpi_for_window(self.hwnd)
        if actual != self._dpi:
            self._dpi = actual
            dw, dh = self._s(372), self._s(452)
            w32._SetWindowPos(self.hwnd, None, wx+(ww-dw)//2, wy+(wh-dh)//2, dw, dh,
                              w32.SWP_NOZORDER | w32.SWP_NOACTIVATE)
        self._font = w32._CreateFontW(-self._s(14), 0, 0, 0, 400, 0, 0, 0, 1, 0, 0, 5, 0, "Microsoft YaHei UI")
        self._build_controls()
        w32._SetForegroundWindow(self.hwnd)

    def _ctrl(self, cls: str, text: str, style: int, x: int, y: int, w: int, h: int, cid: int) -> int:
        hwnd = w32._CreateWindowExW(
            0,
            cls,
            text,
            WS_CHILD | WS_VISIBLE | style,
            self._s(x),
            self._s(y),
            self._s(w),
            self._s(h),
            self.hwnd,
            ctypes.c_void_p(cid),
            self._hinstance,
            None,
        )
        if hwnd:
            self._children.append(hwnd)
        if hwnd and self._font:
            _SendMessageW(hwnd, WM_SETFONT, self._font, ctypes.c_void_p(1))
        return hwnd

    def _add_combo(self, label: str, y: int, cid: int, options: List[Tuple[Any, str]], cur_val: Any) -> None:
        self._ctrl("STATIC", label, 0, 20, y + 4, 110, 22, 0)
        cb = self._ctrl("COMBOBOX", "", CBS_DROPDOWNLIST | WS_VSCROLL | WS_TABSTOP, 136, y, 195, 160, cid)
        sel = 0
        for i, (val, text) in enumerate(options):
            _SendMessageStrW(cb, CB_ADDSTRING, 0, text)
            if val == cur_val:
                sel = i
        _SendMessageW(cb, CB_SETCURSEL, sel, None)

    def _add_check(self, label: str, x: int, y: int, cid: int, checked: bool) -> None:
        btn = self._ctrl("BUTTON", label, BS_AUTOCHECKBOX | WS_TABSTOP, x, y, 155, 24, cid)
        _SendMessageW(btn, BM_SETCHECK, BST_CHECKED if checked else 0, None)

    def _build_controls(self) -> None:
        c = self._current
        self._add_combo("透明度：", 16, ID_COMBO_OPACITY, self._opacities, c.get("opacity", 100))
        self._add_combo("缩放大小：", 52, ID_COMBO_SCALE, self._scales, c.get("scale", 100))
        self._add_combo("随机频率：", 88, ID_COMBO_FREQ, self._freqs, c.get("frequency", "normal"))
        self._add_combo("久坐提醒：", 124, ID_COMBO_REMINDER, self._reminders, c.get("reminder_minutes", 0))
        self._add_combo("安静模式：", 160, ID_COMBO_QUIET, self._quiet_choices, c.get("quiet_key", ""))

        self._add_check("显示动作气泡", 20, 206, ID_CHK_BUBBLES, bool(c.get("show_bubbles", True)))
        self._add_check("开启轻音效", 184, 206, ID_CHK_SOUND, bool(c.get("sound_enabled", False)))
        self._add_check("深夜作息陪伴", 20, 236, ID_CHK_NIGHT, bool(c.get("night_mode_auto", True)))
        self._add_check("始终置顶", 184, 236, ID_CHK_TOPMOST, bool(c.get("always_on_top", True)))
        self._add_check("全屏/投屏自动隐藏", 20, 266, ID_CHK_FULLSCREEN, bool(c.get("auto_hide_fullscreen", True)))
        self._add_check("鼠标穿透 (Ctrl+Alt+L)", 184, 266, ID_CHK_CLICK_THROUGH, bool(c.get("click_through", False)))
        self._add_check("活跃陪伴与离开打盹", 20, 296, ID_CHK_COMPANION, bool(c.get("activity_companion", True)))
        self._add_check("任务栏偶尔散步", 184, 296, ID_CHK_STROLL, bool(c.get("auto_stroll", True)))
        self._add_check("开机自动启动", 20, 326, ID_CHK_AUTOSTART, bool(c.get("autostart", False)))

        self._ctrl("BUTTON", "确定", BS_DEFPUSHBUTTON | WS_TABSTOP, 174, 368, 80, 30, ID_OK)
        self._ctrl("BUTTON", "取消", BS_PUSHBUTTON | WS_TABSTOP, 264, 368, 80, 30, ID_CANCEL)

    def _collect(self) -> Dict[str, Any]:
        def combo_val(cid: int, opts: List[Tuple[Any, str]]):
            h = _GetDlgItem(self.hwnd, cid)
            idx = int(_SendMessageW(h, CB_GETCURSEL, 0, None))
            return opts[idx][0] if 0 <= idx < len(opts) else opts[0][0]

        def chk_val(cid: int) -> bool:
            h = _GetDlgItem(self.hwnd, cid)
            return int(_SendMessageW(h, BM_GETCHECK, 0, None)) == BST_CHECKED

        return {
            "opacity": combo_val(ID_COMBO_OPACITY, self._opacities),
            "scale": combo_val(ID_COMBO_SCALE, self._scales),
            "frequency": combo_val(ID_COMBO_FREQ, self._freqs),
            "reminder_minutes": combo_val(ID_COMBO_REMINDER, self._reminders),
            "quiet_key": combo_val(ID_COMBO_QUIET, self._quiet_choices),
            "show_bubbles": chk_val(ID_CHK_BUBBLES),
            "sound_enabled": chk_val(ID_CHK_SOUND),
            "night_mode_auto": chk_val(ID_CHK_NIGHT),
            "always_on_top": chk_val(ID_CHK_TOPMOST),
            "auto_hide_fullscreen": chk_val(ID_CHK_FULLSCREEN),
            "click_through": chk_val(ID_CHK_CLICK_THROUGH),
            "activity_companion": chk_val(ID_CHK_COMPANION),
            "auto_stroll": chk_val(ID_CHK_STROLL),
            "autostart": chk_val(ID_CHK_AUTOSTART),
        }

    def _handle_msg(self, hwnd, msg, wparam, lparam):
        msg = int(msg)
        wparam = int(wparam)
        if msg == WM_COMMAND:
            cid = wparam & 0xFFFF
            if cid == ID_OK:
                result = self._collect()
                self.close()
                self._on_apply(result)
                return 0
            if cid == ID_CANCEL:
                self.close()
                return 0
        elif msg == w32.WM_DPICHANGED and lparam and self._children:
            values = self._collect()
            self._current.update(values)
            self._dpi = max(96, wparam & 0xffff)
            rect = ctypes.cast(lparam, ctypes.POINTER(w32.RECT)).contents
            w32._SetWindowPos(hwnd, None, rect.left, rect.top, rect.right-rect.left,
                              rect.bottom-rect.top, w32.SWP_NOZORDER | w32.SWP_NOACTIVATE)
            for child in self._children:
                w32._DestroyWindow(child)
            self._children.clear()
            if self._font:
                w32._DeleteObject(self._font)
            self._font = w32._CreateFontW(-self._s(14), 0, 0, 0, 400, 0, 0, 0, 1, 0, 0, 5, 0, "Microsoft YaHei UI")
            self._build_controls()
            return 0
        elif msg == w32.WM_CLOSE:
            self.close()
            return 0
        elif msg == w32.WM_DESTROY:
            if self._font:
                w32._DeleteObject(self._font)
                self._font = None
            self.hwnd = None
            return 0
        return w32._DefWindowProcW(hwnd, msg, wparam, lparam)
