"""Windows process, top-level window and user-initiated activation helpers."""

import ctypes as ct
import os
import subprocess
import threading
import time
from ctypes import wintypes as w
from dataclasses import dataclass
from pathlib import Path

CHROME_CLASS = "Chrome_WidgetWin_1"
NAMES = {"chatgpt.exe", "antigravity.exe", "language_server.exe", "chrome.exe", "codex.exe"}


def bind(dll, name, args, restype):
    fn = getattr(dll, name)
    fn.argtypes, fn.restype = args, restype
    return fn


def process_image(kernel, pid):
    handle = kernel.OpenProcess(0x1000, False, pid)
    if not handle:
        return None
    try:
        path = ct.create_unicode_buffer(32768)
        length = w.DWORD(len(path))
        if kernel.QueryFullProcessImageNameW(handle, 0, path, ct.byref(length)):
            return Path(path.value)
        return None
    finally:
        kernel.CloseHandle(handle)


def process_kernel():
    kernel = ct.WinDLL("kernel32", use_last_error=True)
    bind(kernel, "OpenProcess", [w.DWORD, w.BOOL, w.DWORD], w.HANDLE)
    bind(kernel, "QueryFullProcessImageNameW", [w.HANDLE, w.DWORD, w.LPWSTR, ct.POINTER(w.DWORD)], w.BOOL)
    bind(kernel, "CloseHandle", [w.HANDLE], w.BOOL)
    return kernel


def process_images():
    if os.name != "nt":
        return ()

    class Entry(ct.Structure):
        _fields_ = [("size", w.DWORD), ("usage", w.DWORD), ("pid", w.DWORD), ("heap", ct.c_size_t),
                    ("module", w.DWORD), ("threads", w.DWORD), ("parent", w.DWORD),
                    ("priority", w.LONG), ("flags", w.DWORD), ("name", w.WCHAR * 260)]

    kernel = process_kernel()
    snapshot = bind(kernel, "CreateToolhelp32Snapshot", [w.DWORD, w.DWORD], w.HANDLE)(2, 0)
    if snapshot in (None, ct.c_void_p(-1).value):
        return ()
    first = bind(kernel, "Process32FirstW", [w.HANDLE, ct.POINTER(Entry)], w.BOOL)
    advance = bind(kernel, "Process32NextW", [w.HANDLE, ct.POINTER(Entry)], w.BOOL)
    entry = Entry()
    entry.size = ct.sizeof(entry)
    images = []
    try:
        success = first(snapshot, ct.byref(entry))
        while success:
            if entry.name.lower() in NAMES:
                path = process_image(kernel, entry.pid)
                if path:
                    images.append(path)
            success = advance(snapshot, ct.byref(entry))
    finally:
        kernel.CloseHandle(snapshot)
    return tuple(dict.fromkeys(images))


def is_codex(path, selected=None):
    if selected and path == selected:
        return True
    return (path.name.lower() == "chatgpt.exe"
            and any(part.lower().startswith("openai.codex") or part.lower() == "codex"
                    for part in path.parts))


@dataclass(frozen=True)
class Window:
    hwnd: int
    pid: int
    platform: str
    title: str
    bounds: tuple[int, int, int, int] | None = None
    dpi: int = 96


@dataclass(frozen=True)
class Jump:
    message: str
    collapse: bool = True


