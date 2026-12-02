"""FastAPI dashboard and localhost-only APIs."""

import asyncio
import logging
from contextlib import asynccontextmanager
from dataclasses import asdict, replace
from urllib.parse import urlsplit
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Request, WebSocket
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .chrome import ChromeBridge, EXTENSION_ORIGIN
from .config import Binding, ConfigFile, PathOverrides, Project, project_name
from .discovery import expand
from .runtime import ASSETS, Runtime, VERSION
from .probes import DesktopProbes, STATUS_ORDER, combined, frame
from .windows import Jump, chrome_executable, focus_chrome, launch_application, navigate_desktop, reveal_folder

HOST = "127.0.0.1"
PORT = 18765
ADDRESS = f"{HOST}:{PORT}"
URL = f"http://{ADDRESS}"
ROOT = ASSETS
LOG = logging.getLogger("projecttrack")


class ProjectInput(BaseModel):
    name: str = Field(max_length=120)


class BindingInput(BaseModel):
    target: str = Field(max_length=8192)


class SettingsInput(BaseModel):
    paths: dict[str, str]
    codex_stall_seconds: float = Field(ge=5, le=3600)


class Hub:
    def __init__(self, config_path, desktop=None, on_status=None):
        self.config = ConfigFile(config_path)
        self.desktop = desktop or DesktopProbes()
        self.bridge = ChromeBridge()
        self.data = {}
        self.recent = []
        self.fault = False
        self.changed = asyncio.Event()
        self.stopped = False
        self.on_status = on_status

    async def poll(self):
        while not self.stopped:
            self.changed.clear()
            config = self.config.value
            try:
                self.data, self.recent = await asyncio.to_thread(self.desktop.scan, config)
                self.fault = False
            except (OSError, ValueError):
                self.fault = True
            except Exception as exc:  # Keep polling without logging raw file or payload data.
                if not self.fault:
                    LOG.warning("Probe error (%s)", type(exc).__name__)
                self.fault = True
            if self.on_status:
                self.on_status(tuple(project["status"] for project in self.view()["projects"]))
            if not self.stopped:
                try:
                    await asyncio.wait_for(self.changed.wait(), timeout=config.poll_seconds)
                except asyncio.TimeoutError:
                    pass

    async def sync_chrome(self):
        await self.bridge.set_urls({
            binding.target for project in self.config.value.projects for binding in project.bindings
            if binding.platform == "chrome"
        })

    def project(self, project_id):
        for value in self.config.value.projects:
            if value.id == project_id:
                return value
        raise HTTPException(404, "找不到该项目。")

    def write_config(self, config):
        try:
            self.config.save(config)
        except OSError as exc:
            raise HTTPException(503, "本地配置未能保存，请检查文件权限。") from exc
        self.changed.set()

    def save(self, projects):
        self.write_config(replace(self.config.value, projects=tuple(projects)))

    def settings(self):
        paths = self.desktop.paths
        locations = paths.locations if paths else None
        return {
            "paths": asdict(self.config.value.paths),
            "locations": {key: value.as_json() for key, value in (locations or {}).items()},
            "codex_stall_seconds": self.config.value.codex_stall_seconds,
        }

    def replace_project(self, project):
        self.save(project if row.id == project.id else row for row in self.config.value.projects)

    def view(self):
        projects = []
        for project in self.config.value.projects:
            cards = []
            for binding in project.bindings:
                if binding.platform == "chrome":
                    tab = self.bridge.tab(binding.target)
                    status = tab.status if tab else "OFFLINE"
                    domain = urlsplit(binding.target).netloc
                    hint = ("Chrome 桥接未连接。" if not self.bridge.connected else
                            "没有匹配的 Chrome 标签页。" if not tab else "")
                    card = frame((tab.title if tab else "") or domain,
                                 [binding.address], status, [], hint, None)
                    card["subtitle"] = domain
                else:
                    card = self.data.get(binding.platform, {}).get(binding.target)
                    if card is None:
                        card = frame("正在读取会话", [], "PENDING", [], "正在等待探针采样。", None)
                cards.append({"id": binding.id, "platform": binding.platform, "target": binding.target, **card})
            status = combined(card["status"] for card in cards)
            projects.append({"id": project.id, "name": project.name, "status": status, "bindings": cards})
        projects.sort(key=lambda project: STATUS_ORDER[project["status"]])
        return {"projects": projects, "antigravity_recent": self.recent,
                "chrome_connected": self.bridge.connected, "probe_error": self.fault}


