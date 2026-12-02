"""Host the existing dashboard in a hidden, preloaded WebView2 drawer."""

import ctypes as ct
import json
import logging
import os
import socket
import subprocess
import sys
import threading
import time
from ctypes import wintypes as w
from pathlib import Path
from urllib.parse import urlsplit

from .discovery import webview2_available
from .dock import Anchor, drawer_rect
from .native_ball import CLASS, REOPEN_MESSAGE, FloatingBall, Native, per_monitor_dpi
from .runtime import ASSETS, atomically
from .windows import WindowApi, bind

DRAWER_TITLE = "ProjectTrack 看板"
LOG = logging.getLogger("projecttrack.desktop")
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


class Autostart:
    @property
    def supported(self):
        return bool(getattr(sys, "frozen", False))

    @property
    def command(self):
        return subprocess.list2cmdline([sys.executable])

    def enabled(self):
        if not self.supported:
            return False
        import winreg

        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as handle:
                return winreg.QueryValueEx(handle, "ProjectTrack")[0] == self.command
        except OSError:
            return False

    def toggle(self):
        if not self.supported:
            return
        import winreg

        was_enabled = self.enabled()
        try:
            with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as handle:
                if was_enabled:
                    winreg.DeleteValue(handle, "ProjectTrack")
                else:
                    winreg.SetValueEx(handle, "ProjectTrack", 0, winreg.REG_SZ, self.command)
        except OSError:
            show_error("无法更新当前用户的开机自启设置。")


def show_error(message):
    user = ct.WinDLL("user32")
    bind(user, "MessageBoxW", [w.HWND, w.LPCWSTR, w.LPCWSTR, w.UINT], ct.c_int)(
        None, message, "ProjectTrack", 0x10,
    )


def load_anchor(path):
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        x, y, edge = raw["x"], raw["y"], raw["side"]
        if type(x) is int and type(y) is int and edge in ("", "left", "right"):
            return Anchor(x, y, edge)
    except (OSError, ValueError, TypeError, KeyError):
        pass
    return None


class DrawerBridge:
    def __init__(self, controller):
        self._controller = controller

    def drawer_ready(self):
        self._controller.apply_style()
        self._controller.page_ready.set()
        LOG.info("Drawer page ready")
        return True

    def collapse(self):
        self._controller.ball.post("collapse")
        return True

    def browse(self, setting):
        import webview

        if setting not in {"codex_home", "antigravity_home", "codex_exe", "antigravity_exe"}:
            return None
        self._controller.modal = True
        try:
            if setting.endswith("_exe"):
                result = self._controller.window.create_file_dialog(
                    webview.FileDialog.OPEN, allow_multiple=False, file_types=("可执行文件 (*.exe)",),
                )
            else:
                result = self._controller.window.create_file_dialog(webview.FileDialog.FOLDER, allow_multiple=False)
            return str(result[0]) if result else None
        finally:
            self._controller.modal = False

    def copy_extension_address(self):
        return copy_clipboard("chrome://extensions")


def copy_clipboard(text):
    user = ct.WinDLL("user32", use_last_error=True)
    kernel = ct.WinDLL("kernel32", use_last_error=True)
    bind(user, "GetForegroundWindow", [], w.HWND)
    open_clipboard = bind(user, "OpenClipboard", [w.HWND], w.BOOL)
    clear = bind(user, "EmptyClipboard", [], w.BOOL)
    close = bind(user, "CloseClipboard", [], w.BOOL)
    set_data = bind(user, "SetClipboardData", [w.UINT, w.HANDLE], w.HANDLE)
    alloc = bind(kernel, "GlobalAlloc", [w.UINT, ct.c_size_t], w.HANDLE)
    lock = bind(kernel, "GlobalLock", [w.HANDLE], ct.c_void_p)
    unlock = bind(kernel, "GlobalUnlock", [w.HANDLE], w.BOOL)
    free = bind(kernel, "GlobalFree", [w.HANDLE], w.HANDLE)
    data = (text + "\0").encode("utf-16-le")
    if not open_clipboard(user.GetForegroundWindow()):
        return False
    memory = None
    try:
        memory = alloc(2, len(data))  # GMEM_MOVEABLE
        address = lock(memory) if memory else None
        if not address:
            return False
        ct.memmove(address, data, len(data))
        unlock(memory)
        if clear() and set_data(13, memory):  # CF_UNICODETEXT
            memory = None
            return True
        return False
    finally:
        if memory:
            free(memory)
        close()


