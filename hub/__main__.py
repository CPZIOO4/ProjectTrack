"""Command-line diagnostics, development server and packaged desktop entry point."""

import argparse
import json
import logging
import os
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

from .config import ConfigFile
from .probes import DesktopProbes
from .runtime import ASSETS, Runtime, configure_logs, sync_extension
from .server import HOST, PORT, URL, make_app
from .windows import chrome_executable, desktop_windows, launch_application


def diagnose(config_path, once):
    config = ConfigFile(config_path)
    probes = DesktopProbes()
    while True:
        data, recent = probes.scan(config.value)
        visible = desktop_windows(probes.paths.codex_exe)
        print(json.dumps({
            "time": datetime.now().astimezone().isoformat(timespec="seconds"),
            "windows": {platform: sum(window.platform == platform for window in visible)
                        for platform in ("codex", "antigravity")},
            "detected": {key: location.found for key, location in (probes.paths.locations or {}).items()},
            "antigravity_recent": len(recent),
            "bound": {
                kind: {id_: {"status": status["status"], "main": status["main"],
                             "side": [child["status"] for child in status["side"]]}
                       for id_, status in entries.items()}
                for kind, entries in data.items()
            },
        }, ensure_ascii=False), flush=True)
        if once:
            break
        time.sleep(config.value.poll_seconds)


def open_panel(server, url, executable):
    for _ in range(200):
        if server.started:
            try:
                launch_application(executable, f"--app={url}", "--window-size=448,760")
            except OSError:
                print(f"无法启动 Chrome，请在浏览器打开 {url}", file=sys.stderr)
            return
        if server.should_exit:
            return
        time.sleep(0.05)


def server_factory(app, *, desktop=False):
    import uvicorn

    return uvicorn.Server(uvicorn.Config(
        app, host=HOST, port=PORT, access_log=False, ws="websockets-sansio",
        ws_ping_interval=12, ws_ping_timeout=12, ws_max_size=32768,
        timeout_graceful_shutdown=5, proxy_headers=False,
        log_config=None if desktop else uvicorn.config.LOGGING_CONFIG,
    ))


def main():
    frozen = getattr(sys, "frozen", False)
    parser = argparse.ArgumentParser(prog="ProjectTrack")
    parser.add_argument("command", choices=["desktop", "serve", "diag"], nargs="?",
                        default="desktop" if frozen else "serve")
    parser.add_argument("--config", type=Path)
    parser.add_argument("--once", action="store_true", help="diag: print a single snapshot")
    parser.add_argument("--no-open", action="store_true", help="serve: keep Chrome closed")
    args = parser.parse_args()
    is_desktop = args.command == "desktop"
    runtime = Runtime.resolve(desktop=is_desktop, config=args.config)

    try:
        if args.command == "diag":
            diagnose(runtime.config, args.once)
            return 0
        if is_desktop:
            configure_logs(runtime)
        sync_extension(ASSETS / "chrome_ext", runtime.extension)
        if is_desktop:
            if os.name != "nt":
                raise OSError("Desktop mode requires Windows")
            from .desktop import run_desktop
            return run_desktop(runtime, make_app, server_factory, PORT, URL)

        server = server_factory(make_app(runtime=runtime))
        if not args.no_open:
            try:
                browser = chrome_executable()
            except OSError:
                print(f"未找到 Chrome，请在浏览器打开 {URL}", file=sys.stderr)
            else:
                threading.Thread(target=open_panel, args=(server, URL, browser), daemon=True).start()
        server.run()
    except KeyboardInterrupt:
        return 130
    except Exception as exc:
        if is_desktop and os.name == "nt":
            logging.exception("ProjectTrack launch failed (%s)", type(exc).__name__)
            from .desktop import show_error
            show_error(f"ProjectTrack 启动失败（{type(exc).__name__}）。\n请查看本地 ProjectTrack 日志。")
        else:
            print(f"ProjectTrack 启动或诊断失败（{type(exc).__name__}）。", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
