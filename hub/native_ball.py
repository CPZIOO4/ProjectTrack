"""Layered Win32 floating ball, input handling and notification-area menu."""

import ctypes as ct
import logging
import queue
import time
from ctypes import wintypes as w

from PIL import Image

from .desktop_assets import ball_image
from .dock import Anchor, Area, ball_slice, dragged, initial, settle
from .runtime import ASSETS
from .windows import bind

LOG = logging.getLogger("projecttrack.desktop")
CLASS = "ProjectTrack.FloatingBall"
BALL_TITLE = "ProjectTrack 悬浮球"
COMMAND_MESSAGE = 0x8001
REOPEN_MESSAGE = 0x8002
TRAY_MESSAGE = 0x8003
WNDPROC = ct.WINFUNCTYPE(ct.c_ssize_t, w.HWND, w.UINT, w.WPARAM, w.LPARAM)


class WindowClass(ct.Structure):
    _fields_ = [("style", w.UINT), ("proc", WNDPROC), ("class_extra", ct.c_int), ("window_extra", ct.c_int),
                ("instance", w.HANDLE), ("icon", w.HANDLE), ("cursor", w.HANDLE), ("brush", w.HANDLE),
                ("menu_name", w.LPCWSTR), ("class_name", w.LPCWSTR)]


class MonitorInfo(ct.Structure):
    _fields_ = [("size", w.DWORD), ("bounds", w.RECT), ("work", w.RECT), ("flags", w.DWORD)]


class BitmapInfo(ct.Structure):
    _fields_ = [("size", w.DWORD), ("width", w.LONG), ("height", w.LONG),
                ("planes", w.WORD), ("bits", w.WORD), ("compression", w.DWORD), ("image_size", w.DWORD),
                ("xppm", w.LONG), ("yppm", w.LONG), ("used", w.DWORD), ("important", w.DWORD),
                ("colors", w.DWORD)]


class Blend(ct.Structure):
    _fields_ = [("operation", w.BYTE), ("flags", w.BYTE), ("alpha", w.BYTE), ("format", w.BYTE)]


class TrayIcon(ct.Structure):
    _fields_ = [("size", w.DWORD), ("hwnd", w.HWND), ("id", w.UINT), ("flags", w.UINT),
                ("message", w.UINT), ("icon", w.HANDLE), ("tip", w.WCHAR * 128),
                ("state", w.DWORD), ("state_mask", w.DWORD), ("info", w.WCHAR * 256),
                ("version", w.UINT), ("info_title", w.WCHAR * 64), ("info_flags", w.DWORD),
                ("guid", ct.c_ubyte * 16), ("balloon", w.HANDLE)]


def per_monitor_dpi():
    user = ct.WinDLL("user32")
    setting = getattr(user, "SetProcessDpiAwarenessContext", None)
    if setting is not None:
        setting.argtypes, setting.restype = [ct.c_void_p], w.BOOL
        setting(ct.c_void_p(-4))  # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2


