"""Interpret Codex lifecycle events while skipping all prompt and response values."""

import json
import re
from datetime import datetime, timezone

from .storage import shared_open

STRING = re.compile(rb'"[^"\\]*(?:\\.[^"\\]*)*"', re.S)
STRUCTURAL = re.compile(rb'["{}\[\]]')
SEPARATOR = re.compile(rb'[^ \t\r\n]')
LIFECYCLE = {b'"task_started"', b'"task_complete"', b'"turn_aborted"'}
READ_BUDGET = 64 * 1024 * 1024


def value_end(data, start):
    token = data[start]
    if token == ord('"'):
        return STRING.match(data, start).end()
    if token in b"{[":
        depth = 1
        position = start + 1
        while depth:
            mark = STRUCTURAL.search(data, position)
            if mark is None:
                raise ValueError("Incomplete JSON value")
            position = mark.end()
            if mark[0] == b'"':
                position = STRING.match(data, mark.start()).end()
            elif mark[0] in (b"{", b"["):
                depth += 1
            else:
                depth -= 1
        return position
    return re.compile(rb"[^,\]}\r\n\t ]+").match(data, start).end()


def properties(data, start, wanted):
    """Return only the byte ranges of selected fields, including nested values."""
    position = SEPARATOR.search(data, start).start()
    if data[position] != ord("{"):
        return {}
    selected = {}
    while True:
        position = SEPARATOR.search(data, position + 1).start()
        if data[position] == ord("}"):
            return selected
        key = STRING.match(data, position)
        colon = SEPARATOR.search(data, key.end()).start()
        if data[colon] != ord(":"):
            raise ValueError("Invalid JSON object")
        left = SEPARATOR.search(data, colon + 1).start()
        right = value_end(data, left)
        if key[0] in wanted:
            selected[key[0]] = (left, right)
            if len(selected) == len(wanted):
                return selected
        position = SEPARATOR.search(data, right).start()
        if data[position] == ord("}"):
            return selected
        if data[position] != ord(","):
            raise ValueError("Invalid JSON object separator")


def lifecycle(line):
    if b'"event_msg"' not in line or not any(marker in line for marker in LIFECYCLE):
        return None
    try:
        props = properties(line, 3 if line.startswith(b"\xef\xbb\xbf") else 0,
                           {b'"type"', b'"payload"', b'"timestamp"'})
        if line[slice(*props[b'"type"'])] != b'"event_msg"':
            return None
        payload = properties(line, props[b'"payload"'][0], {b'"type"', b'"turn_id"'})
        name = line[slice(*payload[b'"type"'])]
        if name not in LIFECYCLE:
            return None
        start, end = payload[b'"turn_id"']
        if end - start > 130:
            return None
        turn_id = json.loads(line[start:end])
        if not isinstance(turn_id, str) or not turn_id:
            return None
        ts = props.get(b'"timestamp"')
        timestamp = json.loads(line[slice(*ts)]) if ts and ts[1] - ts[0] < 64 else None
        return name, turn_id, timestamp
    except (AttributeError, IndexError, KeyError, TypeError, ValueError):
        return None


class Rollout:
    def __init__(self, path):
        self.path = path
        self.offset = 0
        self.identity = None
        self.last_size = None
        self.last_growth = None
        self.last_activity_ts = None
        self.active_turns = set()
        self.readable = False
        self.ready = False

    def sample(self, now):
        try:
            with shared_open(self.path) as stream:
                import os

                stat = os.fstat(stream.fileno())
                identity = (stat.st_dev, stat.st_ino)
                size = stat.st_size
                if self.identity != identity or (self.last_size is not None and size < self.last_size):
                    self.offset = 0
                    self.last_activity_ts = None
                    self.active_turns.clear()
                    self.identity = identity

                if size != self.last_size:
                    self.last_growth = now
                    self.last_activity_ts = datetime.now(timezone.utc).isoformat()
                    self.last_size = size

                stream.seek(self.offset)
                initial_offset = self.offset
                while self.offset < size and self.offset - initial_offset < READ_BUDGET:
                    line = stream.readline(size - self.offset)
                    if not line.endswith(b"\n"):
                        break
                    self.offset += len(line)
                    event = lifecycle(line)
                    if not event:
                        continue
                    marker, turn_id, event_time = event
                    if marker == b'"task_started"':
                        self.active_turns.add(turn_id)
                    else:
                        self.active_turns.discard(turn_id)
                    if initial_offset == 0 and self.last_growth == now and isinstance(event_time, str):
                        self.last_activity_ts = event_time
                self.ready = self.offset == size or self.offset - initial_offset < READ_BUDGET
                self.readable = True
        except OSError:
            self.readable = False

    def status(self, now, stall_seconds):
        if not self.readable or not self.ready:
            return "PENDING"
        if not self.active_turns:
            return "IDLE"
        if self.last_growth is not None and now - self.last_growth >= stall_seconds:
            return "NEED_ACTION"
        return "RUNNING"
