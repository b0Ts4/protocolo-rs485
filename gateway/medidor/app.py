"""Laco de leitura do medidor + servidor web (pagina, API e WebSocket)."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from collections import deque
from typing import Dict, Optional, Set

from aiohttp import WSMsgType, web

from . import config as config_mod
from .bus import ModbusBus, SimulatedBus
from .t161 import read_snapshot
from .uplink import ChargerUplink

log = logging.getLogger("medidor")
STATIC = os.path.join(os.path.dirname(__file__), "static")


def total_kw(snapshot: Dict, meter_cfg: Dict) -> float:
    value = snapshot["activePower"]["total"]
    if meter_cfg["power_unit"] == "W":
        value /= 1000
    return -value if meter_cfg["invert_sign"] else value


class Gateway:
    def __init__(self, config_path: str):
        self.config_path = config_path
        self.cfg = config_mod.load(config_path)
        self.bus = self._make_bus()
        self.uplink = ChargerUplink()
        self.history: deque = deque(maxlen=self.cfg["history_size"])
        self.latest: Optional[Dict] = None
        self.last_read_error: Optional[str] = None
        self.consecutive_failures = 0
        self.clients: Set[web.WebSocketResponse] = set()
        self._wake = asyncio.Event()

    def _make_bus(self):
        if self.cfg["meter"]["simulate"]:
            return SimulatedBus()
        return ModbusBus(self.cfg["serial"])

    # ------------------------------------------------------------------ leitura
    async def poll_once(self) -> None:
        meter = self.cfg["meter"]
        now = time.time()
        try:
            snap = await read_snapshot(self.bus, int(meter["address"]))
        except Exception as e:
            self.consecutive_failures += 1
            self.last_read_error = f"{type(e).__name__}: {e}"
            if self.consecutive_failures in (1, 10) or self.consecutive_failures % 60 == 0:
                log.warning("leitura falhou (%d seguidas): %s", self.consecutive_failures, self.last_read_error)
            await self.broadcast({"type": "error", "at": now, "error": self.last_read_error})
            return

        self.consecutive_failures = 0
        self.last_read_error = None
        kw = total_kw(snap, meter)
        sent = None
        if self.cfg["charger"]["enabled"]:
            sent = await self.uplink.send_grid_kw(self.cfg["charger"], kw)
        point = {"at": now, "totalKw": kw, "sent": sent}
        self.latest = {**point, "snapshot": snap}
        self.history.append(point)
        await self.broadcast({"type": "reading", **self.latest, "uplink": self.uplink.status()})

    async def run(self) -> None:
        while True:
            started = time.monotonic()
            await self.poll_once()
            wait = max(0.0, float(self.cfg["meter"]["poll_interval_s"]) - (time.monotonic() - started))
            try:
                await asyncio.wait_for(self._wake.wait(), timeout=wait)
            except asyncio.TimeoutError:
                pass
            self._wake.clear()

    # ------------------------------------------------------------------ config
    def apply_config(self, patch: Dict) -> Dict:
        new_cfg = config_mod.update(self.cfg, patch)
        bus_changed = new_cfg["serial"] != self.cfg["serial"] or new_cfg["meter"]["simulate"] != self.cfg["meter"]["simulate"]
        config_mod.save(self.config_path, new_cfg)
        self.cfg = new_cfg
        if bus_changed:
            self.bus.close()
            self.bus = self._make_bus()
        if self.history.maxlen != new_cfg["history_size"]:
            self.history = deque(self.history, maxlen=new_cfg["history_size"])
        self._wake.set()  # le de novo ja com a configuracao nova
        return new_cfg

    # ------------------------------------------------------------------ web
    def status(self) -> Dict:
        return {
            "latest": self.latest,
            "readError": self.last_read_error,
            "consecutiveFailures": self.consecutive_failures,
            "uplink": self.uplink.status(),
            "chargerEnabled": self.cfg["charger"]["enabled"],
            "simulate": self.cfg["meter"]["simulate"],
        }

    async def broadcast(self, msg: Dict) -> None:
        if not self.clients:
            return
        data = json.dumps(msg)
        for ws in list(self.clients):
            try:
                await ws.send_str(data)
            except Exception:
                self.clients.discard(ws)

    def make_app(self) -> web.Application:
        app = web.Application()
        app.router.add_get("/", self.handle_index)
        app.router.add_get("/api/status", self.handle_status)
        app.router.add_get("/api/history", self.handle_history)
        app.router.add_get("/api/config", self.handle_get_config)
        app.router.add_post("/api/config", self.handle_post_config)
        app.router.add_get("/ws", self.handle_ws)
        return app

    async def handle_index(self, request: web.Request) -> web.StreamResponse:
        return web.FileResponse(os.path.join(STATIC, "index.html"))

    async def handle_status(self, request: web.Request) -> web.Response:
        return web.json_response(self.status())

    async def handle_history(self, request: web.Request) -> web.Response:
        return web.json_response(list(self.history))

    async def handle_get_config(self, request: web.Request) -> web.Response:
        return web.json_response(self.cfg)

    async def handle_post_config(self, request: web.Request) -> web.Response:
        try:
            patch = await request.json()
            if not isinstance(patch, dict):
                raise ValueError("envie um objeto JSON")
            cfg = self.apply_config(patch)
        except (ValueError, KeyError, TypeError) as e:
            return web.json_response({"error": str(e)}, status=400)
        return web.json_response(cfg)

    async def handle_ws(self, request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse(heartbeat=30)
        await ws.prepare(request)
        self.clients.add(ws)
        try:
            await ws.send_str(json.dumps({"type": "status", **self.status()}))
            async for msg in ws:
                if msg.type == WSMsgType.ERROR:
                    break
        finally:
            self.clients.discard(ws)
        return ws

    async def close(self) -> None:
        self.bus.close()
        await self.uplink.close()


async def serve(config_path: str) -> None:
    gw = Gateway(config_path)
    app = gw.make_app()
    runner = web.AppRunner(app)
    await runner.setup()
    http = gw.cfg["http"]
    await web.TCPSite(runner, http["host"], http["port"]).start()
    log.info("pagina em http://%s:%s", http["host"], http["port"])
    try:
        await gw.run()
    finally:
        await gw.close()
        await runner.cleanup()