class Native:
    def __init__(self):
        self.user = ct.WinDLL("user32", use_last_error=True)
        self.kernel = ct.WinDLL("kernel32", use_last_error=True)
        self.gdi = ct.WinDLL("gdi32", use_last_error=True)
        self.shell = ct.WinDLL("shell32", use_last_error=True)
        self.dwm = ct.WinDLL("dwmapi", use_last_error=True)
        ptr = ct.c_void_p
        for name, args, result in (
            ("RegisterClassW", [ct.POINTER(WindowClass)], w.ATOM),
            ("UnregisterClassW", [w.LPCWSTR, w.HANDLE], w.BOOL),
            ("RegisterWindowMessageW", [w.LPCWSTR], w.UINT),
            ("CreateWindowExW", [w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD, ct.c_int, ct.c_int,
                                 ct.c_int, ct.c_int, w.HWND, w.HANDLE, w.HANDLE, ptr], w.HWND),
            ("DestroyWindow", [w.HWND], w.BOOL),
            ("DefWindowProcW", [w.HWND, w.UINT, w.WPARAM, w.LPARAM], ct.c_ssize_t),
            ("FindWindowW", [w.LPCWSTR, w.LPCWSTR], w.HWND),
            ("ShowWindow", [w.HWND, ct.c_int], w.BOOL),
            ("SetTimer", [w.HWND, ct.c_size_t, w.UINT, ptr], ct.c_size_t),
            ("KillTimer", [w.HWND, ct.c_size_t], w.BOOL),
            ("PostMessageW", [w.HWND, w.UINT, w.WPARAM, w.LPARAM], w.BOOL),
            ("PostQuitMessage", [ct.c_int], None),
            ("GetMessageW", [ct.POINTER(w.MSG), w.HWND, w.UINT, w.UINT], w.BOOL),
            ("TranslateMessage", [ct.POINTER(w.MSG)], w.BOOL),
            ("DispatchMessageW", [ct.POINTER(w.MSG)], ct.c_ssize_t),
            ("GetCursorPos", [ct.POINTER(w.POINT)], w.BOOL),
            ("GetMessagePos", [], w.DWORD),
            ("ClientToScreen", [w.HWND, ct.POINTER(w.POINT)], w.BOOL),
            ("InSendMessageEx", [ct.c_void_p], w.DWORD),
            ("GetAsyncKeyState", [ct.c_int], ct.c_short),
            ("MonitorFromPoint", [w.POINT, w.DWORD], w.HANDLE),
            ("GetMonitorInfoW", [w.HANDLE, ct.POINTER(MonitorInfo)], w.BOOL),
            ("GetDC", [w.HWND], w.HDC),
            ("ReleaseDC", [w.HWND, w.HDC], ct.c_int),
            ("SetCapture", [w.HWND], w.HWND),
            ("ReleaseCapture", [], w.BOOL),
            ("LoadImageW", [w.HANDLE, ptr, w.UINT, ct.c_int, ct.c_int, w.UINT], w.HANDLE),
            ("DestroyIcon", [w.HANDLE], w.BOOL),
            ("CreatePopupMenu", [], w.HANDLE),
            ("AppendMenuW", [w.HANDLE, w.UINT, ct.c_size_t, w.LPCWSTR], w.BOOL),
            ("TrackPopupMenu", [w.HANDLE, w.UINT, ct.c_int, ct.c_int, ct.c_int, w.HWND, ptr], w.UINT),
            ("DestroyMenu", [w.HANDLE], w.BOOL),
            ("GetForegroundWindow", [], w.HWND),
            ("GetWindow", [w.HWND, w.UINT], w.HWND),
            ("SetForegroundWindow", [w.HWND], w.BOOL),
            ("SetWindowPos", [w.HWND, w.HWND, ct.c_int, ct.c_int, ct.c_int, ct.c_int, w.UINT], w.BOOL),
            ("GetWindowLongW", [w.HWND, ct.c_int], w.LONG),
            ("SetWindowLongW", [w.HWND, ct.c_int, w.LONG], w.LONG),
            ("UpdateLayeredWindow", [w.HWND, w.HDC, ct.POINTER(w.POINT), ct.POINTER(w.SIZE),
                                     w.HDC, ct.POINTER(w.POINT), w.DWORD, ct.POINTER(Blend), w.DWORD], w.BOOL),
        ):
            bind(self.user, name, args, result)
        for name, args, result in (
            ("CreateCompatibleDC", [w.HDC], w.HDC),
            ("CreateDIBSection", [w.HDC, ct.POINTER(BitmapInfo), w.UINT, ct.POINTER(ptr), w.HANDLE, w.DWORD],
             w.HANDLE),
            ("SelectObject", [w.HDC, w.HANDLE], w.HANDLE),
            ("DeleteObject", [w.HANDLE], w.BOOL),
            ("DeleteDC", [w.HDC], w.BOOL),
        ):
            bind(self.gdi, name, args, result)
        bind(self.shell, "Shell_NotifyIconW", [w.DWORD, ct.POINTER(TrayIcon)], w.BOOL)
        bind(self.kernel, "GetModuleHandleW", [w.LPCWSTR], w.HANDLE)
        bind(self.dwm, "DwmSetWindowAttribute", [w.HWND, w.DWORD, ptr, w.DWORD], ct.c_long)
        try:
            self.monitor_dpi = bind(ct.WinDLL("shcore"), "GetDpiForMonitor",
                                    [w.HANDLE, ct.c_int, ct.POINTER(w.UINT), ct.POINTER(w.UINT)], ct.c_long)
        except (OSError, AttributeError):
            self.monitor_dpi = None

    def cursor(self):
        point = w.POINT()
        self.user.GetCursorPos(ct.byref(point))
        return point.x, point.y

    def area(self, point):
        handle = self.user.MonitorFromPoint(w.POINT(*point), 2)
        info = MonitorInfo()
        info.size = ct.sizeof(info)
        if not self.user.GetMonitorInfoW(handle, ct.byref(info)):
            raise ct.WinError(ct.get_last_error())
        x, y = w.UINT(96), w.UINT(96)
        if self.monitor_dpi:
            self.monitor_dpi(handle, 0, ct.byref(x), ct.byref(y))
        rect = info.work
        return Area(rect.left, rect.top, rect.right, rect.bottom, max(96, x.value))

    def taskbar_hidden(self, hwnd, *, rounded=False):
        style = self.user.GetWindowLongW(hwnd, -20)
        self.user.SetWindowLongW(hwnd, -20, (style | 0x80) & ~0x40000)
        self.user.SetWindowPos(hwnd, None, 0, 0, 0, 0, 0x37)
        if rounded:
            for attr, value in ((33, 2), (2, 2)):
                val = ct.c_int(value)
                self.dwm.DwmSetWindowAttribute(hwnd, attr, ct.byref(val), ct.sizeof(val))

    def image(self, hwnd, xy, image):
        width, height = image.size
        info = BitmapInfo(40, width, -height, 1, 32)
        bits = ct.c_void_p()
        screen = self.user.GetDC(None)
        mem = self.gdi.CreateCompatibleDC(screen)
        dib = self.gdi.CreateDIBSection(screen, ct.byref(info), 0, ct.byref(bits), None, 0)
        old = None
        try:
            if not screen or not mem or not dib or not bits:
                raise OSError("Could not allocate ball surface")
            old = self.gdi.SelectObject(mem, dib)
            r, g, b, a = image.convert("RGBa").split()
            raw = Image.merge("RGBA", (b, g, r, a)).tobytes()
            ct.memmove(bits, raw, len(raw))
            if not self.user.UpdateLayeredWindow(hwnd, screen, ct.byref(w.POINT(*xy)),
                                                 ct.byref(w.SIZE(width, height)), mem,
                                                 ct.byref(w.POINT()), 0, ct.byref(Blend(0, 0, 255, 1)), 2):
                raise ct.WinError(ct.get_last_error())
        finally:
            if old:
                self.gdi.SelectObject(mem, old)
            if dib:
                self.gdi.DeleteObject(dib)
            if mem:
                self.gdi.DeleteDC(mem)
            if screen:
                self.user.ReleaseDC(None, screen)


