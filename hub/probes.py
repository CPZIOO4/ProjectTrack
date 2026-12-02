"""Platform probes and their presentation-independent status aggregation."""

import json
import time
from pathlib import Path
from urllib.parse import unquote, urlsplit

from .config import session_id
from .discovery import Discovery, Paths, codex_database
from .rollout import Rollout, properties
from .storage import CachedSql, shared_open
from .windows import desktop_windows

ACTIVE_AGY_STEPS = {1, 2, 8}
AGY_IDLE_DELAY = 5
STATUS_ORDER = {"NEED_ACTION": 0, "IDLE": 1, "RUNNING": 2, "PENDING": 3, "OFFLINE": 4}


def combined(states):
    states = set(states)
    for candidate in ("NEED_ACTION", "RUNNING", "PENDING", "IDLE"):
        if candidate in states:
            return candidate
    return "OFFLINE" if states else "PENDING"


def safe_workspace_list(raw):
    try:
        uris = json.loads(raw)
    except (TypeError, ValueError):
        return []
    if not isinstance(uris, list):
        return []
    paths = []
    for uri in uris:
        if not isinstance(uri, str):
            continue
        try:
            value = urlsplit(uri)
            if value.scheme != "file" or value.username is not None:
                continue
            path = unquote(value.path).lstrip("/") if not value.netloc else f"//{value.netloc}{unquote(value.path)}"
            if path:
                paths.append(path.replace("/", "\\"))
        except ValueError:
            continue
    return paths


def side(id_, title, status, detail="", opened=False):
    return {"id": id_, "title": title, "status": status, "detail": detail, "open": opened}


def frame(title, workspace, main, children, detail, online, last_activity=None):
    status = combined([main, *(item["status"] for item in children)])
    if online is False:
        status, main = "OFFLINE", "OFFLINE"
        children = [dict(item, status="OFFLINE") for item in children]
        detail = "客户端窗口已关闭。"
    return {"title": title, "workspace": workspace, "main": main, "side": children,
            "status": status, "detail": detail, "last_activity": last_activity}


class CodexProbe:
    def __init__(self, root):
        self.root = root
        self.index = CachedSql(codex_database(root), "codex", refresh_seconds=10)
        self.rollouts = {}

    def scan(self, ids, now, online, stall):
        if not ids:
            self.rollouts.clear()
            return {}

        def query(db):
            results = {}
            columns = {row[1] for row in db.execute("PRAGMA table_info(threads)")}
            for id_ in ids:
                main = db.execute(
                    "SELECT id, rollout_path, cwd, title, archived FROM threads WHERE id = ?", (id_,)
                ).fetchone()
                children = db.execute(
                    "SELECT id, rollout_path, title FROM threads "
                    "WHERE attached_thread_parent_id = ? AND archived = 0 ORDER BY created_at, id",
                    (id_,),
                ).fetchall() if "attached_thread_parent_id" in columns else []
                results[id_] = main, children
            return results

        index = self.index.read(query, ids)
        output, seen = {}, set()
        for id_ in ids:
            main, children = index.get(id_, (None, [])) if index else (None, [])
            status, last_activity = self._rollout(main, now, stall, seen)
            detail = ("超过监测阈值无新增字节，可能在等待审批、输入或长思考。"
                      if status == "NEED_ACTION" else "")
            if main is None:
                detail = "尚未查到本机线程。" if index is not None else "正在等待线程库快照。"
            elif status == "PENDING":
                detail = "正在读取会话记录，或当前 rollout 路径不可用。"
            child_cards = []
            for row in children:
                source = self._path(row)
                if source is None:
                    continue
                child_state, _ = self._rollout(row, now, stall, seen, source)
                hint = "侧边对话长时间无新增字节。" if child_state == "NEED_ACTION" else ""
                child_cards.append(side(row["id"], row["title"] or "侧边对话", child_state, hint))
            output[id_] = frame(
                (main["title"] if main else "") or "Codex 会话",
                [main["cwd"]] if main and main["cwd"] else [], status, child_cards, detail, online, last_activity,
            )
        self.rollouts = {key: value for key, value in self.rollouts.items() if key in seen}
        return output

    def _path(self, row):
        if row is None or not row["rollout_path"]:
            return None
        path = Path(row["rollout_path"])
        if not path.is_absolute():
            path = self.root / path
        try:
            return path if path.suffix.lower() == ".jsonl" and path.is_file() else None
        except OSError:
            return None

    def _rollout(self, row, now, stall, seen, source=None):
        path = source or self._path(row)
        if path is None:
            return "PENDING", None
        key = row["id"], path
        seen.add(key)
        if key not in self.rollouts:
            self.rollouts[key] = Rollout(path)
        tracker = self.rollouts[key]
        tracker.sample(now)
        return tracker.status(now, stall), tracker.last_activity_ts