class Drawer:
    def __init__(self, runtime):
        self.runtime = runtime
        self.position_file = runtime.user / "ball_position.json"
        self.tallies = (0, 0, "OFFLINE")
        self.opened = False
        self.modal = False
        self.exiting = False
        self.window = None
        self.handle = None
        self.ball_thread = None
        self.pending = None
        self.page_ready = threading.Event()
        self.autostart = Autostart()
        self.ball = FloatingBall(self, load_anchor(self.position_file))
        self.api = WindowApi()
        self.focus_time = 0
        self.created_at = time.monotonic()
        self.focus_before = None
        self.observed_focus = False

    def update(self, statuses):
        need, idle = statuses.count("NEED_ACTION"), statuses.count("IDLE")
        priority = ("NEED_ACTION", "IDLE", "RUNNING", "PENDING", "OFFLINE")
        self.tallies = need, idle, next((state for state in priority if state in statuses), "OFFLINE")

    def save_anchor(self, anchor):
        try:
            self.position_file.parent.mkdir(parents=True, exist_ok=True)
            payload = json.dumps({"x": anchor.x, "y": anchor.y, "side": anchor.side}).encode("utf-8")
            atomically(self.position_file, lambda stream: stream.write(payload))
        except OSError:
            LOG.warning("Could not store floating ball position")

    def preload(self, url):
        import webview

        self.window = webview.create_window(
            DRAWER_TITLE, url, width=420, height=620, hidden=True, frameless=True,
            resizable=False, easy_drag=False, on_top=True, background_color="#111721",
            shadow=True, min_size=(220, 280), js_api=DrawerBridge(self),
        )
        self.window.events.before_show += self.setup
        webview.settings["ALLOW_FILE_URLS"] = False
        webview.settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"] = False
        webview.start(gui="edgechromium", debug=False, storage_path=str(self.runtime.user / "webview"),
                      private_mode=False, icon=str(ASSETS / "assets" / "ProjectTrack.ico"))

    def setup(self, window):
        form = window.native
        # Updating the managed ShowInTaskbar property would recreate the HWND
        # while the WebView2 controller is still initializing.
        self.handle = int(form.Handle.ToInt64())
        self.ball.native.taskbar_hidden(self.handle, rounded=True)

        def block_navigation(_sender, event):
            url = urlsplit(str(event.Uri))
            if str(event.Uri) != "about:blank" and (url.scheme, url.netloc, url.path) != (
                "http", "127.0.0.1:18765", "/"
            ):
                event.Cancel = True

        self.navigation_guard = block_navigation
        form.webview.NavigationStarting += self.navigation_guard

        def run_ball():
            try:
                self.ball.run()
            except Exception:
                LOG.exception("Native ball initialization failed")
                show_error("悬浮球启动失败。详情见 ProjectTrack 日志。")
                self.exit()

        self.ball_thread = threading.Thread(target=run_ball, name="projecttrack-ball")
        self.ball_thread.start()

    def apply_style(self):
        self.handle = int(self.window.native.Handle.ToInt64())
        self.ball.native.taskbar_hidden(self.handle, rounded=True)

    def open(self, area, anchor, *, settings=False):
        if self.exiting:
            return
        if not self.page_ready.is_set():
            self.pending = (area, anchor, settings)
            return
        self.pending = None
        self.focus_before = self.api.user.GetForegroundWindow()
        self.observed_focus = False
        self.focus_time = time.monotonic()
        x, y, width, height = drawer_rect(area, anchor)
        self.ball.native.user.SetWindowPos(self.handle, ct.c_void_p(-1), x, y, width, height, 0x10)
        self.window.show()
        self.apply_style()
        self.opened = True
        self.observed_focus = self.api.foreground(self.handle)
        if settings:
            self.window.run_js("window.dispatchEvent(new Event('projecttrack:settings'))")

    def toggle(self, area, anchor):
        if self.opened or self.pending:
            self.collapse()
        else:
            self.open(area, anchor)

    def collapse(self):
        self.pending = None
        if self.opened:
            self.opened = False
            self.window.hide()

    def check_focus(self, now):
        if not self.page_ready.is_set() and now - self.created_at > 25 and not self.exiting:
            LOG.error("WebView2 preloading did not finish")
            show_error("看板预加载未完成。请检查 WebView2 Runtime 及本地 ProjectTrack 日志。")
            self.exit()
            return
        if self.pending and self.page_ready.is_set():
            area, anchor, settings = self.pending
            self.open(area, anchor, settings=settings)
        if not self.opened or self.modal:
            return
        foreground = self.api.user.GetForegroundWindow()
        if foreground == self.handle and self.api.user.GetAsyncKeyState(0x1B) & 0x8000:
            self.collapse()
            return
        if now - self.focus_time < .32:
            return
        current = foreground
        for _ in range(8):
            if current == self.handle:
                self.observed_focus = True
                return
            if not current:
                break
            current = self.ball.native.user.GetWindow(current, 4)  # GW_OWNER
        if foreground and (self.observed_focus or foreground != self.focus_before):
            self.collapse()

    def exit(self):
        if not self.exiting:
            self.exiting = True
            self.window.destroy()

    def finish(self):
        self.exiting = True
        if self.ball_thread:
            self.ball.post("close")
            self.ball_thread.join(timeout=5)


