"""Synthetic data with the columns used by the installed clients."""

import json
import sqlite3
from contextlib import closing

from hub.probes import Paths

CODEX = "11111111-1111-4111-8111-111111111111"
CODEX_SIDE = "22222222-2222-4222-8222-222222222222"
AGY = "33333333-3333-4333-8333-333333333333"
AGY_SIDE = "44444444-4444-4444-8444-444444444444"


def event(marker, turn):
    return json.dumps({"timestamp": "2026-12-01T13:00:00Z", "type": "event_msg",
                       "payload": {"type": marker, "turn_id": turn}}).encode() + b"\n"


def build(root):
    codex = root / "codex"
    agy = root / "antigravity"
    (codex / "sessions").mkdir(parents=True)
    (agy / "conversations").mkdir(parents=True)
    main_log = codex / "sessions" / "main.jsonl"
    side_log = codex / "sessions" / "side.jsonl"
    main_log.write_bytes(event("task_started", "main") + event("task_complete", "main"))
    side_log.write_bytes(event("turn_aborted", "inherited") + event("task_started", "side"))
    with closing(sqlite3.connect(codex / "state_5.sqlite")) as db, db:
        db.execute("CREATE TABLE threads (id TEXT, rollout_path TEXT, cwd TEXT, title TEXT, archived INTEGER,"
                   " attached_thread_parent_id TEXT, created_at INTEGER)")
        db.executemany("INSERT INTO threads VALUES (?, ?, ?, ?, ?, ?, ?)", [
            (CODEX, str(main_log), r"D:\Fixture", "窗口联动 · 主对话", 0, None, 1),
            (CODEX_SIDE, str(side_log), r"D:\Fixture", "状态机校验", 0, CODEX, 2),
            ("missing", str(side_log.with_name("missing.jsonl")), "", "missing", 0, CODEX, 3),
            ("archived", str(side_log), "", "archived", 1, CODEX, 4),
        ])

    with closing(sqlite3.connect(agy / "conversation_summaries.db")) as db, db:
        db.execute("CREATE TABLE conversation_summaries (conversation_id TEXT, title TEXT, workspace_uris TEXT,"
                   " status TEXT, not_fully_idle INTEGER, step_count INTEGER, last_modified_time TEXT)")
        db.execute("CREATE TABLE conversation_parents (conversation_id TEXT, parent_id TEXT)")
        db.execute("INSERT INTO conversation_summaries VALUES (?, ?, ?, ?, 0, 1, '2026-12-01')",
                   (AGY, "转发链路 · 主会话", '["file:///D:/Fixture"]', "CASCADE_RUN_STATUS_IDLE"))
        db.execute("INSERT INTO conversation_parents VALUES (?, ?)", (AGY_SIDE, AGY))

    for id_, trajectory, status in [(AGY, 4, 3), (AGY_SIDE, 22, 9)]:
        with closing(sqlite3.connect(agy / "conversations" / f"{id_}.db")) as db, db:
            db.execute("CREATE TABLE trajectory_meta (trajectory_type INTEGER)")
            db.execute("INSERT INTO trajectory_meta VALUES (?)", (trajectory,))
            db.execute("CREATE TABLE steps (idx INTEGER, step_type INTEGER, status INTEGER)")
            db.execute("INSERT INTO steps VALUES (1, 14, ?)", (status,))
    layout = root / "app_storage.json"
    layout.write_text(json.dumps({"aux-pane-v2-session": json.dumps(
        {"conversationPanes": {AGY: {"tabs": [{"id": "tab", "content": {"conversationId": AGY_SIDE}}]}}}
    )}), encoding="utf-8")
    return Paths(codex, agy, layout, root / "Antigravity.exe")
