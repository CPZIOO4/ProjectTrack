import contextlib
import hashlib
import json
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path

from hub.config import Binding, Config, ConfigFile, Project, identify
from hub.probes import DesktopProbes, combined
from hub.rollout import Rollout, lifecycle
from hub.storage import CachedSql, companions, shared_open, snapshot_query
from hub.windows import Window, choose_antigravity
from tests.fixtures import AGY, AGY_SIDE, CODEX, build, event


class ProbesTest(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory(prefix="projecttrack-test-")
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)

    def test_snapshot_with_open_writer_leaves_db_and_wal_and_shm_unchanged(self):
        db_path = self.root / "source.db"
        with contextlib.closing(sqlite3.connect(db_path)) as source:
            source.execute("PRAGMA journal_mode=WAL")
            source.execute("CREATE TABLE events (value INTEGER)")
            source.execute("INSERT INTO events VALUES (42)")
            source.commit()

            def stamps():
                result = []
                for path in companions(db_path):
                    stat = path.stat()
                    with shared_open(path) as file:
                        result.append((stat.st_mtime_ns, hashlib.sha256(file.read()).hexdigest()))
                return result

            before = stamps()
            snapshots = self.root / "copies"
            _, value = snapshot_query(db_path, "verify",
                                      lambda db: db.execute("SELECT value FROM events").fetchone()[0],
                                      snapshots)
            self.assertEqual(value, 42)
            self.assertEqual(before, stamps())
            self.assertFalse(snapshots.exists())
            cached = CachedSql(db_path, "test")
            self.assertEqual(cached.read(lambda db: db.execute("SELECT count(*) FROM events").fetchone()[0]), 1)
            self.assertEqual(cached.read(lambda db: self.fail("Unchanged source was copied again")), 1)

    def test_rollout_uses_bytes_partial_lines_and_turn_ids(self):
        path = self.root / "r.jsonl"
        incomplete = event("task_started", "b")[:-1]
        path.write_bytes(event("turn_aborted", "ancestor") + event("task_started", "a") + incomplete)
        original = path.stat()
        tracker = Rollout(path)
        tracker.sample(0)
        self.assertEqual(tracker.active_turns, {"a"})
        self.assertEqual(tracker.status(95, 90), "NEED_ACTION")
        with path.open("ab") as out:
            out.write(b"\n" + event("task_complete", "a"))
        os.utime(path, ns=(original.st_atime_ns, original.st_mtime_ns))
        tracker.sample(96)
        self.assertEqual(tracker.status(96, 90), "RUNNING")
        self.assertEqual(tracker.active_turns, {"b"})
        path.write_bytes(event("turn_aborted", "b"))
        tracker.sample(97)
        self.assertEqual(tracker.status(97, 90), "IDLE")
        self.assertIsNone(lifecycle(json.dumps({"type": "response_item", "payload": {
            "type": "task_started", "turn_id": "fake", "nested": {"type": "event_msg"},
        }}).encode()))

    def test_attachments_online_states_and_idle_window(self):
        paths = build(self.root)
        windows = [Window(1, 1, "codex", "ChatGPT"), Window(2, 2, "antigravity", "转发链路…")]
        probes = DesktopProbes(paths, windows=lambda: windows)
        config = Config((Project("one", "测试", (
            Binding.create(f"codex://threads/{CODEX}"), Binding.create(AGY)
        )),))
        result, recent = probes.scan(config)
        codex = result["codex"][CODEX]
        self.assertEqual((codex["main"], codex["status"], len(codex["side"])), ("IDLE", "RUNNING", 1))
        self.assertEqual(recent[0]["workspace"], [r"D:\Fixture"])
        agy = probes.agy.scan((AGY,), 100_000_000_000, True)[AGY]
        self.assertEqual(agy["status"], "NEED_ACTION")
        self.assertEqual((agy["side"][0]["id"], agy["side"][0]["open"]), (AGY_SIDE, True))
        self.assertEqual(choose_antigravity(windows[1:], ["转发链路 · 主会话"]), windows[1])
        self.assertEqual(combined(["RUNNING", "NEED_ACTION", "IDLE"]), "NEED_ACTION")
        windows.clear()
        self.assertEqual(probes.scan(config)[0]["codex"][CODEX]["status"], "OFFLINE")

    def test_configuration_persists_normalized_credential_free_targets(self):
        file = ConfigFile(self.root / "data" / "hub_config.json")
        binding = Binding.create("https://EXAMPLE.test/chat/?gclid=ad&token=secret&chatId=alpha#anything")
        self.assertEqual(binding.target, "https://example.test/chat?chatId=alpha")
        self.assertEqual(identify(f"codex://threads/{CODEX}"), ("codex", CODEX))
        file.save(Config((Project(AGY, "项目", (binding,)),)))
        raw = file.path.read_text(encoding="utf-8")
        self.assertNotIn("secret", raw)
        self.assertNotIn("gclid", raw)
        self.assertEqual(ConfigFile(file.path).value.projects[0].bindings[0], binding)
        with self.assertRaises(ValueError):
            identify("https://user:private@example.test/chat")


if __name__ == "__main__":
    unittest.main()