class AgyTimeline:
    def __init__(self, path, transcript):
        self.source = CachedSql(path, "antigravity-trajectory")
        self.transcript = transcript
        self.last_signature = None
        self.last_change = None
        self.growth_at = None
        self.wait_key = None
        self.wait_since = None

    def read(self, now, summary, *, is_child):
        def query(db):
            trajectory_type = None
            if is_child:
                rows = db.execute("SELECT trajectory_type FROM trajectory_meta").fetchall()
                trajectory_type = {row[0] for row in rows}
            step = db.execute("SELECT idx,step_type,status FROM steps ORDER BY idx DESC LIMIT 1").fetchone()
            return trajectory_type, tuple(step) if step else None

        observed = self.source.read(query, key=is_child)
        if is_child and (observed is None or 22 not in observed[0]):
            return None
        step = observed[1] if observed else None
        try:
            size = self.transcript.stat().st_size
        except OSError:
            size = None
        run_status = (summary["status"] or "") if summary else ""
        not_idle = bool(summary["not_fully_idle"]) if summary else False
        count = summary["step_count"] if summary else None
        previous = self.last_signature
        current = run_status, not_idle, count, step, size
        if current != previous:
            if previous is not None and size is not None and size > (previous[-1] or 0):
                self.growth_at = now
            self.last_signature, self.last_change = current, now

        is_waiting = step is not None and step[2] == 9
        key = step[0] if is_waiting else None
        if key != self.wait_key:
            self.wait_key = key
            self.wait_since = now if is_waiting else None
        if is_waiting and self.wait_since is not None:
            if now - self.wait_since >= AGY_IDLE_DELAY:
                return "NEED_ACTION", "最新步骤持续等待，可能需要审批或输入。"
            return "RUNNING", "正在确认等待状态。"
        if (not_idle or any(run_status.endswith("_" + flag) or run_status == flag
                            for flag in ("RUNNING", "BUSY", "CANCELING"))
                or step and step[2] in ACTIVE_AGY_STEPS):
            return "RUNNING", ""
        if self.growth_at is not None and now - self.growth_at < AGY_IDLE_DELAY:
            return "RUNNING", "会话轨迹近期有追加。"
        if observed is None and summary is None:
            return "PENDING", "正在等待 Antigravity 会话快照。"
        if self.last_change is None or now - self.last_change < AGY_IDLE_DELAY:
            return "PENDING", "正在确认会话静默。"
        return "IDLE", ""


def layout_children(path, ids):
    if not ids:
        return {}
    try:
        with shared_open(path) as stream:
            raw = stream.read(2 * 1024 * 1024)
        key = b'"aux-pane-v2-session"'
        spans = properties(raw, 3 if raw.startswith(b"\xef\xbb\xbf") else 0, {key})
        value = json.loads(raw[slice(*spans[key])])
        layout = json.loads(value) if isinstance(value, str) else value
        panes = layout["conversationPanes"]
    except (AttributeError, IndexError, OSError, KeyError, TypeError, ValueError):
        return {}

    def ids_in(value):
        if isinstance(value, str) and value in ids:
            yield value
        elif isinstance(value, list):
            for item in value:
                yield from ids_in(item)
        elif isinstance(value, dict):
            for name, item in value.items():
                if name not in {"title", "text", "preview", "message", "body", "url"}:
                    yield from ids_in(item)

    opened = {}
    if not isinstance(panes, dict):
        return opened
    for pane in panes.values():
        tabs = pane.get("tabs") if isinstance(pane, dict) else None
        if not isinstance(tabs, list):
            continue
        for tab in tabs:
            if not isinstance(tab, dict):
                continue
            matches = set(ids_in(tab))
            content = tab.get("content")
            title = tab.get("title") or (content.get("title") if isinstance(content, dict) else None)
            for id_ in matches:
                if id_ not in opened or not opened[id_]:
                    opened[id_] = title if len(matches) == 1 and isinstance(title, str) else None
    return opened


