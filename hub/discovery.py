"""Resolve local data stores and application entry points, independently of a PC's paths."""

import ctypes as ct
import os
import re
import time
from ctypes import wintypes as w
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID

from .config import PathOverrides
from .windows import bind, is_codex, process_images

UNINSTALL = r"Software\Microsoft\Windows\CurrentVersion\Uninstall"
AGY_DIRS = ("antigravity", "antigravity-ide", "antigravity-cli")
AGY_EXE = "Antigravity.exe"
CODEX_EXES = ("ChatGPT.exe", "Codex.exe")


def expand(raw):
    return Path(os.path.expandvars(raw.strip().strip('"'))).expanduser()


def available(path, kind="file"):
    try:
        return path is not None and (path.is_file() if kind == "file" else path.is_dir())
    except OSError:
        return False


def first_file(paths):
    return next((path for path in paths if available(path)), None)


def command_executable(raw):
    if not isinstance(raw, str):
        return None
    match = re.match(r'^\s*(?:"([^"]+\.exe)"|([^"]+?\.exe)(?=$|\s|,))', raw, re.I)
    return expand(match[1] or match[2]) if match else None


def registry_value(key, name="", *, user_first=True):
    if os.name != "nt":
        return None
    import winreg

    hives = (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE)
    for hive in hives if user_first else hives[::-1]:
        for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
            try:
                with winreg.OpenKey(hive, key, 0, winreg.KEY_READ | view) as handle:
                    return winreg.QueryValueEx(handle, name)[0]
            except OSError:
                pass
    return None


def uninstall_locations(product, names):
    if os.name != "nt":
        return ()
    import winreg

    locations = []
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
            try:
                with winreg.OpenKey(hive, UNINSTALL, 0, winreg.KEY_READ | view) as base:
                    for i in range(winreg.QueryInfoKey(base)[0]):
                        try:
                            with winreg.OpenKey(base, winreg.EnumKey(base, i)) as key:
                                label = winreg.QueryValueEx(key, "DisplayName")[0]
                                if not isinstance(label, str) or not product.fullmatch(label.strip()):
                                    continue
                                for field in ("InstallLocation", "DisplayIcon"):
                                    try:
                                        value = winreg.QueryValueEx(key, field)[0]
                                    except OSError:
                                        continue
                                    if not isinstance(value, str) or not value.strip():
                                        continue
                                    if field == "InstallLocation":
                                        locations.extend(expand(value) / name for name in names)
                                    else:
                                        path = command_executable(value)
                                        if path and path.name.lower() in {name.lower() for name in names}:
                                            locations.append(path)
                        except OSError:
                            continue
            except OSError:
                pass
    return tuple(dict.fromkeys(locations))


def shortcut_target(path):
    """Read a Windows Shell Link through IPersistFile/IShellLinkW."""
    if os.name != "nt":
        return None
    ole = ct.WinDLL("ole32")
    initialize = bind(ole, "CoInitializeEx", [ct.c_void_p, w.DWORD], ct.c_long)
    hr = initialize(None, 2)
    owned = hr in (0, 1)
    if not owned and hr & 0xFFFFFFFF != 0x80010106:  # RPC_E_CHANGED_MODE
        return None

    def guid(value):
        return (ct.c_ubyte * 16).from_buffer_copy(UUID(value).bytes_le)

    def method(pointer, index, result, *types):
        table = ct.cast(pointer, ct.POINTER(ct.POINTER(ct.c_void_p))).contents
        return ct.WINFUNCTYPE(result, ct.c_void_p, *types)(table[index])

    shell, persist = ct.c_void_p(), ct.c_void_p()
    try:
        clsid = guid("00021401-0000-0000-c000-000000000046")
        iid = guid("000214f9-0000-0000-c000-000000000046")
        create = bind(ole, "CoCreateInstance", [ct.c_void_p, ct.c_void_p, w.DWORD, ct.c_void_p,
                                                ct.POINTER(ct.c_void_p)], ct.c_long)
        if create(clsid, None, 1, iid, ct.byref(shell)) < 0:
            return None
        ipersist = guid("0000010b-0000-0000-c000-000000000046")
        if method(shell, 0, ct.c_long, ct.c_void_p, ct.POINTER(ct.c_void_p))(
            shell, ipersist, ct.byref(persist)
        ) < 0:
            return None
        if method(persist, 5, ct.c_long, w.LPCWSTR, w.DWORD)(persist, str(path), 0) < 0:
            return None
        buffer = ct.create_unicode_buffer(32768)
        if method(shell, 3, ct.c_long, w.LPWSTR, ct.c_int, ct.c_void_p, w.DWORD)(
            shell, buffer, len(buffer), None, 4
        ) < 0 or not buffer.value:
            return None
        return expand(buffer.value)
    finally:
        for pointer in (persist, shell):
            if pointer:
                method(pointer, 2, w.ULONG)(pointer)
        if owned:
            ole.CoUninitialize()


def start_menu_locations(needle, names, environ):
    suffix = Path("Microsoft/Windows/Start Menu/Programs")
    matches = []
    for variable in ("APPDATA", "ProgramData"):
        value = environ.get(variable)
        if not value:
            continue
        try:
            for link in (Path(value) / suffix).rglob("*.lnk"):
                if needle in link.stem.lower():
                    path = shortcut_target(link)
                    if path and path.name.lower() in {name.lower() for name in names}:
                        matches.append(path)
        except OSError:
            pass
    return tuple(matches)


