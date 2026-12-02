"""Project bindings, non-secret reopen addresses and local path overrides."""

import json
import os
import re
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path
from urllib.parse import parse_qsl, quote, urlencode, urlsplit, urlunsplit
from uuid import UUID, uuid4

IDENTITY_PARAMS = {
    "id", "chat", "chatId", "chat_id", "cid", "conversation", "conversationId",
    "conversation_id", "session", "session_id", "thread", "thread_id",
}
UUID_PATTERN = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", re.I)
QUERY_ID = re.compile(r"[A-Za-z0-9_.~-]{1,128}")
VIEW_PARAMS = {"view", "mode", "lang", "locale", "tab", "format", "theme"}


def reopen_address(raw, target):
    """Keep the original path, safe display parameters and a plain navigation anchor."""
    url = urlsplit(raw)
    query = [(key, value) for key, value in parse_qsl(url.query, max_num_fields=128)
             if key in (IDENTITY_PARAMS | VIEW_PARAMS) and QUERY_ID.fullmatch(value)]
    fragment = url.fragment if QUERY_ID.fullmatch(url.fragment) else ""
    address = urlunsplit(("https", urlsplit(target).netloc, url.path, urlencode(query), fragment))
    return address if web_target(address) == target else target


def session_id(value):
    if not isinstance(value, str) or not UUID_PATTERN.fullmatch(value):
        raise ValueError("请输入完整的 36 位会话 UUID。")
    return str(UUID(value))


def web_target(raw):
    if len(raw) > 8192 or "\\" in raw or any(ord(char) < 32 for char in raw):
        raise ValueError("网页地址格式无效。")
    url = urlsplit(raw)
    if url.scheme != "https" or not url.hostname:
        raise ValueError("Chrome 通道只接受有效的 HTTPS 地址。")
    if url.username is not None or url.password is not None:
        raise ValueError("请输入不含登录凭据的网页地址。")
    host = url.hostname.encode("idna").decode("ascii").lower()
    if ":" in host:
        host = f"[{host}]"
    if url.port and url.port != 443:
        host = f"{host}:{url.port}"
    path = quote(url.path or "/", safe="/%:@!$&'()*+,;=-._~")
    parts = []
    for part in path.split("/"):
        dot = re.sub(r"%2e", ".", part, flags=re.I)
        if dot == ".":
            continue
        if dot == "..":
            if len(parts) > 1:
                parts.pop()
            continue
        parts.append(part)
    if re.sub(r"%2e", ".", path.split("/")[-1], flags=re.I) in {".", ".."}:
        parts.append("")
    path = "/".join(parts).rstrip("/") or "/"
    path = re.sub(r"%[0-9a-fA-F]{2}", lambda match: match[0].upper(), path)
    params = [(key, value) for key, value in parse_qsl(url.query, max_num_fields=128)
              if key in IDENTITY_PARAMS and QUERY_ID.fullmatch(value)]
    return urlunsplit(("https", host, path, urlencode(sorted(params)), ""))


def identify(raw):
    raw = raw.strip()
    if raw.lower().startswith("codex:"):
        url = urlsplit(raw)
        if url.scheme != "codex" or url.netloc.lower() != "threads" or url.query or url.fragment:
            raise ValueError("请输入 codex://threads/<UUID> 本机会话链接。")
        return "codex", session_id(url.path.removeprefix("/"))
    if raw.lower().startswith("https://"):
        return "chrome", web_target(raw)
    return "antigravity", session_id(raw)


@dataclass(frozen=True)
class Binding:
    id: str
    platform: str
    target: str
    open_url: str | None = None

    @classmethod
    def create(cls, raw):
        platform, target = identify(raw)
        address = reopen_address(raw.strip(), target) if platform == "chrome" else None
        return cls(str(uuid4()), platform, target, address if address != target else None)

    @property
    def address(self):
        return self.open_url or self.target


@dataclass(frozen=True)
class Project:
    id: str
    name: str
    bindings: tuple[Binding, ...] = ()


@dataclass(frozen=True)
class PathOverrides:
    codex_home: str = ""
    codex_exe: str = ""
    antigravity_home: str = ""
    antigravity_exe: str = ""

    @classmethod
    def from_mapping(cls, raw):
        if not isinstance(raw, dict):
            raise ValueError("路径覆盖设置格式无效。")
        values = {}
        for key in cls.__dataclass_fields__:
            value = raw.get(key, "")
            if not isinstance(value, str) or len(value) > 4096 or any(ord(c) < 32 for c in value):
                raise ValueError("路径覆盖设置格式无效。")
            values[key] = value.strip()
        return cls(**values)


@dataclass(frozen=True)
class Config:
    projects: tuple[Project, ...] = ()
    codex_stall_seconds: float = 90
    poll_seconds: float = 1.5
    paths: PathOverrides = PathOverrides()

    def as_json(self):
        return asdict(self)


def project_name(raw):
    name = raw.strip()
    if not name or len(name) > 80 or any(ord(char) < 32 for char in name):
        raise ValueError("项目名称需要 1 至 80 个字符。")
    return name


class ConfigFile:
    def __init__(self, path):
        self.path = Path(path)
        self.value = self._load()

    def _load(self):
        if not self.path.exists():
            return Config()
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            projects = []
            seen_ids = set()
            for entry in data.get("projects", []):
                bindings = []
                ids = set()
                targets = set()
                for item in entry.get("bindings", []):
                    platform = item["platform"]
                    target = item["target"]
                    parsed = identify(f"codex://threads/{target}" if platform == "codex" else target)
                    binding_id = session_id(item["id"])
                    if parsed[0] != platform or parsed in targets or binding_id in ids:
                        raise ValueError
                    address = None
                    if platform == "chrome" and item.get("open_url"):
                        candidate = reopen_address(item["open_url"], parsed[1])
                        address = candidate if candidate != parsed[1] else None
                    bindings.append(Binding(binding_id, *parsed, address))
                    targets.add(parsed)
                    ids.add(binding_id)
                project_id = session_id(entry["id"])
                if project_id in seen_ids:
                    raise ValueError
                seen_ids.add(project_id)
                projects.append(Project(project_id, project_name(entry["name"]), tuple(bindings)))
            stall = float(data.get("codex_stall_seconds", 90))
            poll = float(data.get("poll_seconds", 1.5))
            if not 5 <= stall <= 3600 or not 0.5 <= poll <= 60:
                raise ValueError
            return Config(tuple(projects), stall, poll, PathOverrides.from_mapping(data.get("paths", {})))
        except (AttributeError, KeyError, OSError, TypeError, ValueError) as exc:
            raise ValueError("hub_config.json 无法读取或校验，已保留原文件。") from exc

    def save(self, config):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=self.path.parent, suffix=".tmp", delete=False,
            ) as stream:
                temp = Path(stream.name)
                json.dump(config.as_json(), stream, ensure_ascii=False, indent=2)
                stream.write("\n")
                stream.flush()
                os.fsync(stream.fileno())
            temp.replace(self.path)
            self.value = config
        finally:
            if temp is not None:
                temp.unlink(missing_ok=True)