class WindowApi:
    def __init__(self, codex_exe=None):
        self.codex_exe = codex_exe
        self.user = ct.WinDLL("user32", use_last_error=True)
        self.kernel = process_kernel()
        self.callback = ct.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
        for name, args, result in (
            ("EnumWindows", [self.callback, w.LPARAM], w.BOOL),
            ("GetClassNameW", [w.HWND, w.LPWSTR, ct.c_int], ct.c_int),
            ("GetWindowTextW", [w.HWND, w.LPWSTR, ct.c_int], ct.c_int),
            ("GetWindowRect", [w.HWND, ct.POINTER(w.RECT)], w.BOOL),
            ("IsWindow", [w.HWND], w.BOOL),
            ("IsIconic", [w.HWND], w.BOOL),
            ("IsWindowVisible", [w.HWND], w.BOOL),
            ("GetWindowThreadProcessId", [w.HWND, ct.POINTER(w.DWORD)], w.DWORD),
            ("GetForegroundWindow", [], w.HWND),
            ("ShowWindow", [w.HWND, ct.c_int], w.BOOL),
            ("SetForegroundWindow", [w.HWND], w.BOOL),
            ("BringWindowToTop", [w.HWND], w.BOOL),
            ("AttachThreadInput", [w.DWORD, w.DWORD, w.BOOL], w.BOOL),
            ("AllowSetForegroundWindow", [w.DWORD], w.BOOL),
            ("PeekMessageW", [ct.POINTER(w.MSG), w.HWND, w.UINT, w.UINT, w.UINT], w.BOOL),
            ("GetAsyncKeyState", [ct.c_int], ct.c_short),
            ("MapVirtualKeyW", [w.UINT, w.UINT], w.UINT),
            ("keybd_event", [w.BYTE, w.BYTE, w.DWORD, ct.c_size_t], None),
        ):
            bind(self.user, name, args, result)
        self.thread_id = bind(self.kernel, "GetCurrentThreadId", [], w.DWORD)
        self.dpi_for_window = getattr(self.user, "GetDpiForWindow", None)
        if self.dpi_for_window:
            self.dpi_for_window.argtypes = [w.HWND]
            self.dpi_for_window.restype = w.UINT

    def owner(self, hwnd):
        pid = w.DWORD()
        thread = self.user.GetWindowThreadProcessId(hwnd, ct.byref(pid)) if hwnd else 0
        return thread, pid.value

    def platform(self, pid):
        path = process_image(self.kernel, pid) if pid else None
        if path is None:
            return None
        if is_codex(path, self.codex_exe):
            return "codex"
        return {"antigravity.exe": "antigravity", "chrome.exe": "chrome"}.get(path.name.lower())

    def visible(self, *, include_chrome=False):
        result, owners = [], {}

        @self.callback
        def collect(hwnd, _):
            if not self.user.IsWindowVisible(hwnd):
                return True
            buffer = ct.create_unicode_buffer(256)
            self.user.GetClassNameW(hwnd, buffer, len(buffer))
            if buffer.value != CHROME_CLASS:
                return True
            _, pid = self.owner(hwnd)
            if pid not in owners:
                owners[pid] = self.platform(pid)
            platform = owners[pid]
            if platform and (include_chrome or platform != "chrome"):
                title, rect = ct.create_unicode_buffer(1024), w.RECT()
                self.user.GetWindowTextW(hwnd, title, len(title))
                have_rect = self.user.GetWindowRect(hwnd, ct.byref(rect))
                bounds = (rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top) if have_rect else None
                dpi = self.dpi_for_window(hwnd) or 96 if self.dpi_for_window else 96
                result.append(Window(hwnd, pid, platform, title.value, bounds, dpi))
            return True

        if not self.user.EnumWindows(collect, 0):
            raise ct.WinError(ct.get_last_error())
        return result

    def activate(self, window):
        hwnd = window.hwnd
        target_thread, pid = self.owner(hwnd)
        if not target_thread or pid != window.pid or self.platform(pid) != window.platform:
            return False
        if not self.user.IsWindowVisible(hwnd):
            return False
        return self.foreground(hwnd, target_thread, pid)

    def foreground(self, hwnd, target_thread=None, pid=None):
        user = self.user
        if not user.IsWindow(hwnd):
            return False
        if target_thread is None:
            target_thread, pid = self.owner(hwnd)
        if user.IsIconic(hwnd):
            user.ShowWindow(hwnd, 9)  # SW_RESTORE
        if pid:
            user.AllowSetForegroundWindow(pid)
        if user.SetForegroundWindow(hwnd) or user.GetForegroundWindow() == hwnd:
            return True

        # A worker thread needs a message queue before it can attach input.
        message = w.MSG()
        user.PeekMessageW(ct.byref(message), None, 0, 0, 0)
        current = self.thread_id()
        foreground_thread, _ = self.owner(user.GetForegroundWindow())
        attached = []
        try:
            for thread in dict.fromkeys((foreground_thread, target_thread)):
                if thread and thread != current and user.AttachThreadInput(current, thread, True):
                    attached.append(thread)
            if attached:
                user.BringWindowToTop(hwnd)
                if user.SetForegroundWindow(hwnd) or user.GetForegroundWindow() == hwnd:
                    return True
        finally:
            for thread in reversed(attached):
                user.AttachThreadInput(current, thread, False)

        # A paired ALT tap is the last resort for an explicit click. Preserve held modifiers.
        if not any(user.GetAsyncKeyState(key) & 0x8000 for key in (0x10, 0x11, 0x12, 0x5B, 0x5C)):
            scan = user.MapVirtualKeyW(0x12, 0)
            user.keybd_event(0x12, scan, 0, 0)
            user.keybd_event(0x12, scan, 2, 0)
            if user.SetForegroundWindow(hwnd) or user.GetForegroundWindow() == hwnd:
                return True

        class FlashInfo(ct.Structure):
            _fields_ = [("size", w.UINT), ("hwnd", w.HWND), ("flags", w.DWORD),
                        ("count", w.UINT), ("timeout", w.DWORD)]

        info = FlashInfo(ct.sizeof(FlashInfo), hwnd, 3, 3, 0)
        bind(user, "FlashWindowEx", [ct.POINTER(FlashInfo)], w.BOOL)(ct.byref(info))
        return False


