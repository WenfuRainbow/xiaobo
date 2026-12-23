"""Win32 底层封装：分层透明窗口、托盘图标、弹出菜单与屏幕尺寸。

窗口用 UpdateLayeredWindow 提交带逐像素 alpha 的位图，所以透明区域、圆角气泡和
猫边缘都由像素 alpha 决定；鼠标命中同样按 alpha 判断，透明区域会穿透到桌面。
"""

from __future__ import annotations

import ctypes
import os
import traceback
from ctypes import wintypes
from typing import Callable, List, Optional, Tuple

user32 = ctypes.WinDLL("user32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
shell32 = ctypes.WinDLL("shell32", use_last_error=True)

LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
HDC = ctypes.c_void_p
HMENU = ctypes.c_void_p
HICON = ctypes.c_void_p
HBITMAP = ctypes.c_void_p
HGDIOBJ = ctypes.c_void_p
HGLOBAL = ctypes.c_void_p


class POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


class SIZE(ctypes.Structure):
    _fields_ = [("cx", ctypes.c_long), ("cy", ctypes.c_long)]


class RECT(ctypes.Structure):
    _fields_ = [
        ("left", ctypes.c_long),
        ("top", ctypes.c_long),
        ("right", ctypes.c_long),
        ("bottom", ctypes.c_long),
    ]


class BLENDFUNCTION(ctypes.Structure):
    _fields_ = [
        ("BlendOp", ctypes.c_ubyte),
        ("BlendFlags", ctypes.c_ubyte),
        ("SourceConstantAlpha", ctypes.c_ubyte),
        ("AlphaFormat", ctypes.c_ubyte),
    ]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", ctypes.c_long),
        ("biHeight", ctypes.c_long),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", ctypes.c_long),
        ("biYPelsPerMeter", ctypes.c_long),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


class MSG(ctypes.Structure):
    _fields_ = [
        ("hwnd", wintypes.HWND),
        ("message", wintypes.UINT),
        ("wParam", wintypes.WPARAM),
        ("lParam", wintypes.LPARAM),
        ("time", wintypes.DWORD),
        ("pt", POINT),
    ]


class GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]


class NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("hWnd", wintypes.HWND),
        ("uID", wintypes.UINT),
        ("uFlags", wintypes.UINT),
        ("uCallbackMessage", wintypes.UINT),
        ("hIcon", HICON),
        ("szTip", ctypes.c_wchar * 128),
        ("dwState", wintypes.DWORD),
        ("dwStateMask", wintypes.DWORD),
        ("szInfo", ctypes.c_wchar * 256),
        ("uVersion", wintypes.UINT),
        ("szInfoTitle", ctypes.c_wchar * 64),
        ("dwInfoFlags", wintypes.DWORD),
        ("guidItem", GUID),
        ("hBalloonIcon", HICON),
    ]


class WNDCLASSEXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.UINT),
        ("style", wintypes.UINT),
        ("lpfnWndProc", WNDPROC),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", wintypes.HINSTANCE),
        ("hIcon", HICON),
        ("hCursor", ctypes.c_void_p),
        ("hbrBackground", ctypes.c_void_p),
        ("lpszMenuName", wintypes.LPCWSTR),
        ("lpszClassName", wintypes.LPCWSTR),
        ("hIconSm", HICON),
    ]


def _proto(dll, name: str, restype, *argtypes):
    fn = getattr(dll, name)
    fn.restype = restype
    fn.argtypes = list(argtypes)
    return fn


