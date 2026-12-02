"""Exercise the actual Windows desktop shell in a disposable profile."""

import argparse
import ctypes as ct
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from ctypes import wintypes as w
from pathlib import Path

from hub.desktop import DRAWER_TITLE
from hub.native_ball import CLASS, Native, per_monitor_dpi
from hub.windows import WindowApi, bind

ROOT = Path(__file__).resolve().parents[1]


def eventually(check, label, timeout=12):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        result = check()
        if result:
            return result
        time.sleep(.06)
    raise AssertionError(label)


def verify(exe, preview):
    per_monitor_dpi()
    native = Native()
    user = native.user
    bind(user, "GetWindowRect", [w.HWND, ct.POINTER(w.RECT)], w.BOOL)
    bind(user, "SetCursorPos", [ct.c_int, ct.c_int], w.BOOL)
    bind(user, "IsWindowVisible", [w.HWND], w.BOOL)
    bind(user, "keybd_event", [w.BYTE, w.BYTE, w.DWORD, ct.c_size_t], None)
    bind(user, "SendMessageTimeoutW", [w.HWND, w.UINT, w.WPARAM, w.LPARAM, w.UINT, w.UINT,
                                        ct.POINTER(ct.c_size_t)], ct.c_ssize_t)

    def bounds(hwnd):
        rect = w.RECT()
        assert user.GetWindowRect(hwnd, ct.byref(rect))
        return rect.left, rect.top, rect.right, rect.bottom

    def width(hwnd):
        x, _, right, _ = bounds(hwnd)
        return right - x

    def ball():
        return user.FindWindowW(CLASS, None)

    def drawer():
        return user.FindWindowW(None, DRAWER_TITLE)

    assert not ball(), "Close the existing ProjectTrack shell before running the isolated test."
    original_cursor = native.cursor()
    with tempfile.TemporaryDirectory(prefix="desktop-test-", dir=ROOT / "build", ignore_cleanup_errors=True) as name:
        sandbox = Path(name)
        local, unpack = sandbox / "Local", sandbox / "Temp"
        local.mkdir()
        unpack.mkdir()
        profile = local / "ProjectTrack"
        env = dict(os.environ, LOCALAPPDATA=str(local), TEMP=str(unpack), TMP=str(unpack),
                   PROJECTTRACK_DEBUG_INPUT="1")
        if exe:
            portable = sandbox / "renamed portable folder"
            portable.mkdir()
            new_exe = portable / exe.name
            shutil.copyfile(exe, new_exe)
            command = [str(new_exe)]
        else:
            command = [sys.executable, "-B", str(ROOT / "launcher.py"), "desktop"]
        p = subprocess.Popen(command, cwd=sandbox, env=env, creationflags=subprocess.CREATE_NO_WINDOW)
        log = profile / "logs" / "projecttrack.log"

        def app_error(message):
            prefix = log.read_text(encoding="utf-8")[-5000:] if log.is_file() else "(log missing)"
            return AssertionError(message + "\n" + prefix)

        def mouse_gesture(hwnd, delta):
            # Exercise exact native screen-pixel deltas even if desktop input is shared with the user.
            x, y, right, bottom = bounds(hwnd)
            start = ((x + right) // 2, (y + bottom) // 2)
            user.SetCursorPos(*start)
            def send(message, button, offset):
                packed = (offset[0] & 0xFFFF) | ((offset[1] & 0xFFFF) << 16)
                result = ct.c_size_t()
                assert user.SendMessageTimeoutW(hwnd, message, button, packed, 3, 2000, ct.byref(result))

            send(0x0201, 1, (start[0] - x, start[1] - y))
            x, y, _, _ = bounds(hwnd)
            send(0x0202, 0, (start[0] + delta[0] - x, start[1] + delta[1] - y))

        def api(path, payload=None):
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            host = "http://127.0.0.1:18765"
            request = host + path
            if payload is not None:
                request = urllib.request.Request(request, json.dumps(payload).encode(), method="PUT",
                                                headers={"Origin": host, "Content-Type": "application/json"})
            with opener.open(request, timeout=3) as reply:
                return json.load(reply)

        try:
            try:
                win = eventually(ball, "Floating ball did not appear", 25)
                view = eventually(drawer, "Drawer HWND did not appear")
                eventually(lambda: log.is_file() and "Drawer page ready" in log.read_text(encoding="utf-8"),
                           "Preloaded drawer wasn't ready", 20)
            except AssertionError as error:
                raise app_error(str(error)) from error
            assert api("/health")["version"] == "1.0.0"
            styles = [hex(user.GetWindowLongW(hwnd, -20)) for hwnd in (win, view)]
            assert all(user.GetWindowLongW(hwnd, -20) & 0x80 for hwnd in (win, view)), styles
            assert user.GetWindowLongW(win, -20) & 0x08
            assert not user.IsWindowVisible(view)
            assert (profile / "chrome_ext" / "manifest.json").is_file()
            result = api("/api/settings", {"paths": {}, "codex_stall_seconds": 120})
            assert result["codex_stall_seconds"] == 120
            assert (profile / "data" / "hub_config.json").is_file()
            x, y, _, _ = bounds(win)
            area = native.area((x, y))
            user.SetCursorPos(area.left + area.px(160), area.top + area.px(100))
            eventually(lambda: width(win) == area.px(18), "Docked ball did not tuck", 6)
            x, y, right, bottom = bounds(win)
            edge_center = ((x + right) // 2, (y + bottom) // 2)

            def hover():
                if width(win) == area.size:
                    return True
                user.SetCursorPos(*edge_center)
                return False

            try:
                eventually(hover, "Hover did not reveal the ball", 5)
            except AssertionError as error:
                raise app_error(f"{error}; monitor={area}; width={width(win)}; cursor={native.cursor()}") from error

            mouse_gesture(win, (-3, -4))  # Euclidean distance = 5 px is still a click.
            try:
                eventually(lambda: user.IsWindowVisible(view), "5 px click did not open the preloaded drawer")
            except AssertionError as error:
                raise app_error(str(error)) from error
            l, t, r, b = bounds(view)
            assert (r - l, b - t) == (area.px(420), area.px(620)), bounds(view)
            assert r <= bounds(win)[0]
            if preview:
                # IsWindowVisible can succeed before the DWM has presented a frame.
                time.sleep(.8)
                from PIL import ImageGrab
                ImageGrab.grab(bbox=(l, t, r, b), all_screens=True).save(preview)

            if user.GetForegroundWindow() != view:
                # A sent mouse message verifies geometry, but does not grant normal user-input focus rights.
                WindowApi().foreground(view)
            eventually(lambda: user.GetForegroundWindow() == view, "Test could not focus the drawer for Esc")
            user.keybd_event(0x1B, 0, 0, 0)
            time.sleep(.11)
            user.keybd_event(0x1B, 0, 2, 0)
            eventually(lambda: not user.IsWindowVisible(view), "Escape did not hide the drawer")
            time.sleep(.25)
            mouse_gesture(win, (-145, 0))
            try:
                eventually(lambda: (profile / "ball_position.json").is_file(), "Drag did not save the ball position")
            except AssertionError as error:
                raise app_error(f"{error}; ball={bounds(win)}; cursor={native.cursor()}") from error
            stored = json.loads((profile / "ball_position.json").read_text(encoding="utf-8"))
            assert stored["side"] == "", (stored, bounds(win), native.cursor(), area)
            assert not user.IsWindowVisible(view)
            mouse_gesture(win, (160, 0))
            eventually(lambda: json.loads((profile / "ball_position.json").read_text(
                encoding="utf-8"))["side"] == "right", "Drag back did not snap")
            for file in unpack.glob("_MEI*/**/hub_config.json"):
                raise AssertionError(f"Configuration in extraction folder: {file.name}")
            user.PostMessageW(win, 0x0010, 0, 0)
            assert p.wait(timeout=30) == 0
            assert not ball()
            assert not any(unpack.glob("_MEI*")), "Owned unpacked resources weren't cleaned"
            print("PASS native drawer preload, TOOLWINDOW, float/tuck, 5px click, drag, Esc, snap and portable paths")
        finally:
            user.SetCursorPos(*original_cursor)
            if p.poll() is None:
                if ball():
                    user.PostMessageW(ball(), 0x0010, 0, 0)
                try:
                    p.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    p.terminate()
                    p.wait(timeout=5)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--exe", type=Path)
    parser.add_argument("--preview", type=Path)
    args = parser.parse_args()
    verify(args.exe.resolve() if args.exe else None, args.preview)
