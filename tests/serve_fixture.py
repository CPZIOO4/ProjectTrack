"""Start a disposable Hub for browser verification; stdin owns its lifetime."""

import sys
import threading
from pathlib import Path

from hub import server
from hub.__main__ import server_factory
from hub.probes import DesktopProbes, Paths
from hub.windows import Window
from tests.fixtures import build


def main(root, port):
    server.ADDRESS = f"127.0.0.1:{port}"
    server.URL = f"http://{server.ADDRESS}"
    # Browser tab and window changes are real. Never activate the user's unrelated Chrome windows.
    server.focus_chrome = lambda *_: False
    paths = (Paths(root / "codex", root / "antigravity", root / "app_storage.json", root / "Antigravity.exe")
             if (root / "codex").exists() else build(root))
    windows = [
        Window(1, 1, "codex", "ChatGPT"),
        Window(2, 2, "antigravity", "转发链路…"),
    ]
    app = server.make_app(root / "hub_config.json", DesktopProbes(paths, windows=lambda: windows))
    runner = server_factory(app)
    runner.config.port = port

    def owner():
        sys.stdin.buffer.read(1)
        runner.should_exit = True

    threading.Thread(target=owner, daemon=True).start()
    runner.run()


if __name__ == "__main__":
    main(Path(sys.argv[1]), int(sys.argv[2]))