def make_app(config_path=None, desktop=None, *, runtime=None, on_status=None):
    runtime = runtime or Runtime.resolve(config=config_path)
    hub = Hub(config_path or runtime.config, desktop, on_status)

    @asynccontextmanager
    async def lifespan(_):
        await hub.sync_chrome()
        work = asyncio.create_task(hub.poll())
        try:
            yield
        finally:
            hub.stopped = True
            hub.changed.set()
            await work

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.hub = hub

    @app.middleware("http")
    async def loopback(request: Request, call_next):
        if request.headers.get("host") != ADDRESS:
            return JSONResponse({"detail": "请使用本地面板地址。"}, status_code=403)
        if request.method not in {"GET", "HEAD", "OPTIONS"} and request.headers.get("origin") != URL:
            return JSONResponse({"detail": "只接受本地面板发出的操作。"}, status_code=403)
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; "
            "form-action 'self'"
        )
        return response

    app.mount("/static", StaticFiles(directory=ROOT / "web"), name="static")

    @app.get("/")
    async def dashboard():
        return FileResponse(ROOT / "web" / "index.html")

    @app.get("/health")
    async def health():
        return {"projecttrack_bridge": 1, "version": VERSION}

    @app.get("/api/state")
    async def state():
        return hub.view()

    @app.get("/api/settings")
    async def settings():
        return hub.settings()

    @app.put("/api/settings")
    async def save_settings(data: SettingsInput):
        try:
            paths = PathOverrides.from_mapping(data.paths)
            for key, value in asdict(paths).items():
                if value:
                    path = expand(value)
                    if not path.is_absolute() or (key.endswith("_exe") and path.suffix.lower() != ".exe"):
                        raise ValueError("请填写绝对路径。可执行文件需要以 .exe 结尾。")
        except (OSError, RuntimeError, ValueError) as exc:
            raise HTTPException(400, "请检查目录或 .exe 的绝对路径。") from exc
        hub.write_config(replace(hub.config.value, paths=paths, codex_stall_seconds=data.codex_stall_seconds))
        return hub.settings()

    @app.post("/api/extension-folder")
    async def extension_folder():
        try:
            if not runtime.extension.is_dir():
                raise FileNotFoundError
            await asyncio.to_thread(reveal_folder, runtime.extension)
        except (OSError, AttributeError) as exc:
            raise HTTPException(503, "扩展目录未就绪，请重启 ProjectTrack。") from exc
        return {"message": "已在文件资源管理器定位扩展目录。"}

    @app.post("/api/projects", status_code=201)
    async def add_project(data: ProjectInput):
        try:
            name = project_name(data.name)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        project = Project(str(uuid4()), name)
        hub.save((*hub.config.value.projects, project))
        return {"id": project.id}

    @app.delete("/api/projects/{project_id}", status_code=204)
    async def delete_project(project_id: str):
        hub.project(project_id)
        hub.save(item for item in hub.config.value.projects if item.id != project_id)
        await hub.sync_chrome()

    @app.post("/api/projects/{project_id}/bindings", status_code=201)
    async def bind(project_id: str, data: BindingInput):
        project = hub.project(project_id)
        try:
            binding = Binding.create(data.target)
        except ValueError as exc:
            raise HTTPException(400, str(exc) if not isinstance(exc, UnicodeError) else "地址格式无效。") from exc
        if any((item.platform, item.target) == (binding.platform, binding.target) for item in project.bindings):
            raise HTTPException(409, "这个通道已在该项目中。")
        hub.replace_project(replace(project, bindings=(*project.bindings, binding)))
        await hub.sync_chrome()
        return {"id": binding.id}

    def get_binding(project_id, binding_id):
        project = hub.project(project_id)
        for item in project.bindings:
            if item.id == binding_id:
                return project, item
        raise HTTPException(404, "找不到该通道。")

    @app.delete("/api/projects/{project_id}/bindings/{binding_id}", status_code=204)
    async def unbind(project_id: str, binding_id: str):
        project, binding = get_binding(project_id, binding_id)
        hub.replace_project(replace(project, bindings=tuple(item for item in project.bindings if item != binding)))
        await hub.sync_chrome()

    @app.post("/api/projects/{project_id}/bindings/{binding_id}/activate")
    async def activate(project_id: str, binding_id: str):
        _, binding = get_binding(project_id, binding_id)
        try:
            if binding.platform == "chrome":
                result = await hub.bridge.navigate(binding.target, binding.address)
                if result is None:
                    executable = await asyncio.to_thread(chrome_executable)
                    await asyncio.to_thread(launch_application, executable, binding.address)
                    jump = Jump("桥接未连接，已请求 Chrome 打开网页。")
                elif not result.ok:
                    raise HTTPException(503, "Chrome 未确认切换。")
                else:
                    foreground = await asyncio.to_thread(focus_chrome, result.title, result.bounds)
                    jump = (Jump("Chrome 已切换到会话标签页。") if foreground or result.focused else
                            Jump("标签页已切换，Chrome 窗口尚未确认到前台。", False))
            else:
                card = hub.data.get(binding.platform, {}).get(binding.target, {})
                titles = [card.get("title", ""), *(item["title"] for item in card.get("side", []))]
                jump = await asyncio.to_thread(navigate_desktop, binding, hub.desktop.paths, titles)
        except asyncio.TimeoutError as exc:
            raise HTTPException(504, "Chrome 未及时确认，打开状态未知。") from exc
        except (AttributeError, OSError) as exc:
            raise HTTPException(503, "无法唤醒目标，请检查应用及协议是否已安装。") from exc
        return asdict(jump)

    @app.websocket("/ws/chrome")
    async def chrome_socket(ws: WebSocket):
        if ws.headers.get("host") != ADDRESS or ws.headers.get("origin") != EXTENSION_ORIGIN:
            await ws.close(code=1008)
            return
        await hub.bridge.listen(ws)

    return app