# ---- 窗口 ----
_GetModuleHandleW = _proto(kernel32, "GetModuleHandleW", wintypes.HMODULE, wintypes.LPCWSTR)
_RegisterClassExW = _proto(user32, "RegisterClassExW", wintypes.ATOM, ctypes.POINTER(WNDCLASSEXW))
_UnregisterClassW = _proto(user32, "UnregisterClassW", wintypes.BOOL, wintypes.LPCWSTR, wintypes.HINSTANCE)
_CreateWindowExW = _proto(
    user32,
    "CreateWindowExW",
    wintypes.HWND,
    wintypes.DWORD,
    wintypes.LPCWSTR,
    wintypes.LPCWSTR,
    wintypes.DWORD,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    wintypes.HWND,
    HMENU,
    wintypes.HINSTANCE,
    ctypes.c_void_p,
)
_DefWindowProcW = _proto(
    user32, "DefWindowProcW", LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM
)
_DestroyWindow = _proto(user32, "DestroyWindow", wintypes.BOOL, wintypes.HWND)
_IsWindowVisible = _proto(user32, "IsWindowVisible", wintypes.BOOL, wintypes.HWND)
_ShowWindow = _proto(user32, "ShowWindow", wintypes.BOOL, wintypes.HWND, ctypes.c_int)
_SetWindowPos = _proto(
    user32,
    "SetWindowPos",
    wintypes.BOOL,
    wintypes.HWND,
    ctypes.c_void_p,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    wintypes.UINT,
)
_GetMessageW = _proto(
    user32, "GetMessageW", ctypes.c_int, ctypes.POINTER(MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT
)
_TranslateMessage = _proto(user32, "TranslateMessage", wintypes.BOOL, ctypes.POINTER(MSG))
_DispatchMessageW = _proto(user32, "DispatchMessageW", LRESULT, ctypes.POINTER(MSG))
_PostQuitMessage = _proto(user32, "PostQuitMessage", None, ctypes.c_int)
_PostMessageW = _proto(
    user32, "PostMessageW", wintypes.BOOL, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM
)
_SetTimer = _proto(user32, "SetTimer", ctypes.c_size_t, wintypes.HWND, ctypes.c_size_t, wintypes.UINT, ctypes.c_void_p)
_KillTimer = _proto(user32, "KillTimer", wintypes.BOOL, wintypes.HWND, ctypes.c_size_t)
_GetCursorPos = _proto(user32, "GetCursorPos", wintypes.BOOL, ctypes.POINTER(POINT))
_GetCapture = _proto(user32, "GetCapture", wintypes.HWND)
_SetCapture = _proto(user32, "SetCapture", wintypes.HWND, wintypes.HWND)
_ReleaseCapture = _proto(user32, "ReleaseCapture", wintypes.BOOL)
_SetForegroundWindow = _proto(user32, "SetForegroundWindow", wintypes.BOOL, wintypes.HWND)
_LoadCursorW = _proto(user32, "LoadCursorW", ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)
_LoadImageW = _proto(
    user32, "LoadImageW", ctypes.c_void_p, ctypes.c_void_p, wintypes.LPCWSTR, wintypes.UINT, ctypes.c_int, ctypes.c_int, wintypes.UINT
)
_DestroyIcon = _proto(user32, "DestroyIcon", wintypes.BOOL, HICON)
_GetDC = _proto(user32, "GetDC", HDC, wintypes.HWND)
_ReleaseDC = _proto(user32, "ReleaseDC", ctypes.c_int, wintypes.HWND, HDC)
_GetSystemMetrics = _proto(user32, "GetSystemMetrics", ctypes.c_int, ctypes.c_int)
_SystemParametersInfoW = _proto(user32, "SystemParametersInfoW", wintypes.BOOL, wintypes.UINT, wintypes.UINT, ctypes.c_void_p, wintypes.UINT)
_MessageBoxW = _proto(user32, "MessageBoxW", ctypes.c_int, wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.UINT)

# ---- GDI ----
_CreateCompatibleDC = _proto(gdi32, "CreateCompatibleDC", HDC, HDC)
_DeleteDC = _proto(gdi32, "DeleteDC", wintypes.BOOL, HDC)
_CreateDIBSection = _proto(
    gdi32,
    "CreateDIBSection",
    HBITMAP,
    HDC,
    ctypes.POINTER(BITMAPINFOHEADER),
    wintypes.UINT,
    ctypes.POINTER(ctypes.c_void_p),
    ctypes.c_void_p,
    wintypes.DWORD,
)
_SelectObject = _proto(gdi32, "SelectObject", HGDIOBJ, HDC, HGDIOBJ)
_DeleteObject = _proto(gdi32, "DeleteObject", wintypes.BOOL, HGDIOBJ)
_UpdateLayeredWindow = _proto(
    user32,
    "UpdateLayeredWindow",
    wintypes.BOOL,
    wintypes.HWND,
    HDC,
    ctypes.POINTER(POINT),
    ctypes.POINTER(SIZE),
    HDC,
    ctypes.POINTER(POINT),
    wintypes.DWORD,
    ctypes.POINTER(BLENDFUNCTION),
    wintypes.DWORD,
)

# ---- 菜单与托盘 ----
_CreatePopupMenu = _proto(user32, "CreatePopupMenu", HMENU)
_AppendMenuW = _proto(user32, "AppendMenuW", wintypes.BOOL, HMENU, wintypes.UINT, ctypes.c_size_t, wintypes.LPCWSTR)
_TrackPopupMenuEx = _proto(user32, "TrackPopupMenuEx", wintypes.BOOL, HMENU, wintypes.UINT, ctypes.c_int, ctypes.c_int, wintypes.HWND, ctypes.c_void_p)
_DestroyMenu = _proto(user32, "DestroyMenu", wintypes.BOOL, HMENU)
_ShellNotifyIconW = _proto(shell32, "Shell_NotifyIconW", wintypes.BOOL, wintypes.DWORD, ctypes.POINTER(NOTIFYICONDATAW))

# ---- 内核 ----
_CreateMutexW = _proto(kernel32, "CreateMutexW", wintypes.HANDLE, ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR)
_GetTickCount64 = _proto(kernel32, "GetTickCount64", ctypes.c_ulonglong)
_CloseHandle = _proto(kernel32, "CloseHandle", wintypes.BOOL, wintypes.HANDLE)

# ---- 常量 ----
WM_DESTROY = 0x0002
WM_CLOSE = 0x0010
WM_ERASEBKGND = 0x0014
WM_TIMER = 0x0113
WM_MOUSEMOVE = 0x0200
WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
WM_RBUTTONUP = 0x0205
WM_CAPTURECHANGED = 0x0215
WM_NULL = 0x0000
WM_APP = 0x8000
WM_TRAY = WM_APP + 1

WS_POPUP = 0x80000000
WS_EX_TOPMOST = 0x00000008
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_LAYERED = 0x00080000

SW_HIDE = 0
SW_SHOWNOACTIVATE = 4
SW_SHOW = 5

HWND_TOPMOST = ctypes.c_void_p(-1)
HWND_NOTOPMOST = ctypes.c_void_p(-2)
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010

ULW_ALPHA = 0x00000002
AC_SRC_OVER = 0x00
AC_SRC_ALPHA = 0x01
DIB_RGB_COLORS = 0
BI_RGB = 0
IDC_ARROW = 32512

MF_STRING = 0x0000
MF_POPUP = 0x0010
MF_SEPARATOR = 0x0800
MF_CHECKED = 0x0008
MF_GRAYED = 0x0001
TPM_RIGHTBUTTON = 0x0002
TPM_RETURNCMD = 0x0100

IMAGE_ICON = 1
LR_LOADFROMFILE = 0x0010
SM_CXSMICON = 49
SM_CYSMICON = 50
SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79
SPI_GETWORKAREA = 0x0030
NIM_ADD = 0
NIM_MODIFY = 1
NIM_DELETE = 2
NIF_MESSAGE = 0x00000001
NIF_ICON = 0x00000002
NIF_TIP = 0x00000004
MB_OK = 0x00000000
MB_ICONERROR = 0x00000010
ERROR_ALREADY_EXISTS = 183


def now_ms() -> int:
    return int(_GetTickCount64())


def cursor_pos() -> Tuple[int, int]:
    pt = POINT()
    if not _GetCursorPos(ctypes.byref(pt)):
        return (0, 0)
    return (int(pt.x), int(pt.y))


def enable_dpi_awareness() -> None:
    """按显示器 DPI 感知，保证窗口尺寸与鼠标坐标使用物理像素。"""
    try:
        fn = user32.SetProcessDpiAwarenessContext
        fn.restype = wintypes.BOOL
        fn.argtypes = [ctypes.c_void_p]
        if fn(ctypes.c_void_p(-4)):
            return
    except Exception:  # noqa: BLE001 - 旧系统没有该 API
        pass
    try:
        shcore = ctypes.WinDLL("shcore")
        fn = shcore.SetProcessDpiAwareness
        fn.restype = ctypes.c_long
        fn.argtypes = [ctypes.c_int]
        if fn(2) == 0:
            return
    except Exception:  # noqa: BLE001
        pass
    try:
        user32.SetProcessDPIAware()
    except Exception:  # noqa: BLE001
        pass


def get_work_area() -> Tuple[int, int, int, int]:
    """主屏工作区 (x, y, width, height)，已排除任务栏。"""
    rect = RECT()
    if _SystemParametersInfoW(SPI_GETWORKAREA, 0, ctypes.byref(rect), 0):
        return (rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top)
    return (0, 0, 1920, 1040)


def get_virtual_screen() -> Tuple[int, int, int, int]:
    """所有显示器拼成的虚拟桌面 (x, y, width, height)。"""
    width = int(_GetSystemMetrics(SM_CXVIRTUALSCREEN))
    height = int(_GetSystemMetrics(SM_CYVIRTUALSCREEN))
    if width <= 0 or height <= 0:
        return (0, 0, 1920, 1080)
    return (
        int(_GetSystemMetrics(SM_XVIRTUALSCREEN)),
        int(_GetSystemMetrics(SM_YVIRTUALSCREEN)),
        width,
        height,
    )


def message_box_error(title: str, text: str) -> None:
    try:
        _MessageBoxW(None, text, title, MB_ICONERROR | MB_OK)
    except Exception:  # noqa: BLE001
        pass


def acquire_single_instance(name: str = "Local\\XiaoboPet.Singleton"):
    """创建单实例互斥量；已有实例时返回 None。调用方需保留返回值防止被回收。"""
    handle = _CreateMutexW(None, False, name)
    if not handle:
        return ctypes.c_void_p(0)
    if ctypes.get_last_error() == ERROR_ALREADY_EXISTS:
        _CloseHandle(handle)
        return None
    return handle


class PetWindow:
    """无边框、透明、置顶的桌宠窗口。"""

    def __init__(
        self,
        *,
        title: str,
        width: int,
        height: int,
        x: int,
        y: int,
        icon_path: str,
        on_click: Optional[Callable[[], None]] = None,
        on_drag_move: Optional[Callable[[int, int], None]] = None,
        on_drag_end: Optional[Callable[[int, int], None]] = None,
        on_timer: Optional[Callable[[], None]] = None,
        on_right_click: Optional[Callable[[], None]] = None,
        on_tray_click: Optional[Callable[[], None]] = None,
        on_tray_menu: Optional[Callable[[], None]] = None,
        on_destroy: Optional[Callable[[], None]] = None,
        on_error: Optional[Callable[[str], None]] = None,
    ) -> None:
        self.title = title
        self.width = int(width)
        self.height = int(height)
        self.x = int(x)
        self.y = int(y)
        self.hwnd: Optional[int] = None

        self._on_click = on_click
        self._on_drag_move = on_drag_move
        self._on_drag_end = on_drag_end
        self._on_timer = on_timer
        self._on_right_click = on_right_click
        self._on_tray_click = on_tray_click
        self._on_tray_menu = on_tray_menu
        self._on_destroy = on_destroy
        self._on_error = on_error

        self._drag = None  # {"cursor": (x, y), "origin": (x, y), "moved": bool}
        self._timer_ids: List[int] = []
        self._closed = False
        self._class_registered = False
        self._class_name = "XiaoboPetWindow.%d.%d" % (os.getpid(), id(self))

        self._hinstance = _GetModuleHandleW(None)
        big_icon = _LoadImageW(None, icon_path, IMAGE_ICON, 0, 0, LR_LOADFROMFILE)
        small_icon = _LoadImageW(
            None,
            icon_path,
            IMAGE_ICON,
            int(_GetSystemMetrics(SM_CXSMICON)),
            int(_GetSystemMetrics(SM_CYSMICON)),
            LR_LOADFROMFILE,
        )
        self._cursor = _LoadCursorW(None, ctypes.c_void_p(IDC_ARROW))
        self._wndproc = WNDPROC(self._handle_message)

        wc = WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
        wc.style = 0
        wc.lpfnWndProc = self._wndproc
        wc.cbClsExtra = 0
        wc.cbWndExtra = 0
        wc.hInstance = self._hinstance
        wc.hIcon = big_icon or small_icon or None
        wc.hCursor = self._cursor
        wc.hbrBackground = None
        wc.lpszMenuName = None
        wc.lpszClassName = self._class_name
        wc.hIconSm = small_icon or big_icon or None
        if not _RegisterClassExW(ctypes.byref(wc)):
            raise ctypes.WinError(ctypes.get_last_error())
        self._class_registered = True

        ex_style = WS_EX_LAYERED | WS_EX_TOPMOST | WS_EX_TOOLWINDOW
        self.hwnd = _CreateWindowExW(
            ex_style,
            self._class_name,
            title,
            WS_POPUP,
            self.x,
            self.y,
            self.width,
            self.height,
            None,
            None,
            self._hinstance,
            None,
        )
        if not self.hwnd:
            err = ctypes.get_last_error()
            self._unregister_class()
            raise ctypes.WinError(err)

        # 预乘 BGRA 的 32 位 DIB 离屏位图，每帧直接 memmove 过去再提交给系统合成
        self._screen_dc = _GetDC(None)
        self._mem_dc = _CreateCompatibleDC(self._screen_dc)
        bmi = BITMAPINFOHEADER()
        bmi.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        bmi.biWidth = self.width
        bmi.biHeight = -self.height  # 负数表示从上到下的行序
        bmi.biPlanes = 1
        bmi.biBitCount = 32
        bmi.biCompression = BI_RGB
        self._bits = ctypes.c_void_p()
        self._bitmap = _CreateDIBSection(
            self._screen_dc, ctypes.byref(bmi), DIB_RGB_COLORS, ctypes.byref(self._bits), None, 0
        )
        if not self._bitmap:
            err = ctypes.get_last_error()
            self._release_gdi()
            _DestroyWindow(self.hwnd)
            self.hwnd = None
            self._unregister_class()
            raise ctypes.WinError(err)
        self._old_bitmap = _SelectObject(self._mem_dc, self._bitmap)

    # ---- 窗口操作 ----

    def paint(self, buffer) -> None:
        """提交整窗预乘 BGRA 位图并更新窗口位置。"""
        if not self.hwnd:
            return
        if len(buffer) != self.width * self.height * 4:
            raise ValueError("位图长度不符：%d" % len(buffer))
        # ctypes.memmove 不能直接接受 bytearray（Composer 的复用缓冲区），转成 bytes 再拷
        if not isinstance(buffer, bytes):
            buffer = bytes(buffer)
        ctypes.memmove(self._bits, buffer, len(buffer))
        dst = POINT(self.x, self.y)
        size = SIZE(self.width, self.height)
        src = POINT(0, 0)
        blend = BLENDFUNCTION(AC_SRC_OVER, 0, 255, AC_SRC_ALPHA)
        if not _UpdateLayeredWindow(
            self.hwnd,
            self._screen_dc,
            ctypes.byref(dst),
            ctypes.byref(size),
            self._mem_dc,
            ctypes.byref(src),
            0,
            ctypes.byref(blend),
            ULW_ALPHA,
        ):
            raise ctypes.WinError(ctypes.get_last_error())

    def move_to(self, x: int, y: int) -> None:
        x = int(x)
        y = int(y)
        if not self.hwnd:
            return
        _SetWindowPos(self.hwnd, None, x, y, 0, 0, SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE)
        self.x, self.y = x, y

    def set_topmost(self, topmost: bool) -> None:
        if not self.hwnd:
            return
        _SetWindowPos(
            self.hwnd,
            HWND_TOPMOST if topmost else HWND_NOTOPMOST,
            0,
            0,
            0,
            0,
            SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE,
        )

    def show(self, activate: bool = False) -> None:
        if not self.hwnd:
            return
        _ShowWindow(self.hwnd, SW_SHOW if activate else SW_SHOWNOACTIVATE)

    def hide(self) -> None:
        if not self.hwnd:
            return
        _ShowWindow(self.hwnd, SW_HIDE)

    def is_visible(self) -> bool:
        return bool(self.hwnd) and bool(_IsWindowVisible(self.hwnd))

    def set_timer(self, timer_id: int, interval_ms: int) -> None:
        if not self.hwnd:
            return
        if _SetTimer(self.hwnd, timer_id, interval_ms, None):
            self._timer_ids.append(timer_id)

    def destroy(self) -> None:
        if self.hwnd:
            _DestroyWindow(self.hwnd)
        # DestroyWindow 返回后窗口已不存在，此时注销窗口类才会成功
        self._unregister_class()

    # ---- 消息处理 ----

    def _handle_message(self, hwnd, msg, wparam, lparam):
        try:
            return self._dispatch(hwnd, int(msg), int(wparam), int(lparam))
        except Exception:  # noqa: BLE001 - 窗口过程不能把异常抛回系统
            if self._on_error is not None:
                try:
                    self._on_error(traceback.format_exc())
                except Exception:  # noqa: BLE001
                    pass
            return _DefWindowProcW(hwnd, msg, wparam, lparam)

    def _dispatch(self, hwnd, msg: int, wparam: int, lparam: int) -> int:
        if msg == WM_TIMER:
            if self._on_timer is not None and wparam in self._timer_ids:
                self._on_timer()
            return 0
        if msg == WM_LBUTTONDOWN:
            cx, cy = cursor_pos()
            self._drag = {"cursor": (cx, cy), "origin": (self.x, self.y), "moved": False}
            _SetCapture(hwnd)
            return 0
        if msg == WM_MOUSEMOVE:
            drag = self._drag
            if drag is not None:
                cx, cy = cursor_pos()
                dx = cx - drag["cursor"][0]
                dy = cy - drag["cursor"][1]
                if not drag["moved"]:
                    if abs(dx) + abs(dy) <= 4:
                        return 0
                    drag["moved"] = True
                if self._on_drag_move is not None:
                    self._on_drag_move(drag["origin"][0] + dx, drag["origin"][1] + dy)
            return 0
        if msg == WM_LBUTTONUP:
            drag = self._drag
            self._drag = None
            if drag is not None:
                _ReleaseCapture()
                if drag["moved"]:
                    if self._on_drag_end is not None:
                        self._on_drag_end(self.x, self.y)
                elif self._on_click is not None:
                    self._on_click()
            return 0
        if msg == WM_CAPTURECHANGED:
            self._drag = None
            return 0
        if msg == WM_RBUTTONUP:
            if self._on_right_click is not None:
                self._on_right_click()
            return 0
        if msg == WM_TRAY:
            event = lparam & 0xFFFF
            if event == WM_LBUTTONUP:
                if self._on_tray_click is not None:
                    self._on_tray_click()
            elif event == WM_RBUTTONUP:
                if self._on_tray_menu is not None:
                    self._on_tray_menu()
            return 0
        if msg == WM_ERASEBKGND:
            return 1
        if msg == WM_CLOSE:
            _DestroyWindow(hwnd)
            return 0
        if msg == WM_DESTROY:
            self._cleanup()
            if self._on_destroy is not None:
                self._on_destroy()
            _PostQuitMessage(0)
            return 0
        return _DefWindowProcW(hwnd, msg, wparam, lparam)

    def _release_gdi(self) -> None:
        if self._mem_dc:
            if self._old_bitmap:
                _SelectObject(self._mem_dc, self._old_bitmap)
                self._old_bitmap = None
            _DeleteDC(self._mem_dc)
            self._mem_dc = None
        if self._bitmap:
            _DeleteObject(self._bitmap)
            self._bitmap = None
        if self._screen_dc:
            _ReleaseDC(None, self._screen_dc)
            self._screen_dc = None

    def _cleanup(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self.hwnd:
            for tid in self._timer_ids:
                _KillTimer(self.hwnd, tid)
            self._timer_ids = []
        self._release_gdi()
        self.hwnd = None

    def _unregister_class(self) -> None:
        if self._class_registered:
            self._class_registered = False
            _UnregisterClassW(self._class_name, self._hinstance)


def run_message_loop() -> None:
    msg = MSG()
    while True:
        ret = _GetMessageW(ctypes.byref(msg), None, 0, 0)
        if ret == 0 or ret == -1:
            break
        _TranslateMessage(ctypes.byref(msg))
        _DispatchMessageW(ctypes.byref(msg))


class WinMenu:
    """对 CreatePopupMenu/AppendMenuW 的简单封装。"""

    def __init__(self) -> None:
        self.handle = _CreatePopupMenu()
        if not self.handle:
            raise ctypes.WinError(ctypes.get_last_error())
        self._children: List["WinMenu"] = []

    def add_item(self, cmd_id: int, label: str, checked: bool = False, enabled: bool = True) -> None:
        flags = MF_STRING
        if checked:
            flags |= MF_CHECKED
        if not enabled:
            flags |= MF_GRAYED
        if not _AppendMenuW(self.handle, flags, int(cmd_id), label):
            raise ctypes.WinError(ctypes.get_last_error())

    def add_separator(self) -> None:
        if not _AppendMenuW(self.handle, MF_SEPARATOR, 0, None):
            raise ctypes.WinError(ctypes.get_last_error())

    def add_submenu(self, label: str) -> "WinMenu":
        child = WinMenu()
        if not _AppendMenuW(self.handle, MF_POPUP, int(child.handle), label):
            child.destroy()
            raise ctypes.WinError(ctypes.get_last_error())
        self._children.append(child)
        return child

    def track(self, hwnd: int, x: int, y: int) -> Optional[int]:
        """在屏幕坐标 (x, y) 弹出菜单，返回被点中的命令 id；取消返回 None。"""
        _SetForegroundWindow(hwnd)
        cmd = _TrackPopupMenuEx(self.handle, TPM_RIGHTBUTTON | TPM_RETURNCMD, int(x), int(y), hwnd, None)
        _PostMessageW(hwnd, WM_NULL, 0, 0)
        return int(cmd) if cmd else None

    def destroy(self) -> None:
        # DestroyMenu 会级联销毁通过 MF_POPUP 挂上来的子菜单，不能重复销毁子菜单句柄
        self._children = []
        if self.handle:
            _DestroyMenu(self.handle)
            self.handle = None


class TrayIcon:
    """任务栏托盘图标，通过窗口消息 WM_TRAY 回调鼠标事件。"""

    def __init__(self, hwnd: int, icon_path: str, tip: str) -> None:
        self.hwnd = hwnd
        self.uid = 1
        cx = max(16, int(_GetSystemMetrics(SM_CXSMICON)))
        cy = max(16, int(_GetSystemMetrics(SM_CYSMICON)))
        self.hicon = _LoadImageW(None, icon_path, IMAGE_ICON, cx, cy, LR_LOADFROMFILE)
        self.data = NOTIFYICONDATAW()
        self.data.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        self.data.hWnd = hwnd
        self.data.uID = self.uid
        self.data.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
        self.data.uCallbackMessage = WM_TRAY
        self.data.hIcon = self.hicon or None
        self.data.szTip = tip
        if not _ShellNotifyIconW(NIM_ADD, ctypes.byref(self.data)):
            if self.hicon:
                _DestroyIcon(self.hicon)
                self.hicon = None
            raise OSError("托盘图标添加失败")
        self._added = True

    def set_tip(self, tip: str) -> None:
        if not self._added:
            return
        self.data.szTip = tip[:127]
        _ShellNotifyIconW(NIM_MODIFY, ctypes.byref(self.data))

    def remove(self) -> None:
        if not self._added:
            return
        self._added = False
        _ShellNotifyIconW(NIM_DELETE, ctypes.byref(self.data))
        if self.hicon:
            _DestroyIcon(self.hicon)
            self.hicon = None