def codex_database(home):
    try:
        choices = [(int(match[1]), path) for path in home.glob("state_*.sqlite")
                   if (match := re.fullmatch(r"state_(\d+)\.sqlite", path.name)) and available(path)]
        if choices:
            return max(choices)[1]
    except OSError:
        pass
    return home / "state_5.sqlite"


@dataclass(frozen=True)
class Location:
    path: Path | None
    source: str
    found: bool

    def as_json(self):
        return {"path": str(self.path) if self.path else "", "source": self.source, "found": self.found}


@dataclass(frozen=True)
class Paths:
    codex: Path
    agy: Path
    agy_layout: Path
    agy_exe: Path | None
    codex_exe: Path | None = None
    locations: dict | None = None


class Discovery:
    def __init__(self, *, home=None, environ=None, processes=process_images, ttl=8):
        self.environ = os.environ if environ is None else environ
        self.home = Path.home() if home is None else Path(home)
        self.local = Path(self.environ.get("LOCALAPPDATA") or self.home / "AppData/Local")
        self.roaming = Path(self.environ.get("APPDATA") or self.home / "AppData/Roaming")
        self.processes = processes
        self.ttl = ttl
        self.previous = None
        self.overrides = None
        self.expires = 0
        self.installs = {}
        self.install_expires = 0

    def refresh(self):
        self.expires = self.install_expires = 0

    def detect(self, overrides=PathOverrides()):
        now = time.monotonic()
        if now < self.expires and overrides == self.overrides:
            return self.previous

        codex_default = self.home / ".codex"
        env_home = expand(self.environ["CODEX_HOME"]) if self.environ.get("CODEX_HOME") else None
        codex, codex_source = codex_default, "default"
        if overrides.codex_home:
            codex, codex_source = expand(overrides.codex_home), "manual"
        elif env_home and (available(codex_database(env_home)) or not available(codex_database(codex_default))):
            codex, codex_source = env_home, "environment"

        agy_candidates = tuple(self.home / ".gemini" / part for part in AGY_DIRS)
        agy = (expand(overrides.antigravity_home) if overrides.antigravity_home else
               next((path for path in agy_candidates if available(path / "conversation_summaries.db")),
                    agy_candidates[0]))

        images = self.processes() if not overrides.codex_exe or not overrides.antigravity_exe else ()
        agy_exe = self.resolve_exe("antigravity", overrides.antigravity_exe, images, now)
        codex_exe = self.resolve_exe("codex", overrides.codex_exe, images, now)
        paths = Paths(codex, agy, self.roaming / "Antigravity" / "app_storage.json",
                      agy_exe.path if agy_exe.found else None, codex_exe.path if codex_exe.found else None, {
                          "codex_home": Location(codex, codex_source, available(codex_database(codex))),
                          "codex_exe": codex_exe,
                          "antigravity_home": Location(
                              agy, "manual" if overrides.antigravity_home else "default",
                              available(agy / "conversation_summaries.db"),
                          ),
                          "antigravity_exe": agy_exe,
                      })
        self.previous, self.overrides, self.expires = paths, overrides, now + self.ttl
        return paths

    def resolve_exe(self, platform, override, images, now):
        if override:
            path = expand(override)
            return Location(path, "manual", path.suffix.lower() == ".exe" and available(path))
        if platform == "antigravity":
            running = first_file(path for path in images if path.name.lower() == "antigravity.exe")
            if running is None:
                running = first_file(parent / AGY_EXE for path in images if path.name.lower() == "language_server.exe"
                                     for parent in list(path.parents)[:4])
        else:
            running = first_file(path for path in images if is_codex(path))
        if running:
            return Location(running, "process", True)

        if now >= self.install_expires:
            self.installs.clear()
            self.install_expires = now + 60
        if platform not in self.installs:
            self.installs[platform] = self.find_install(platform)
        return self.installs[platform]

    def find_install(self, platform):
        is_agy = platform == "antigravity"
        protocol = command_executable(registry_value(rf"Software\Classes\{platform}\shell\open\command"))
        if available(protocol):
            return Location(protocol, "protocol", True)
        names = (AGY_EXE,) if is_agy else CODEX_EXES
        product = re.compile(r"(?:Google )?Antigravity(?: [\d.]+)?" if is_agy else r"(?:OpenAI )?Codex", re.I)
        installed = first_file(uninstall_locations(product, names))
        if installed:
            return Location(installed, "registry", True)
        shortcut = first_file(start_menu_locations(platform, names, self.environ))
        if shortcut:
            return Location(shortcut, "shortcut", True)
        program = self.environ.get("ProgramFiles")
        if is_agy:
            defaults = [self.local / "Programs" / "antigravity" / AGY_EXE]
            if program:
                defaults.append(Path(program) / "Antigravity" / AGY_EXE)
        else:
            defaults = [self.local / "Programs" / "Codex" / name for name in names]
            if program:
                try:
                    defaults.extend(p / "app" / "ChatGPT.exe"
                                    for p in (Path(program) / "WindowsApps").glob("OpenAI.Codex_*"))
                except OSError:
                    pass
        default = first_file(defaults)
        return Location(default, "default" if default else "missing", bool(default))


def find_chrome():
    running = first_file(path for path in process_images() if path.name.lower() == "chrome.exe")
    if running:
        return running
    registered = registry_value(r"Software\Microsoft\Windows\CurrentVersion\App Paths\chrome.exe")
    if isinstance(registered, str) and available(expand(registered)):
        return expand(registered)
    return first_file(Path(os.environ[var]) / "Google/Chrome/Application/chrome.exe"
                      for var in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA") if os.environ.get(var))


def webview2_available():
    version = registry_value(
        r"Software\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}", "pv",
    )
    return isinstance(version, str) and any(char in "123456789" for char in version)