def desktop_windows(codex_exe=None):
    return WindowApi(codex_exe).visible() if os.name == "nt" else []


def title_match(window_title, session_title):
    prefix = window_title.rstrip(".… ").strip().casefold()
    title = session_title.strip().casefold()
    return bool(prefix and title and (title.startswith(prefix) or prefix.startswith(title + " - ")))


def choose_antigravity(windows, titles):
    return next((window for window in windows if any(title_match(window.title, title) for title in titles)),
                next(iter(windows), None))


def choose_chrome_window(windows, title, bounds, foreground=None):
    if not windows:
        return None

    def error(window):
        if not bounds or not window.bounds or min(window.bounds[:2]) <= -30000:
            return float("inf")
        scaled = tuple(round(value * window.dpi / 96) for value in bounds)
        return min(sum(abs(left - right) for left, right in zip(combo, window.bounds))
                   for combo in (bounds, scaled))

    match = [item for item in windows if title_match(item.title, title)]
    candidates = match or windows
    if len(candidates) == 1:
        return candidates[0] if match or error(candidates[0]) < 100 else None
    ranked = sorted(candidates, key=error)
    if error(ranked[0]) < 100 and error(ranked[0]) + 20 < error(ranked[1]):
        return ranked[0]
    if match:
        return next((item for item in match if item.hwnd == foreground), None)
    return None


def focus_chrome(title, bounds):
    if os.name != "nt":
        return False
    api = WindowApi()
    for _ in range(5):
        windows = [window for window in api.visible(include_chrome=True) if window.platform == "chrome"]
        target = choose_chrome_window(windows, title, bounds, api.user.GetForegroundWindow())
        if target:
            return api.activate(target)
        time.sleep(0.06)
    return False


def launch_application(executable, *arguments):
    if executable is None or not executable.is_file():
        raise FileNotFoundError("Application executable")
    flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
    # A frozen one-file parent may otherwise expose its temporary DLL search directory.
    if os.name == "nt":
        _external_spawn([str(executable), *arguments], flags)
    else:
        subprocess.Popen([str(executable), *arguments], close_fds=True)


def _external_spawn(command, flags):
    import sys

    with _DLL_LOCK:
        kernel = ct.WinDLL("kernel32", use_last_error=True)
        set_directory = bind(kernel, "SetDllDirectoryW", [w.LPCWSTR], w.BOOL)
        frozen = getattr(sys, "frozen", False)
        if frozen:
            set_directory(None)
        try:
            subprocess.Popen(command, creationflags=flags, close_fds=True)
        finally:
            if frozen:
                set_directory(sys._MEIPASS)


_DLL_LOCK = threading.Lock()


def reveal_folder(path):
    explorer = Path(os.environ.get("WINDIR", r"C:\Windows")) / "explorer.exe"
    _external_spawn(f'"{explorer}" /select,"{path}"',
                    subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP)


def chrome_executable():
    from .discovery import find_chrome
    executable = find_chrome()
    if executable is None:
        raise FileNotFoundError("chrome.exe")
    return executable


def navigate_desktop(binding, paths, titles):
    api = WindowApi(paths.codex_exe)
    windows = [window for window in api.visible() if window.platform == binding.platform]
    if binding.platform == "codex":
        os.startfile(f"codex://threads/{binding.target}")
        if not windows:
            return Jump("已发出 Codex 唤醒请求。")
        # A protocol handler can choose a different existing Codex HWND as it navigates.
        time.sleep(0.12)
        windows = [window for window in api.visible() if window.platform == "codex"]
        target = next((item for item in windows if item.hwnd == api.user.GetForegroundWindow()),
                      next((item for item in windows if any(title_match(item.title, title) for title in titles)),
                           next(iter(windows), None)))
        if target is None:
            return Jump("已发出 Codex 唤醒请求。")
        if api.activate(target):
            return Jump("已跳转到 Codex 主会话。")
        return Jump("已发出 Codex 跳转请求，窗口正在任务栏提示。", False)
    target = choose_antigravity(windows, titles)
    if target:
        if api.activate(target):
            return Jump("已切回 Antigravity 窗口。")
        if any(item.hwnd == target.hwnd for item in api.visible()):
            return Jump("Windows 暂未允许切到前台，已提示任务栏。", False)
    launch_application(paths.agy_exe)
    return Jump("已启动 Antigravity。")
