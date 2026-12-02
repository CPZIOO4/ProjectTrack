"""Loopback relay for observed Chrome tabs and round-trip activation requests."""

import asyncio
from dataclasses import dataclass, field
from uuid import uuid4

from starlette.websockets import WebSocketDisconnect

EXTENSION_ORIGIN = "chrome-extension://hnfbooigenjpijdpenbbalafammfnlji"
TAB_STATES = ("RUNNING", "PENDING", "IDLE")


def tab_title(value):
    return " ".join(value[:1000].split())[:512] if isinstance(value, str) else ""


@dataclass(frozen=True)
class Tab:
    target: str
    status: str
    window: int
    title: str
    active: bool


@dataclass(frozen=True)
class Reply:
    ok: bool
    focused: bool = False
    title: str = ""
    bounds: tuple | None = None

    @classmethod
    def decode(cls, data):
        raw = data.get("bounds")
        bounds = None
        if isinstance(raw, list) and len(raw) == 4 and all(type(value) is int for value in raw):
            if all(abs(value) <= 100000 for value in raw) and min(raw[2:]) > 0:
                bounds = tuple(raw)
        return cls(data.get("ok") is True, data.get("focused") is True, tab_title(data.get("title")), bounds)


@dataclass(eq=False)
class Peer:
    ws: object
    tabs: dict = field(default_factory=dict)
    requests: dict = field(default_factory=dict)
    send_lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    async def send(self, data):
        async with self.send_lock:
            await self.ws.send_json(data)


class ChromeBridge:
    def __init__(self):
        self.peers = set()
        self.urls = set()
        self.revision = 0

    @property
    def connected(self):
        return bool(self.peers)

    def watch_message(self):
        return {"type": "watch", "revision": self.revision, "urls": sorted(self.urls)}

    async def set_urls(self, urls):
        if urls == self.urls:
            return
        self.urls = urls
        self.revision += 1
        for peer in self.peers:
            peer.tabs = {id_: tab for id_, tab in peer.tabs.items() if tab.target in urls}

        async def update(peer):
            try:
                await peer.send(self.watch_message())
            except (RuntimeError, OSError, WebSocketDisconnect):
                self.drop(peer)

        await asyncio.gather(*(update(peer) for peer in tuple(self.peers)))

    def drop(self, peer):
        self.peers.discard(peer)
        for request in peer.requests.values():
            if not request.done():
                request.set_result(Reply(False))
        peer.requests.clear()

    async def listen(self, ws):
        await ws.accept()
        peer = Peer(ws)
        self.peers.add(peer)
        try:
            await peer.send(self.watch_message())
            while True:
                payload = await asyncio.wait_for(ws.receive_json(), timeout=55)
                if isinstance(payload, dict):
                    self.receive(peer, payload)
        except asyncio.TimeoutError:
            try:
                await ws.close(code=1001)
            except (RuntimeError, OSError, WebSocketDisconnect):
                pass
        except (WebSocketDisconnect, RuntimeError, OSError, ValueError):
            pass
        finally:
            self.drop(peer)

    def receive(self, peer, data):
        kind = data.get("type")
        if kind == "result":
            request_id = data.get("requestId")
            request = peer.requests.get(request_id) if isinstance(request_id, str) else None
            if request and not request.done():
                request.set_result(Reply.decode(data))
            return
        if data.get("revision") != self.revision:
            return
        tab_id = data.get("tabId")
        if type(tab_id) is not int or tab_id < 0:
            return
        if kind == "remove":
            peer.tabs.pop(tab_id, None)
        elif kind == "tab":
            target, status, window = data.get("target"), data.get("status"), data.get("windowId")
            if (isinstance(target, str) and target in self.urls and status in TAB_STATES
                    and type(window) is int and window >= 0):
                peer.tabs[tab_id] = Tab(target, status, window, tab_title(data.get("title")),
                                        data.get("active") is True)

    def candidates(self, url):
        return sorted(
            ((peer, tab_id, tab) for peer in self.peers for tab_id, tab in peer.tabs.items()
             if tab.target == url),
            key=lambda item: (TAB_STATES.index(item[2].status), not item[2].active),
        )

    def tab(self, url):
        matches = self.candidates(url)
        return matches[0][2] if matches else None

    async def navigate(self, target, open_url=None):
        candidates = self.candidates(target)
        peer, tab_id, _ = candidates[0] if candidates else (next(iter(self.peers), None), None, None)
        if peer is None:
            return None
        identifier = str(uuid4())
        future = asyncio.get_running_loop().create_future()
        peer.requests[identifier] = future
        try:
            await peer.send({"type": "navigate", "target": target, "url": open_url or target,
                             "tabId": tab_id, "requestId": identifier})
            return await asyncio.wait_for(future, timeout=8)
        except (RuntimeError, OSError, WebSocketDisconnect):
            self.drop(peer)
            return Reply(False)
        finally:
            peer.requests.pop(identifier, None)