class FloatingBall:
    def __init__(self, actions, saved):
        self.actions = actions
        self.saved = saved
        self.native = Native()
        self.user = self.native.user
        self.commands = queue.SimpleQueue()
        self.hwnd = None
        self.position = None
        self.pressed = None
        self.moving = False
        self.fraction = 0
        self.last_hover = time.monotonic()
        self.rect = None
        self.surface = None
        self.surface_key = None
        self.last_drawn = None
        self.tray = None
        self.tray_icon = None
        self.menu_open = False
        self.proc = WNDPROC(self.window_proc)
        self.explorer_message = self.user.RegisterWindowMessageW("TaskbarCreated")

    def post(self, name):
        self.commands.put(name)
        hwnd = self.hwnd
        if hwnd:
            self.user.PostMessageW(hwnd, COMMAND_MESSAGE, 0, 0)

    def run(self):
        instance = self.native.kernel.GetModuleHandleW(None)
        cursor = self.user.LoadImageW(None, ct.c_void_p(32649), 2, 0, 0, 0x8000)
        wc = WindowClass(0, self.proc, 0, 0, instance, None, cursor, None, None, CLASS)
        if not self.user.RegisterClassW(ct.byref(wc)):
            raise ct.WinError(ct.get_last_error())
        try:
            self.area = self.native.area((self.saved.x, self.saved.y) if self.saved else self.native.cursor())
            self.position = (settle(self.area, (self.saved.x, self.saved.y), self.saved.side)
                             if self.saved else initial(self.area))
            flags = 0x80000 | 0x80 | 0x08  # Layered, tool window, topmost
            self.hwnd = self.user.CreateWindowExW(flags, CLASS, BALL_TITLE, 0x80000000, self.position.x,
                                                  self.position.y, self.area.size, self.area.size,
                                                  None, None, instance, None)
            if not self.hwnd:
                raise ct.WinError(ct.get_last_error())
            self.paint(time.monotonic())
            self.user.ShowWindow(self.hwnd, 4)  # SW_SHOWNOACTIVATE
            self.add_tray()
            self.user.SetTimer(self.hwnd, 1, 25, None)
            self.drain()
            message = w.MSG()
            while self.user.GetMessageW(ct.byref(message), None, 0, 0) > 0:
                self.user.TranslateMessage(ct.byref(message))
                self.user.DispatchMessageW(ct.byref(message))
        finally:
            if self.hwnd:
                self.user.DestroyWindow(self.hwnd)
                self.hwnd = None
            self.remove_tray()
            if self.tray_icon:
                self.user.DestroyIcon(self.tray_icon)
            self.user.UnregisterClassW(CLASS, instance)

    def window_proc(self, hwnd, message, wp, lp):
        try:
            if message == 0x0021:  # WM_MOUSEACTIVATE
                return 1  # A real click can activate the tool and capture a drag.
            if message == 0x0113 and self.hwnd:
                self.tick()
            elif message == 0x0201 and self.hwnd:
                point = self.message_point(hwnd, lp)
                self.pressed = point if self.hit_ball(point) else self.native.cursor()
                LOG.debug("Ball down %s cursor=%s", self.pressed, self.native.cursor())
                self.press_at = time.monotonic()
                self.drag_origin = self.position
                self.moving = False
                self.fraction = 0
                # Clicks are explicit user input. A foreground tool window can capture outside its bounds.
                self.user.SetForegroundWindow(hwnd)
                self.user.SetCapture(hwnd)
                self.paint(time.monotonic())
            elif message == 0x0200 and self.pressed is not None:
                self.move_on_drag(self.message_point(hwnd, lp))
            elif message == 0x0202 and self.pressed is not None:
                self.release(self.message_point(hwnd, lp))
            elif message == 0x001F:  # WM_CANCELMODE
                if self.pressed is not None and not self.user.GetAsyncKeyState(1) & 0x8000:
                    self.pressed, self.moving = None, False
                    self.position = settle(self.area, (self.position.x, self.position.y))
            elif message in (0x0205, 0x007B):
                self.popup()
            elif message == TRAY_MESSAGE:
                event = lp & 0xFFFF
                if event in (0x007B, 0x0205):
                    self.popup()
                elif event in (0x0400, 0x0401):
                    self.actions.toggle(self.area, self.position)
            elif message == COMMAND_MESSAGE:
                self.drain()
            elif message == REOPEN_MESSAGE:
                self.actions.open(self.area, self.position)
            elif message == self.explorer_message and self.hwnd:
                self.remove_tray()
                self.add_tray()
            elif message in (0x007E, 0x001A, 0x02E0) and self.position and self.pressed is None:
                self.area = self.native.area((self.position.x + 1, self.position.y + 1))
                self.position = settle(self.area, (self.position.x, self.position.y), self.position.side)
            elif message == 0x0010:  # WM_CLOSE, including tray exit
                self.actions.exit()
                self.user.DestroyWindow(hwnd)
            elif message == 0x0002:  # WM_DESTROY
                self.user.KillTimer(hwnd, 1)
                self.remove_tray()
                self.hwnd = None
                self.user.PostQuitMessage(0)
            else:
                return self.user.DefWindowProcW(hwnd, message, wp, lp)
            return 0
        except Exception:
            LOG.exception("Native ball event failed (%#x)", message)
            return 0

    def message_point(self, hwnd, lp):
        packed = self.user.GetMessagePos()
        if packed and not self.user.InSendMessageEx(None):
            return ct.c_short(packed & 0xFFFF).value, ct.c_short((packed >> 16) & 0xFFFF).value
        local = w.POINT(ct.c_short(lp & 0xFFFF).value, ct.c_short((lp >> 16) & 0xFFFF).value)
        if self.user.ClientToScreen(hwnd, ct.byref(local)):
            return local.x, local.y
        return self.native.cursor()

    def move_on_drag(self, point=None):
        if point is None:
            point = self.native.cursor()
        if not (self.moving or dragged(self.pressed, point)):
            return
        if not self.moving:
            self.actions.collapse()
            self.moving = True
        self.area = self.native.area(point)
        x, y = point[0] - self.pressed[0] + self.drag_origin.x, point[1] - self.pressed[1] + self.drag_origin.y
        self.position = settle(self.area, (x, y), "")
        self.paint(time.monotonic())

    def release(self, point=None):
        self.move_on_drag(point)
        LOG.debug("Ball up %s dragged=%s", point or self.native.cursor(), self.moving)
        self.pressed = None
        self.user.ReleaseCapture()
        if self.moving:
            self.position = settle(self.area, (self.position.x, self.position.y))
            self.actions.save_anchor(self.position)
        else:
            self.actions.toggle(self.area, self.position)
        self.moving = False
        self.last_hover = time.monotonic()

    def hit_ball(self, point):
        return self.rect and self.rect[0] <= point[0] < self.rect[2] and self.rect[1] <= point[1] < self.rect[3]

    def tick(self):
        now = time.monotonic()
        # An inactive tool window may lose mouse capture outside its own region.
        if self.pressed is not None:
            if self.user.GetAsyncKeyState(1) & 0x8000:
                self.move_on_drag()
            elif now - self.press_at > .18:
                self.release()
        if not self.menu_open and self.pressed is None:
            self.actions.check_focus(now)
        if self.hit_ball(self.native.cursor()) or self.pressed is not None or self.actions.opened:
            self.last_hover = now
        target = 1 if self.position.side and now - self.last_hover >= 2.5 else 0
        self.fraction += (target - self.fraction) * .40
        if abs(self.fraction - target) < .015:
            self.fraction = target
        self.paint(now)

    def paint(self, now):
        need, idle, status = self.actions.tallies
        phase = int(now * 12) % 36 if need or idle or status == "RUNNING" else 12
        key = self.area.size, need, idle, status, phase
        if self.surface_key != key:
            self.surface = ball_image(*key)
            self.surface_key = key
        xy, crop = ball_slice(self.area, self.position, self.fraction)
        stamp = key, xy, crop
        if stamp != self.last_drawn:
            self.native.image(self.hwnd, xy, self.surface.crop(crop))
            self.rect = (*xy, xy[0] + crop[2] - crop[0], xy[1] + crop[3])
            self.last_drawn = stamp

    def drain(self):
        while self.hwnd:
            try:
                command = self.commands.get_nowait()
            except queue.Empty:
                break
            if command == "close":
                self.user.DestroyWindow(self.hwnd)
            elif command == "collapse":
                self.actions.collapse()
            elif command == "settings":
                self.actions.open(self.area, self.position, settings=True)

    def add_tray(self):
        if self.tray_icon is None:
            path = ct.create_unicode_buffer(str(ASSETS / "assets" / "ProjectTrack.ico"))
            self.tray_icon = self.user.LoadImageW(None, ct.cast(path, ct.c_void_p), 1, 0, 0, 0x50)
        if not self.tray_icon:
            raise OSError("Tray icon missing")
        data = TrayIcon()
        data.size, data.hwnd, data.id = ct.sizeof(data), self.hwnd, 1
        data.flags, data.message, data.icon, data.tip = 7, TRAY_MESSAGE, self.tray_icon, "ProjectTrack"
        if self.native.shell.Shell_NotifyIconW(0, ct.byref(data)):
            self.tray = data
            data.version = 4
            self.native.shell.Shell_NotifyIconW(4, ct.byref(data))

    def remove_tray(self):
        if self.tray is not None:
            self.native.shell.Shell_NotifyIconW(2, ct.byref(self.tray))
            self.tray = None

    def popup(self):
        menu = self.user.CreatePopupMenu()
        if not menu:
            return
        self.menu_open = True
        try:
            labels = ("收起面板" if self.actions.opened else "展开面板", "重置悬浮球位置", "路径与环境设置",
                      "开机自启", "退出")
            for i, label in enumerate(labels, start=1):
                if i == 5:
                    self.user.AppendMenuW(menu, 0x800, 0, None)
                flags = 0
                if i == 4:
                    flags = 8 if self.actions.autostart.enabled() else 0
                    if not self.actions.autostart.supported:
                        flags |= 1
                self.user.AppendMenuW(menu, flags, i, label)
            self.user.SetForegroundWindow(self.hwnd)
            x, y = self.native.cursor()
            command = self.user.TrackPopupMenu(menu, 0x182, x, y, 0, self.hwnd, None)
            self.user.PostMessageW(self.hwnd, 0, 0, 0)
            if command == 1:
                self.actions.toggle(self.area, self.position)
            elif command == 2:
                self.actions.collapse()
                self.area = self.native.area((x, y))
                self.position = initial(self.area)
                self.fraction = 0
                self.last_hover = time.monotonic()
                self.actions.save_anchor(self.position)
            elif command == 3:
                self.actions.open(self.area, self.position, settings=True)
            elif command == 4:
                self.actions.autostart.toggle()
            elif command == 5:
                self.user.PostMessageW(self.hwnd, 0x0010, 0, 0)
        finally:
            self.menu_open = False
            self.user.DestroyMenu(menu)
