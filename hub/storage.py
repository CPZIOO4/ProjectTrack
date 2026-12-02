"""Read histories and SQLite snapshots without taking a SQLite lock on a source DB."""

import ctypes
import os
import shutil
import sqlite3
import tempfile
import time
from contextlib import closing
from pathlib import Path


def shared_open(path):
    if os.name != "nt":
        return path.open("rb")

    import msvcrt

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateFileW.argtypes = [
        ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p,
        ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p,
    ]
    kernel.CreateFileW.restype = ctypes.c_void_p
    kernel.CloseHandle.argtypes = [ctypes.c_void_p]
    kernel.CloseHandle.restype = ctypes.c_int
    # GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE, OPEN_EXISTING
    handle = kernel.CreateFileW(str(path), 0x80000000, 7, None, 3, 0x80, None)
    if handle == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        fd = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
    except BaseException:
        kernel.CloseHandle(handle)
        raise
    return os.fdopen(fd, "rb")


def signature(path):
    try:
        stat = path.stat()
    except FileNotFoundError:
        return None
    return stat.st_size, stat.st_mtime_ns


def companions(path):
    return path, path.with_name(path.name + "-wal"), path.with_name(path.name + "-shm")


def db_signature(path):
    return tuple(signature(file) for file in companions(path)[:2])


class UnstableSnapshot(OSError):
    pass


def snapshot_query(path, probe_name, query, snapshot_root=None):
    if snapshot_root is None:
        snapshot_root = Path(tempfile.gettempdir()) / "ai_task_hub_snap"
    folder = snapshot_root / probe_name
    if snapshot_root.is_symlink() or folder.is_symlink():
        raise OSError("Snapshot path redirects to another directory")
    if os.name == "nt" and any(
        getattr(directory, "is_junction", lambda: False)()
        for directory in (snapshot_root, folder)
    ):
        raise OSError("Snapshot path is a junction")
    folder.mkdir(parents=True, exist_ok=True)
    try:
        for _ in range(2):
            source_files = companions(path)
            before = db_signature(path)
            if before[0] is None:
                raise FileNotFoundError(path.name)
            has_shm = source_files[2].is_file()
            with tempfile.TemporaryDirectory(prefix="read-", dir=folder) as scratch:
                copy = Path(scratch) / path.name
                try:
                    for source, exists in zip(source_files, (*before, has_shm)):
                        if exists is not None and exists is not False:
                            with shared_open(source) as infile, (copy.parent / source.name).open("wb") as outfile:
                                shutil.copyfileobj(infile, outfile, 1024 * 1024)
                    if before != db_signature(path) or has_shm != source_files[2].is_file():
                        continue
                    with closing(sqlite3.connect(copy.as_uri() + "?mode=ro", uri=True, timeout=0)) as db:
                        db.row_factory = sqlite3.Row
                        db.execute("PRAGMA query_only=ON")
                        db.execute("PRAGMA trusted_schema=OFF")
                        data = query(db)
                    return before, data
                except (FileNotFoundError, PermissionError, sqlite3.OperationalError) as exc:
                    if before != db_signature(path):
                        continue
                    raise exc
        raise UnstableSnapshot("Source changed during both snapshot attempts")
    finally:
        for directory in (folder, snapshot_root):
            try:
                directory.rmdir()
            except OSError:
                pass


class CachedSql:
    def __init__(self, path, probe_name, refresh_seconds=None):
        self.path = path
        self.probe_name = probe_name
        self.refresh_seconds = refresh_seconds
        self.last_signature = None
        self.refreshed_at = float("-inf")
        self.query_key = None
        self.data = None
        self.error = False

    def read(self, query, key=None):
        now = time.monotonic()
        try:
            current = db_signature(self.path)
            if current[0] is None:
                self.data, self.error = None, True
                self.last_signature = None
                return None
            due = self.refresh_seconds is not None and now - self.refreshed_at >= self.refresh_seconds
            if due or current != self.last_signature or key != self.query_key or self.error:
                self.last_signature, self.data = snapshot_query(self.path, self.probe_name, query)
                self.refreshed_at, self.query_key, self.error = now, key, False
        except (OSError, sqlite3.Error):
            self.error = True
            if key != self.query_key or now - self.refreshed_at > 10:
                return None
        return self.data
