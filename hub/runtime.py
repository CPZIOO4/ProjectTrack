"""Locate bundled assets separately from per-user, writable application data."""

import hashlib
import json
import logging
import os
import shutil
import sys
import tempfile
from dataclasses import dataclass
from logging.handlers import RotatingFileHandler
from pathlib import Path

ASSETS = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[1]))
APP_NAME = "ProjectTrack"
VERSION = "1.0.0"


def user_root(environ=None):
    env = os.environ if environ is None else environ
    local = env.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(local) / APP_NAME


@dataclass(frozen=True)
class Runtime:
    user: Path
    config: Path

    @classmethod
    def resolve(cls, *, desktop=False, config=None):
        user = user_root()
        frozen = getattr(sys, "frozen", False)
        if frozen or desktop:
            default = user / "data" / "hub_config.json"
        else:
            default = ASSETS / "data" / "hub_config.json"
        if not frozen:
            config = config or os.environ.get("PROJECTTRACK_CONFIG")
        else:
            config = None
        return cls(user, Path(config).expanduser() if config else default)

    @property
    def extension(self):
        return self.user / "chrome_ext"

    @property
    def log_directory(self):
        return self.user / "logs"


def is_redirect(path):
    return path.is_symlink() or getattr(path, "is_junction", lambda: False)()


def file_hash(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def sync_extension(source, destination):
    """Replace packaged assets by hash, leaving Chrome's fixed unpacked path intact."""
    source, destination = Path(source), Path(destination)
    if any(is_redirect(path) for path in (destination, destination.parent)):
        raise OSError("Extension directory redirects")
    files = [p for p in source.rglob("*") if p.is_file()]
    if source / "manifest.json" not in files:
        raise OSError("Bundled extension manifest missing")
    destination.mkdir(parents=True, exist_ok=True)
    manifest = destination.parent / ".chrome_ext-assets.json"
    try:
        previous = json.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        previous = {}
    current = {}
    for item in sorted(files, key=lambda path: (path.name == "manifest.json", path.as_posix())):
        name = item.relative_to(source).as_posix()
        target = destination / name
        if not target.resolve().is_relative_to(destination.resolve()) or is_redirect(target):
            raise OSError("Extension asset redirects")
        target.parent.mkdir(parents=True, exist_ok=True)
        digest = file_hash(item)
        current[name] = digest
        if target.is_file() and file_hash(target) == digest:
            continue
        atomically(target, lambda stream: copy_file(item, stream))
    if isinstance(previous, dict):
        for name, digest in previous.items():
            old = destination / name
            if (name not in current and old.resolve().is_relative_to(destination.resolve())
                    and not is_redirect(old) and old.is_file() and file_hash(old) == digest):
                old.unlink()
    if previous != current:
        atomically(manifest, lambda stream: stream.write(json.dumps(current, indent=2).encode()))
    return destination


def copy_file(path, stream):
    with path.open("rb") as source:
        shutil.copyfileobj(source, stream)


def atomically(path, write):
    temp = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, suffix=".tmp", delete=False) as stream:
            temp = Path(stream.name)
            write(stream)
        temp.replace(path)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def configure_logs(runtime):
    runtime.log_directory.mkdir(parents=True, exist_ok=True)
    root = logging.getLogger()
    if any(getattr(h, "projecttrack_file", False) for h in root.handlers):
        return
    handler = RotatingFileHandler(runtime.log_directory / "projecttrack.log", maxBytes=524_288,
                                  backupCount=2, encoding="utf-8")
    handler.projecttrack_file = True
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
    root.addHandler(handler)
    root.setLevel(logging.INFO)
    if os.environ.get("PROJECTTRACK_DEBUG_INPUT") == "1":
        logging.getLogger("projecttrack.desktop").setLevel(logging.DEBUG)
