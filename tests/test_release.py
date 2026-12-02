import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from hub.config import Binding, PathOverrides
from hub.discovery import Discovery, codex_database, command_executable
from hub.dock import Anchor, Area, ball_slice, dragged, drawer_rect, initial, settle
from hub.runtime import ASSETS, Runtime, sync_extension
from hub.windows import Window, choose_chrome_window


class ReleaseTest(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory(prefix="projecttrack-release-")
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)

    def file(self, path, content=b""):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        return path

    def test_discovery_order_and_data_variants(self):
        running = self.file(self.root / "Running" / "Antigravity.exe")
        ls = self.file(running.parent / "resources" / "bin" / "language_server.exe")
        manual = self.file(self.root / "Manual" / "Antigravity.exe")
        installed = self.file(self.root / "Installed with spaces" / "Antigravity.exe")
        env_home = self.root / "codex-data"
        self.file(env_home / "state_6.sqlite")
        agy_root = self.root / ".gemini" / "antigravity-ide"
        self.file(agy_root / "conversation_summaries.db")
        env = {"LOCALAPPDATA": str(self.root), "CODEX_HOME": str(env_home)}
        paths = Discovery(home=self.root, environ=env, processes=lambda: (ls,), ttl=0)

        self.assertEqual(paths.detect().agy_exe, running)
        self.assertEqual(paths.detect().locations["antigravity_exe"].source, "process")
        self.assertEqual(paths.detect().codex, env_home)
        self.assertEqual(codex_database(env_home).name, "state_6.sqlite")
        self.assertEqual(paths.detect().agy, agy_root)
        override = paths.detect(PathOverrides(antigravity_exe=str(manual)))
        self.assertEqual(override.agy_exe, manual)
        self.assertEqual(override.locations["antigravity_exe"].source, "manual")

        fallback = Discovery(home=self.root, environ={}, processes=lambda: (), ttl=0)
        with patch("hub.discovery.registry_value",
                   side_effect=lambda key: f'"{installed}" "%1"' if "antigravity" in key else None):
            self.assertEqual(fallback.detect().agy_exe, installed)
            self.assertEqual(fallback.detect().locations["antigravity_exe"].source, "protocol")
        self.assertEqual(command_executable(f'"{installed}",0'), installed)

    def test_missing_client_and_environment_fallback(self):
        self.file(self.root / ".codex" / "state_5.sqlite")
        paths = Discovery(home=self.root, environ={"CODEX_HOME": str(self.root / "unavailable")},
                          processes=lambda: (), ttl=0)
        with patch("hub.discovery.registry_value", return_value=None), \
                patch("hub.discovery.uninstall_locations", return_value=()), \
                patch("hub.discovery.start_menu_locations", return_value=()):
            actual = paths.detect()
        self.assertEqual(actual.codex, self.root / ".codex")
        self.assertIsNone(actual.agy_exe)
        self.assertFalse(actual.locations["antigravity_home"].found)

    def test_frozen_assets_are_separate_from_released_extension(self):
        with patch("hub.runtime.user_root", return_value=self.root), patch("sys.frozen", True, create=True):
            runtime = Runtime.resolve(desktop=True, config=ASSETS / "config.json")
        self.assertEqual(runtime.config, self.root / "data" / "hub_config.json")
        self.assertFalse(runtime.config.is_relative_to(ASSETS))
        source = self.root / "package"
        self.file(source / "manifest.json", b'{"version":"1"}')
        self.file(source / "old.js", b"old")
        sync_extension(source, runtime.extension)
        self.file(runtime.extension / "user.txt", b"user")
        self.file(source / "manifest.json", b'{"version":"2"}')
        (source / "old.js").unlink()
        self.file(source / "new.js", b"new")
        sync_extension(source, runtime.extension)
        self.assertFalse((runtime.extension / "old.js").exists())
        self.assertEqual((runtime.extension / "new.js").read_bytes(), b"new")
        self.assertEqual((runtime.extension / "user.txt").read_bytes(), b"user")

    def test_offline_address_preserves_safe_query_and_anchor(self):
        binding = Binding.create("https://example.test/a/?id=2&access_token=secret&view=short#tail")
        self.assertEqual(binding.target, "https://example.test/a?id=2")
        self.assertEqual(binding.address, "https://example.test/a/?id=2&view=short#tail")

    def test_drag_boundary_magnet_and_negative_monitor(self):
        self.assertFalse(dragged((0, 0), (3, 4)))
        self.assertTrue(dragged((0, 0), (5, 1)))
        monitor = Area(-1280, 0, 0, 720)
        self.assertEqual(settle(monitor, (-1240, 110)), Anchor(-1280, 110, "left"))
        self.assertEqual(settle(monitor, (-1239, 110)).side, "")
        docked = initial(monitor)
        self.assertEqual(ball_slice(monitor, docked, 1), ((-18, 332), (0, 0, 18, 56)))
        self.assertEqual(drawer_rect(monitor, docked), (-484, 50, 420, 620))

    def test_chrome_windows_use_title_and_geometry(self):
        left = Window(1, 1, "chrome", "Conversation A - Google Chrome", (10, 20, 640, 610))
        right = Window(2, 1, "chrome", "Conversation B - Google Chrome", (720, 20, 640, 610))
        self.assertEqual(choose_chrome_window([left, right], "Conversation B", None), right)
        self.assertEqual(choose_chrome_window([left, right], "", (710, 25, 640, 610)), right)
        self.assertIsNone(choose_chrome_window([left, right], "", None))


if __name__ == "__main__":
    unittest.main()