def run_desktop(runtime, make_app, server_factory, port, url):
    if not webview2_available():
        show_error("ProjectTrack 需要 Microsoft Edge WebView2 Runtime。\n"
                   "请安装 Microsoft 官方的 Evergreen WebView2 Runtime 后重试。")
        return 1
    per_monitor_dpi()
    native = Native()
    kernel = native.kernel
    create_mutex = bind(kernel, "CreateMutexW", [ct.c_void_p, w.BOOL, w.LPCWSTR], w.HANDLE)
    close = bind(kernel, "CloseHandle", [w.HANDLE], w.BOOL)
    mutex = create_mutex(None, False, r"Local\ProjectTrack.Drawer")
    if not mutex:
        raise ct.WinError(ct.get_last_error())
    try:
        if ct.get_last_error() == 183:
            for _ in range(25):
                hwnd = native.user.FindWindowW(CLASS, None)
                if hwnd:
                    native.user.PostMessageW(hwnd, REOPEN_MESSAGE, 0, 0)
                    break
                time.sleep(.1)
            return 0
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            try:
                listener.bind(("127.0.0.1", port))
            except OSError:
                show_error(f"本地端口 {port} 正在使用。请结束旧版 Hub 后重试。")
                return 1
            drawer = Drawer(runtime)
            app = make_app(runtime=runtime, on_status=drawer.update)
            server = server_factory(app, desktop=True)
            thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, name="projecttrack-hub")
            thread.start()
            try:
                deadline = time.monotonic() + 10
                while not server.started and thread.is_alive() and time.monotonic() < deadline:
                    time.sleep(.05)
                if not server.started:
                    raise RuntimeError("Hub failed to start")
                drawer.preload(url)
            finally:
                drawer.finish()
                server.should_exit = True
                thread.join(timeout=12)
        return 0
    finally:
        close(mutex)
