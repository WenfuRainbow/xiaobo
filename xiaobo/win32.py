"""Win32 底层封装：分层透明窗口、托盘图标、弹出菜单、多屏/全屏/锁屏与热键。

核心机制：
- 窗口启用 WS_EX_LAYERED | WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE，
  并拦截 WM_MOUSEACTIVATE 返回 MA_NOACTIVATE，确保点击/拖拽绝不抢占工作窗口焦点。
- UpdateLayeredWindow 零拷贝直写 DIB，支持 SourceConstantAlpha 透明度与运行时缩放。
- 支持 WS_EX_TRANSPARENT 鼠标穿透、TaskbarCreated 托盘自愈、全屏检测、锁屏暂停与全局热键。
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
try:
    msimg32 = ctypes.WinDLL("msimg32", use_last_error=True)
except OSError:
    msimg32 = None
try:
    wtsapi32 = ctypes.WinDLL("wtsapi32", use_last_error=True)
except OSError:
    wtsapi32 = None

LRESULT = ctypes.c_ssize_t
LONG_PTR = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
HDC = ctypes.c_void_p
HMENU = ctypes.c_void_p
HICON = ctypes.c_void_p
HBITMAP = ctypes.c_void_p
HGDIOBJ = ctypes.c_void_p
HMONITOR = ctypes.c_void_p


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


class MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", RECT),
        ("rcWork", RECT),
        ("dwFlags", wintypes.DWORD),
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


class TRACKMOUSEEVENT(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("hwndTrack", wintypes.HWND),
        ("dwHoverTime", wintypes.DWORD),
    ]


class LASTINPUTINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.UINT),
        ("dwTime", wintypes.DWORD),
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
_RegisterWindowMessageW = _proto(user32, "RegisterWindowMessageW", wintypes.UINT, wintypes.LPCWSTR)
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
_GetWindowLongPtrW = _proto(
    user32,
    "GetWindowLongPtrW" if ctypes.sizeof(ctypes.c_void_p) == 8 else "GetWindowLongW",
    LONG_PTR,
    wintypes.HWND,
    ctypes.c_int,
)
_SetWindowLongPtrW = _proto(
    user32,
    "SetWindowLongPtrW" if ctypes.sizeof(ctypes.c_void_p) == 8 else "SetWindowLongW",
    LONG_PTR,
    wintypes.HWND,
    ctypes.c_int,
    LONG_PTR,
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
_SetCapture = _proto(user32, "SetCapture", wintypes.HWND, wintypes.HWND)
_ReleaseCapture = _proto(user32, "ReleaseCapture", wintypes.BOOL)
_GetForegroundWindow = _proto(user32, "GetForegroundWindow", wintypes.HWND)
_SetForegroundWindow = _proto(user32, "SetForegroundWindow", wintypes.BOOL, wintypes.HWND)
_LoadCursorW = _proto(user32, "LoadCursorW", ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)
_LoadImageW = _proto(
    user32,
    "LoadImageW",
    ctypes.c_void_p,
    ctypes.c_void_p,
    wintypes.LPCWSTR,
    wintypes.UINT,
    ctypes.c_int,
    ctypes.c_int,
    wintypes.UINT,
)
_DestroyIcon = _proto(user32, "DestroyIcon", wintypes.BOOL, HICON)
_GetDC = _proto(user32, "GetDC", HDC, wintypes.HWND)
_ReleaseDC = _proto(user32, "ReleaseDC", ctypes.c_int, wintypes.HWND, HDC)
_GetSystemMetrics = _proto(user32, "GetSystemMetrics", ctypes.c_int, ctypes.c_int)
_SystemParametersInfoW = _proto(
    user32, "SystemParametersInfoW", wintypes.BOOL, wintypes.UINT, wintypes.UINT, ctypes.c_void_p, wintypes.UINT
)
_MessageBoxW = _proto(user32, "MessageBoxW", ctypes.c_int, wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.UINT)
_MonitorFromPoint = _proto(user32, "MonitorFromPoint", HMONITOR, POINT, wintypes.DWORD)
_GetMonitorInfoW = _proto(user32, "GetMonitorInfoW", wintypes.BOOL, HMONITOR, ctypes.POINTER(MONITORINFO))
_RegisterHotKey = _proto(user32, "RegisterHotKey", wintypes.BOOL, wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT)
_UnregisterHotKey = _proto(user32, "UnregisterHotKey", wintypes.BOOL, wintypes.HWND, ctypes.c_int)
_TrackMouseEvent = _proto(user32, "TrackMouseEvent", wintypes.BOOL, ctypes.POINTER(TRACKMOUSEEVENT))
_GetLastInputInfo = _proto(user32, "GetLastInputInfo", wintypes.BOOL, ctypes.POINTER(LASTINPUTINFO))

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
_SetStretchBltMode = _proto(gdi32, "SetStretchBltMode", ctypes.c_int, HDC, ctypes.c_int)
_StretchBlt = _proto(
    gdi32,
    "StretchBlt",
    wintypes.BOOL,
    HDC,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    HDC,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    wintypes.DWORD,
)
if msimg32 is not None:
    try:
        _AlphaBlend = _proto(
            msimg32,
            "AlphaBlend",
            wintypes.BOOL,
            HDC,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            HDC,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            BLENDFUNCTION,
        )
    except AttributeError:
        _AlphaBlend = None
else:
    _AlphaBlend = None
_CreateSolidBrush = _proto(gdi32, "CreateSolidBrush", HGDIOBJ, wintypes.DWORD)
_CreatePen = _proto(gdi32, "CreatePen", HGDIOBJ, ctypes.c_int, ctypes.c_int, wintypes.DWORD)
_RoundRect = _proto(
    gdi32,
    "RoundRect",
    wintypes.BOOL,
    HDC,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
)
_CreateFontW = _proto(
    gdi32,
    "CreateFontW",
    HGDIOBJ,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    wintypes.DWORD,
    wintypes.DWORD,
    wintypes.DWORD,
    wintypes.DWORD,
    wintypes.DWORD,
    wintypes.DWORD,
    wintypes.DWORD,
    wintypes.DWORD,
    wintypes.LPCWSTR,
)
_SetBkMode = _proto(gdi32, "SetBkMode", ctypes.c_int, HDC, ctypes.c_int)
_SetTextColor = _proto(gdi32, "SetTextColor", wintypes.DWORD, HDC, wintypes.DWORD)
_DrawTextW = _proto(
    user32,
    "DrawTextW",
    ctypes.c_int,
    HDC,
    wintypes.LPCWSTR,
    ctypes.c_int,
    ctypes.POINTER(RECT),
    wintypes.UINT,
)
try:
    _GetDpiForWindow = _proto(user32, "GetDpiForWindow", wintypes.UINT, wintypes.HWND)
except AttributeError:
    _GetDpiForWindow = None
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

# ---- 菜单、托盘与全屏检测 ----
_CreatePopupMenu = _proto(user32, "CreatePopupMenu", HMENU)
_AppendMenuW = _proto(user32, "AppendMenuW", wintypes.BOOL, HMENU, wintypes.UINT, ctypes.c_size_t, wintypes.LPCWSTR)
_TrackPopupMenuEx = _proto(
    user32, "TrackPopupMenuEx", wintypes.BOOL, HMENU, wintypes.UINT, ctypes.c_int, ctypes.c_int, wintypes.HWND, ctypes.c_void_p
)
_DestroyMenu = _proto(user32, "DestroyMenu", wintypes.BOOL, HMENU)
_ShellNotifyIconW = _proto(shell32, "Shell_NotifyIconW", wintypes.BOOL, wintypes.DWORD, ctypes.POINTER(NOTIFYICONDATAW))
try:
    _SHQueryUserNotificationState = _proto(
        shell32, "SHQueryUserNotificationState", ctypes.c_long, ctypes.POINTER(ctypes.c_int)
    )
except AttributeError:
    _SHQueryUserNotificationState = None

if wtsapi32 is not None:
    try:
        _WTSRegisterSessionNotification = _proto(
            wtsapi32, "WTSRegisterSessionNotification", wintypes.BOOL, wintypes.HWND, wintypes.DWORD
        )
        _WTSUnRegisterSessionNotification = _proto(
            wtsapi32, "WTSUnRegisterSessionNotification", wintypes.BOOL, wintypes.HWND
        )
    except AttributeError:
        _WTSRegisterSessionNotification = None
        _WTSUnRegisterSessionNotification = None
else:
    _WTSRegisterSessionNotification = None
    _WTSUnRegisterSessionNotification = None

# ---- 内核 ----
_CreateMutexW = _proto(kernel32, "CreateMutexW", wintypes.HANDLE, ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR)
_GetTickCount = _proto(kernel32, "GetTickCount", wintypes.DWORD)
_GetTickCount64 = _proto(kernel32, "GetTickCount64", ctypes.c_ulonglong)
_CloseHandle = _proto(kernel32, "CloseHandle", wintypes.BOOL, wintypes.HANDLE)

# ---- 常量 ----
WM_DESTROY = 0x0002
WM_CLOSE = 0x0010
WM_QUERYENDSESSION = 0x0011
WM_ERASEBKGND = 0x0014
WM_ENDSESSION = 0x0016
WM_SETTINGCHANGE = 0x001A
WM_MOUSEACTIVATE = 0x0021
WM_DISPLAYCHANGE = 0x007E
WM_TIMER = 0x0113
WM_MOUSEMOVE = 0x0200
WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
WM_RBUTTONUP = 0x0205
WM_CAPTURECHANGED = 0x0215
WM_MOUSEHOVER = 0x02A1
WM_MOUSELEAVE = 0x02A3
WM_WTSSESSION_CHANGE = 0x02B1
WM_DPICHANGED = 0x02E0
WM_HOTKEY = 0x0312
WM_NULL = 0x0000
WM_APP = 0x8000
WM_TRAY = WM_APP + 1
WM_PACK_READY = WM_APP + 2

MA_NOACTIVATE = 3
WS_POPUP = 0x80000000
WS_EX_TOPMOST = 0x00000008
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_LAYERED = 0x00080000
WS_EX_NOACTIVATE = 0x08000000
GWL_EXSTYLE = -20

SW_HIDE = 0
SW_SHOWNOACTIVATE = 4
SW_SHOW = 5

HWND_TOPMOST = ctypes.c_void_p(-1)
HWND_NOTOPMOST = ctypes.c_void_p(-2)
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010
SWP_FRAMECHANGED = 0x0020

ULW_ALPHA = 0x00000002
AC_SRC_OVER = 0x00
AC_SRC_ALPHA = 0x01
DIB_RGB_COLORS = 0
BI_RGB = 0
HALFTONE = 4
SRCCOPY = 0x00CC0020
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
MONITOR_DEFAULTTONEAREST = 2

NIM_ADD = 0
NIM_MODIFY = 1
NIM_DELETE = 2
NIF_MESSAGE = 0x00000001
NIF_ICON = 0x00000002
NIF_TIP = 0x00000004
NIF_INFO = 0x00000010
NIIF_INFO = 0x00000001

MB_OK = 0x00000000
MB_ICONERROR = 0x00000010
ERROR_ALREADY_EXISTS = 183

QUNS_BUSY = 2
QUNS_RUNNING_D3D_FULL_SCREEN = 3
QUNS_PRESENTATION_MODE = 4

NOTIFY_FOR_THIS_SESSION = 0
WTS_SESSION_LOCK = 0x7
WTS_SESSION_UNLOCK = 0x8

TME_HOVER = 0x00000001
TME_LEAVE = 0x00000002

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_NOREPEAT = 0x4000
VK_L = 0x4C
VK_X = 0x58
HOTKEY_TOGGLE_ID = 1
HOTKEY_CLICK_THROUGH_ID = 2


def now_ms() -> int:
    return int(_GetTickCount64())


def get_idle_input_ms() -> int:
    """隐私安全地获取距离上次系统键鼠输入的毫秒数（仅读取空闲时长，绝不记录按键内容）。"""
    lii = LASTINPUTINFO()
    lii.cbSize = ctypes.sizeof(LASTINPUTINFO)
    try:
        if _GetLastInputInfo(ctypes.byref(lii)):
            tick = int(_GetTickCount())
            return (tick - int(lii.dwTime)) & 0xFFFFFFFF
    except Exception:  # noqa: BLE001
        pass
    return 0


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
    except Exception:  # noqa: BLE001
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


def get_dpi_for_window(hwnd: Optional[int]) -> int:
    """获取窗口所在显示器的 DPI（默认 96）。"""
    if hwnd and _GetDpiForWindow is not None:
        try:
            dpi = int(_GetDpiForWindow(hwnd))
            if dpi >= 96:
                return dpi
        except Exception:  # noqa: BLE001
            pass
    return 96


def render_dynamic_bubble(text: str, width: int = 236, height: int = 32) -> bytes:
    """纯 Win32 GDI 运行时渲染 236×32 预乘 BGRA 气泡条（用于动态台词与提醒文案）。"""
    screen_dc = _GetDC(None)
    if not screen_dc:
        return bytes(width * height * 4)
    mem_dc = bitmap = old_bmp = None
    brush = pen = font = None
    try:
        mem_dc, bitmap, old_bmp, bits = _create_dib(screen_dc, width, height)
        total = width * height * 4
        ctypes.memset(bits, 0, total)

        # 用非零标记色绘制圆角胶囊（暖米白 #FFFBF2 -> BGR: 0x00F2FBFF）
        brush = _CreateSolidBrush(0x00F2FBFF)
        pen = _CreatePen(0, 1, 0x00AEC2D6)
        old_b = _SelectObject(mem_dc, brush)
        old_p = _SelectObject(mem_dc, pen)
        _RoundRect(mem_dc, 6, 3, width - 6, height - 3, 24, 24)
        _SelectObject(mem_dc, old_b)
        _SelectObject(mem_dc, old_p)

        font = _CreateFontW(-13, 0, 0, 0, 600, 0, 0, 0, 1, 0, 0, 5, 0, "Microsoft YaHei UI")
        old_f = _SelectObject(mem_dc, font)
        _SetBkMode(mem_dc, 1)  # TRANSPARENT
        _SetTextColor(mem_dc, 0x00333B4A)
        rect = RECT(10, 3, width - 10, height - 3)
        # DT_CENTER | DT_VCENTER | DT_SINGLELINE | DT_END_ELLIPSIS
        _DrawTextW(mem_dc, text, -1, ctypes.byref(rect), 0x00000001 | 0x00000004 | 0x00000020 | 0x00008000)
        _SelectObject(mem_dc, old_f)

        raw = bytearray(ctypes.string_at(bits, total))
        # GDI 绘制不会写 alpha 字节：凡是 RGB 非 0 的像素补 alpha=244 并预乘
        for i in range(0, total, 4):
            b, g, r = raw[i], raw[i + 1], raw[i + 2]
            if b or g or r:
                a = 244
                raw[i] = (b * a + 127) // 255
                raw[i + 1] = (g * a + 127) // 255
                raw[i + 2] = (r * a + 127) // 255
                raw[i + 3] = a
        return bytes(raw)
    except Exception:  # noqa: BLE001
        return bytes(width * height * 4)
    finally:
        for obj in (font, pen, brush):
            if obj:
                _DeleteObject(obj)
        if mem_dc:
            if old_bmp:
                _SelectObject(mem_dc, old_bmp)
            _DeleteDC(mem_dc)
        if bitmap:
            _DeleteObject(bitmap)
        _ReleaseDC(None, screen_dc)


def get_work_area() -> Tuple[int, int, int, int]:
    """主屏工作区 (x, y, width, height)，已排除任务栏。"""
    rect = RECT()
    if _SystemParametersInfoW(SPI_GETWORKAREA, 0, ctypes.byref(rect), 0):
        return (rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top)
    return (0, 0, 1920, 1040)


def get_monitor_work_area(x: int, y: int) -> Tuple[int, int, int, int]:
    """获取包含点 (x, y) 的最近显示器工作区 (x, y, width, height)。"""
    mon = _MonitorFromPoint(POINT(int(x), int(y)), MONITOR_DEFAULTTONEAREST)
    if mon:
        info = MONITORINFO()
        info.cbSize = ctypes.sizeof(MONITORINFO)
        if _GetMonitorInfoW(mon, ctypes.byref(info)):
            r = info.rcWork
            return (r.left, r.top, r.right - r.left, r.bottom - r.top)
    return get_work_area()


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


def is_fullscreen_app_active() -> bool:
    """检测当前是否有全屏应用（游戏、全屏视频、演示/投屏模式）。"""
    if _SHQueryUserNotificationState is None:
        return False
    state = ctypes.c_int(0)
    try:
        if _SHQueryUserNotificationState(ctypes.byref(state)) == 0:
            return state.value in (QUNS_BUSY, QUNS_RUNNING_D3D_FULL_SCREEN, QUNS_PRESENTATION_MODE)
    except Exception:  # noqa: BLE001
        pass
    return False


def message_box_error(title: str, text: str) -> None:
    try:
        _MessageBoxW(None, text, title, MB_ICONERROR | MB_OK)
    except Exception:  # noqa: BLE001
        pass


def acquire_single_instance(name: str = "Local\\XiaoboPet.Singleton"):
    """创建单实例互斥量；已有实例或创建失败时返回 None。调用方需保留返回值防止被回收。"""
    handle = _CreateMutexW(None, False, name)
    if not handle:
        return None
    if ctypes.get_last_error() == ERROR_ALREADY_EXISTS:
        _CloseHandle(handle)
        return None
    return handle


def release_single_instance(handle) -> None:
    if handle:
        try:
            _CloseHandle(handle)
        except Exception:  # noqa: BLE001
            pass


def _create_dib(screen_dc, width: int, height: int):
    mem_dc = _CreateCompatibleDC(screen_dc)
    if not mem_dc:
        raise ctypes.WinError(ctypes.get_last_error())
    bmi = BITMAPINFOHEADER()
    bmi.biSize = ctypes.sizeof(BITMAPINFOHEADER)
    bmi.biWidth = width
    bmi.biHeight = -height  # 顶向下
    bmi.biPlanes = 1
    bmi.biBitCount = 32
    bmi.biCompression = BI_RGB
    bits = ctypes.c_void_p()
    bitmap = _CreateDIBSection(
        screen_dc, ctypes.byref(bmi), DIB_RGB_COLORS, ctypes.byref(bits), None, 0
    )
    if not bitmap:
        err = ctypes.get_last_error()
        _DeleteDC(mem_dc)
        raise ctypes.WinError(err)
    old_bitmap = _SelectObject(mem_dc, bitmap)
    if not old_bitmap or not bits.value:
        _DeleteDC(mem_dc)
        _DeleteObject(bitmap)
        raise OSError("位图初始化失败")
    return mem_dc, bitmap, old_bitmap, bits


class PetWindow:
    """无边框、透明、不抢焦点的桌宠窗口。"""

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
        on_drag_start: Optional[Callable[[], None]] = None,
        on_drag_move: Optional[Callable[[int, int], None]] = None,
        on_drag_end: Optional[Callable[[int, int], None]] = None,
        on_timer: Optional[Callable[[int], None]] = None,
        on_right_click: Optional[Callable[[], None]] = None,
        on_tray_click: Optional[Callable[[], None]] = None,
        on_tray_menu: Optional[Callable[[], None]] = None,
        on_hover: Optional[Callable[[], None]] = None,
        on_hotkey: Optional[Callable[[int], None]] = None,
        on_display_change: Optional[Callable[[], None]] = None,
        on_dpi_change: Optional[Callable[[int], None]] = None,
        on_taskbar_created: Optional[Callable[[], None]] = None,
        on_session_lock: Optional[Callable[[bool], None]] = None,
        on_pack_ready: Optional[Callable[[], None]] = None,
        on_destroy: Optional[Callable[[], None]] = None,
        on_error: Optional[Callable[[str], None]] = None,
    ) -> None:
        self.title = title
        self.src_width = int(width)
        self.src_height = int(height)
        self.width = int(width)
        self.height = int(height)
        self.scale = 100
        self.opacity_alpha = 255
        self.click_through = False
        self.x = int(x)
        self.y = int(y)
        self.hwnd: Optional[int] = None

        self._on_click = on_click
        self._on_drag_start = on_drag_start
        self._on_drag_move = on_drag_move
        self._on_drag_end = on_drag_end
        self._on_timer = on_timer
        self._on_right_click = on_right_click
        self._on_tray_click = on_tray_click
        self._on_tray_menu = on_tray_menu
        self._on_hover = on_hover
        self._on_hotkey = on_hotkey
        self._on_display_change = on_display_change
        self._on_dpi_change = on_dpi_change
        self._on_taskbar_created = on_taskbar_created
        self._on_session_lock = on_session_lock
        self._on_pack_ready = on_pack_ready
        self._on_destroy = on_destroy
        self._on_error = on_error

        self._drag = None
        self._tracking_hover = False
        self._timer_ids: set[int] = set()
        self._hotkey_ids: set[int] = set()
        self._wts_registered = False
        self._closed = False
        self._class_registered = False
        self._class_name = "XiaoboPetWindow.%d.%d" % (os.getpid(), id(self))
        self._msg_taskbar_created = int(_RegisterWindowMessageW("TaskbarCreated"))

        self._hinstance = _GetModuleHandleW(None)
        self._big_icon = _LoadImageW(None, icon_path, IMAGE_ICON, 0, 0, LR_LOADFROMFILE)
        self._small_icon = _LoadImageW(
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
        wc.hIcon = self._big_icon or self._small_icon or None
        wc.hCursor = self._cursor
        wc.hbrBackground = None
        wc.lpszMenuName = None
        wc.lpszClassName = self._class_name
        wc.hIconSm = self._small_icon or self._big_icon or None
        if not _RegisterClassExW(ctypes.byref(wc)):
            err = ctypes.get_last_error()
            self._destroy_icons()
            raise ctypes.WinError(err)
        self._class_registered = True

        ex_style = WS_EX_LAYERED | WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE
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
            self._destroy_icons()
            raise ctypes.WinError(err)

        self._screen_dc = _GetDC(None)
        self._surface = None
        self._mem_dc = None
        self._bitmap = None
        self._old_bitmap = None
        self._bits = None
        self._scaled_dc = None
        self._scaled_bitmap = None
        self._scaled_old_bitmap = None
        self._scaled_bits = None

        try:
            self._mem_dc, self._bitmap, self._old_bitmap, self._bits = _create_dib(
                self._screen_dc, self.src_width, self.src_height
            )
        except Exception:
            self._release_gdi()
            _DestroyWindow(self.hwnd)
            self.hwnd = None
            self._unregister_class()
            self._destroy_icons()
            raise

        if _WTSRegisterSessionNotification is not None:
            if _WTSRegisterSessionNotification(self.hwnd, NOTIFY_FOR_THIS_SESSION):
                self._wts_registered = True

    # ---- 窗口与渲染操作 ----

    def set_opacity(self, percent: int) -> None:
        p = max(10, min(100, int(percent)))
        self.opacity_alpha = max(25, min(255, int(round(255 * p / 100.0))))

    def set_scale(self, percent: int, dpi: int = 96) -> Tuple[int, int]:
        eff = max(50, min(300, int(round(int(percent) * max(96, int(dpi)) / 96.0))))
        if eff == self.scale:
            return (self.width, self.height)
        width = max(1, round(self.src_width*eff/100))
        height = max(1, round(self.src_height*eff/100))
        replacement = None
        if eff != 100:
            replacement = _create_dib(self._screen_dc, width, height)
        self._release_scaled_gdi()
        self.scale, self.width, self.height = eff, width, height
        if replacement:
            self._scaled_dc, self._scaled_bitmap, self._scaled_old_bitmap, self._scaled_bits = replacement
            _SetStretchBltMode(self._scaled_dc, HALFTONE)
        return self.width, self.height

    def drawing_surface(self):
        """只在窗口生命周期内有效。交给合成器直接写入源 DIB。"""
        if self._surface is None:
            n = self.src_width*self.src_height*4
            self._surface = memoryview((ctypes.c_ubyte*n).from_address(self._bits.value)).cast("B")
        return self._surface

    def set_click_through(self, enabled: bool) -> None:
        self.click_through = bool(enabled)
        if not self.hwnd:
            return
        style = int(_GetWindowLongPtrW(self.hwnd, GWL_EXSTYLE))
        if self.click_through:
            style |= WS_EX_TRANSPARENT
        else:
            style &= ~WS_EX_TRANSPARENT
        _SetWindowLongPtrW(self.hwnd, GWL_EXSTYLE, style)
        _SetWindowPos(
            self.hwnd,
            None,
            0,
            0,
            0,
            0,
            SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE | SWP_FRAMECHANGED,
        )

    def register_hotkey(self, hotkey_id: int, modifiers: int, vk: int) -> bool:
        if not self.hwnd:
            return False
        if _RegisterHotKey(self.hwnd, int(hotkey_id), int(modifiers), int(vk)):
            self._hotkey_ids.add(int(hotkey_id))
            return True
        return False

    def post_pack_ready(self) -> None:
        if self.hwnd:
            _PostMessageW(self.hwnd, WM_PACK_READY, 0, 0)

    def paint(self, buffer) -> None:
        """零拷贝提交整窗预乘 BGRA 位图并更新窗口位置、透明度与缩放。"""
        if not self.hwnd:
            return
        expected = self.src_width * self.src_height * 4
        if len(buffer) != expected:
            raise ValueError("位图长度不符：%d" % len(buffer))
        if buffer is self._surface:
            pass
        elif isinstance(buffer, bytearray):
            src_buf = (ctypes.c_char * expected).from_buffer(buffer)
            ctypes.memmove(self._bits, src_buf, expected)
        else:
            ctypes.memmove(self._bits, buffer, expected)

        if self.scale != 100 and self._scaled_dc:
            ctypes.memset(self._scaled_bits, 0, self.width * self.height * 4)
            if _AlphaBlend is not None:
                ok = _AlphaBlend(
                    self._scaled_dc,
                    0,
                    0,
                    self.width,
                    self.height,
                    self._mem_dc,
                    0,
                    0,
                    self.src_width,
                    self.src_height,
                    BLENDFUNCTION(AC_SRC_OVER, 0, 255, AC_SRC_ALPHA),
                )
            else:
                ok = _StretchBlt(
                    self._scaled_dc,
                    0,
                    0,
                    self.width,
                    self.height,
                    self._mem_dc,
                    0,
                    0,
                    self.src_width,
                    self.src_height,
                    SRCCOPY,
                )
            if not ok:
                raise ctypes.WinError(ctypes.get_last_error())
            present_dc = self._scaled_dc
        else:
            present_dc = self._mem_dc

        dst = POINT(self.x, self.y)
        size = SIZE(self.width, self.height)
        src = POINT(0, 0)
        blend = BLENDFUNCTION(AC_SRC_OVER, 0, self.opacity_alpha, AC_SRC_ALPHA)
        if not _UpdateLayeredWindow(
            self.hwnd,
            self._screen_dc,
            ctypes.byref(dst),
            ctypes.byref(size),
            present_dc,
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
        # SetWindowPos 可同步触发跨屏 DPI 回调，先记录目标，避免覆盖回调修正的位置。
        previous = self.x, self.y
        self.x, self.y = x, y
        if not _SetWindowPos(self.hwnd, None, x, y, 0, 0, SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE):
            self.x, self.y = previous
            raise ctypes.WinError(ctypes.get_last_error())

    def rebase_drag(self):
        if self._drag is not None:
            self._drag.update(cursor=cursor_pos(), origin=(self.x, self.y))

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
        ms = max(10, int(interval_ms))
        if not _SetTimer(self.hwnd, int(timer_id), ms, None):
            raise ctypes.WinError(ctypes.get_last_error())
        self._timer_ids.add(int(timer_id))

    def kill_timer(self, timer_id: int) -> None:
        tid = int(timer_id)
        if self.hwnd and tid in self._timer_ids:
            _KillTimer(self.hwnd, tid)
            self._timer_ids.discard(tid)

    def destroy(self) -> None:
        if self.hwnd:
            _DestroyWindow(self.hwnd)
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

    def _request_hover_tracking(self, hwnd) -> None:
        if self._tracking_hover:
            return
        tme = TRACKMOUSEEVENT()
        tme.cbSize = ctypes.sizeof(TRACKMOUSEEVENT)
        tme.dwFlags = TME_HOVER | TME_LEAVE
        tme.hwndTrack = hwnd
        tme.dwHoverTime = 600
        if _TrackMouseEvent(ctypes.byref(tme)):
            self._tracking_hover = True

    def _dispatch(self, hwnd, msg: int, wparam: int, lparam: int) -> int:
        if self._msg_taskbar_created and msg == self._msg_taskbar_created:
            if self._on_taskbar_created is not None:
                self._on_taskbar_created()
            return 0
        if msg == WM_MOUSEACTIVATE:
            return MA_NOACTIVATE
        if msg == WM_TIMER:
            if self._on_timer is not None and wparam in self._timer_ids:
                self._on_timer(wparam)
            return 0
        if msg == WM_PACK_READY:
            if self._on_pack_ready is not None:
                self._on_pack_ready()
            return 0
        if msg == WM_HOTKEY:
            if self._on_hotkey is not None:
                self._on_hotkey(wparam)
            return 0
        if msg == WM_DPICHANGED:
            dpi = wparam & 0xFFFF
            if self._on_dpi_change is not None and dpi >= 96:
                rect = ctypes.cast(lparam, ctypes.POINTER(RECT)).contents if lparam else None
                suggested = (rect.left, rect.top, rect.right, rect.bottom) if rect else None
                self._on_dpi_change(dpi, suggested)
            if self._on_display_change is not None:
                self._on_display_change()
            return 0
        if msg in (WM_DISPLAYCHANGE, WM_SETTINGCHANGE):
            if self._on_display_change is not None:
                self._on_display_change()
            return 0
        if msg == WM_WTSSESSION_CHANGE:
            if self._on_session_lock is not None:
                if wparam == WTS_SESSION_LOCK:
                    self._on_session_lock(True)
                elif wparam == WTS_SESSION_UNLOCK:
                    self._on_session_lock(False)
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
                    if self._on_drag_start is not None:
                        self._on_drag_start()
                if self._on_drag_move is not None:
                    self._on_drag_move(drag["origin"][0] + dx, drag["origin"][1] + dy)
            else:
                self._request_hover_tracking(hwnd)
            return 0
        if msg == WM_MOUSEHOVER:
            self._tracking_hover = False
            if self._drag is None and self._on_hover is not None:
                self._on_hover()
            return 0
        if msg == WM_MOUSELEAVE:
            self._tracking_hover = False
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
            drag = self._drag
            self._drag = None
            if drag is not None and drag.get("moved") and self._on_drag_end is not None:
                self._on_drag_end(self.x, self.y)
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
        if msg == WM_QUERYENDSESSION:
            return 1
        if msg == WM_ENDSESSION:
            if wparam:
                _DestroyWindow(hwnd)
            return 0
        if msg == WM_CLOSE:
            _DestroyWindow(hwnd)
            return 0
        if msg == WM_DESTROY:
            self._cleanup()
            try:
                if self._on_destroy is not None:
                    self._on_destroy()
            finally:
                for field in tuple(vars(self)):
                    if field.startswith("_on_"):
                        setattr(self, field, None)
                _PostQuitMessage(0)
            return 0
        return _DefWindowProcW(hwnd, msg, wparam, lparam)

    def _release_scaled_gdi(self) -> None:
        if self._scaled_dc:
            if self._scaled_old_bitmap:
                _SelectObject(self._scaled_dc, self._scaled_old_bitmap)
                self._scaled_old_bitmap = None
            _DeleteDC(self._scaled_dc)
            self._scaled_dc = None
        if self._scaled_bitmap:
            _DeleteObject(self._scaled_bitmap)
            self._scaled_bitmap = None
        self._scaled_bits = None

    def _release_gdi(self) -> None:
        if self._surface is not None:
            self._surface.release()
            self._surface = None
        self._release_scaled_gdi()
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

    def _destroy_icons(self) -> None:
        if getattr(self, "_big_icon", None):
            _DestroyIcon(self._big_icon)
            self._big_icon = None
        if getattr(self, "_small_icon", None):
            _DestroyIcon(self._small_icon)
            self._small_icon = None

    def _cleanup(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self.hwnd:
            for tid in list(self._timer_ids):
                _KillTimer(self.hwnd, tid)
            self._timer_ids.clear()
            for hid in list(self._hotkey_ids):
                _UnregisterHotKey(self.hwnd, hid)
            self._hotkey_ids.clear()
            if self._wts_registered and _WTSUnRegisterSessionNotification is not None:
                _WTSUnRegisterSessionNotification(self.hwnd)
                self._wts_registered = False
        self._release_gdi()
        self._destroy_icons()
        self.hwnd = None

    def _unregister_class(self) -> None:
        if self._class_registered:
            self._class_registered = False
            _UnregisterClassW(self._class_name, self._hinstance)


def run_message_loop() -> None:
    msg = MSG()
    while True:
        ret = _GetMessageW(ctypes.byref(msg), None, 0, 0)
        if ret == -1:
            raise ctypes.WinError(ctypes.get_last_error())
        if ret == 0:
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
        previous = _GetForegroundWindow()
        _SetForegroundWindow(hwnd)
        cmd = _TrackPopupMenuEx(self.handle, TPM_RIGHTBUTTON | TPM_RETURNCMD, int(x), int(y), hwnd, None)
        _PostMessageW(hwnd, WM_NULL, 0, 0)
        if previous and previous != hwnd and _GetForegroundWindow() == hwnd:
            _SetForegroundWindow(previous)
        return int(cmd) if cmd else None

    def destroy(self) -> None:
        self._children = []
        if self.handle:
            _DestroyMenu(self.handle)
            self.handle = None


class TrayIcon:
    """任务栏托盘图标，支持 Explorer 重启重建与原生气泡通知。"""

    def __init__(self, hwnd: int, icon_path: str, tip: str) -> None:
        self.hwnd = hwnd
        self.uid = 1
        self._tip = tip[:127]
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
        self.data.szTip = self._tip
        if not _ShellNotifyIconW(NIM_ADD, ctypes.byref(self.data)):
            if self.hicon:
                _DestroyIcon(self.hicon)
                self.hicon = None
            raise OSError("托盘图标添加失败")
        self._added = True

    def recreate(self) -> bool:
        """Explorer 重启后重新向任务栏注册托盘图标。"""
        self.data.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
        self.data.szTip = self._tip
        ok = bool(_ShellNotifyIconW(NIM_ADD, ctypes.byref(self.data)))
        if not ok:
            ok = bool(_ShellNotifyIconW(NIM_MODIFY, ctypes.byref(self.data)))
        self._added = ok
        return ok

    def set_tip(self, tip: str) -> None:
        self._tip = tip[:127]
        if not self._added:
            return
        self.data.uFlags = NIF_TIP
        self.data.szTip = self._tip
        _ShellNotifyIconW(NIM_MODIFY, ctypes.byref(self.data))

    def show_balloon(self, title: str, text: str) -> None:
        if not self._added:
            return
        self.data.uFlags = NIF_INFO
        self.data.szInfoTitle = title[:63]
        self.data.szInfo = text[:255]
        self.data.dwInfoFlags = NIIF_INFO
        _ShellNotifyIconW(NIM_MODIFY, ctypes.byref(self.data))

    def remove(self) -> None:
        if self._added:
            self._added = False
            _ShellNotifyIconW(NIM_DELETE, ctypes.byref(self.data))
        if self.hicon:
            _DestroyIcon(self.hicon)
            self.hicon = None