class AntigravityProbe:
    def __init__(self, paths):
        self.root = paths.agy
        self.layout = paths.agy_layout
        self.index = CachedSql(self.root / "conversation_summaries.db", "antigravity-index", refresh_seconds=10)
        self.timelines = {}
        self.recent = []

    def timeline(self, id_):
        try:
            session_id(id_)
        except ValueError:
            return None
        if id_ not in self.timelines:
            self.timelines[id_] = AgyTimeline(
                self.root / "conversations" / f"{id_}.db",
                self.root / "brain" / id_ / ".system_generated" / "logs" / "transcript.jsonl",
            )
        return self.timelines[id_]

    def scan(self, ids, now, online):
        def query(db):
            has_parent_table = db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='conversation_parents'"
            ).fetchone()
            parent_filter = (
                "WHERE NOT EXISTS (SELECT 1 FROM conversation_parents e WHERE e.conversation_id = s.conversation_id) "
                if has_parent_table else ""
            )
            recent = db.execute(
                "SELECT s.conversation_id,s.title,s.workspace_uris FROM conversation_summaries s "
                + parent_filter + "ORDER BY s.last_modified_time DESC LIMIT 20"
            ).fetchall()
            data = {}
            for id_ in ids:
                main = db.execute(
                    "SELECT conversation_id,title,workspace_uris,status,not_fully_idle,step_count "
                    "FROM conversation_summaries WHERE conversation_id = ?", (id_,)
                ).fetchone()
                children = db.execute(
                    "SELECT conversation_id FROM conversation_parents WHERE parent_id = ? ORDER BY conversation_id",
                    (id_,),
                ).fetchall() if has_parent_table else []
                data[id_] = main, [row[0] for row in children]
            return recent, data

        index = self.index.read(query, ids)
        if index is None:
            return {id_: frame("Antigravity 会话", [], "PENDING", [], "正在等待摘要库快照。", online)
                    for id_ in ids}
        recent, data = index
        self.recent = [
            {"id": row["conversation_id"], "title": row["title"] or "无标题会话",
             "workspace": safe_workspace_list(row["workspace_uris"])}
            for row in recent
        ]
        seen = set(ids)
        for _, children in data.values():
            seen.update(children)
        opened = layout_children(self.layout, seen - set(ids))
        output = {}
        for id_, (main, children) in data.items():
            status, hint = self.timeline(id_).read(now, main, is_child=False)
            child_cards = []
            for child_id in children:
                timeline = self.timeline(child_id)
                state = timeline.read(now, None, is_child=True) if timeline else None
                if state:
                    title = opened.get(child_id) or f"侧边问题 {len(child_cards) + 1}"
                    child_cards.append(side(child_id, title, *state, opened=child_id in opened))
            output[id_] = frame(
                (main["title"] if main else "") or "Antigravity 会话",
                safe_workspace_list(main["workspace_uris"]) if main else [],
                status, child_cards, hint, online,
            )
        self.timelines = {id_: t for id_, t in self.timelines.items() if id_ in seen}
        return output


class DesktopProbes:
    def __init__(self, paths=None, windows=None, discovery=None):
        self.discovery = None if paths is not None else (discovery or Discovery())
        self.paths = paths
        self.windows = windows
        self.codex = self.agy = None

    def scan(self, config):
        paths = self.discovery.detect(config.paths) if self.discovery else self.paths
        if self.codex is None or paths.codex != self.paths.codex or (
            paths is not self.paths and codex_database(paths.codex) != self.codex.index.path
        ):
            self.codex = CodexProbe(paths.codex)
        if self.agy is None or (paths.agy, paths.agy_layout) != (self.paths.agy, self.paths.agy_layout):
            self.agy = AntigravityProbe(paths)
        self.paths = paths
        visible = self.windows() if self.windows else desktop_windows(paths.codex_exe)
        online = {kind: any(window.platform == kind for window in visible)
                  for kind in ("codex", "antigravity")}
        now = time.monotonic()
        bound = {kind: set() for kind in online}
        for project in config.projects:
            for binding in project.bindings:
                if binding.platform in bound:
                    bound[binding.platform].add(binding.target)

        codex = self.codex.scan(tuple(sorted(bound["codex"])), now, online["codex"], config.codex_stall_seconds)
        agy = self.agy.scan(tuple(sorted(bound["antigravity"])), now, online["antigravity"])
        locations = paths.locations or {}
        data = {"codex": codex, "antigravity": agy}
        for kind, cards in data.items():
            executable, database = locations.get(kind + "_exe"), locations.get(kind + "_home")
            if not online[kind] and executable and database and not (executable.found or database.found):
                for card in cards.values():
                    card["detail"] = "未检测到客户端，可在设置中检查路径。"
        return data, self.agy.recent
