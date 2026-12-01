#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Free DeepSeek bridge — только бесплатная модель SandBase.

  Клиент -> :12063 -> https://api.sandbase.ai/v1

Модель всегда deepseek/deepseek-v4.1-flash:free ($0). На каждый ключ
действует лимит SandBase 30 запросов/мин; шлюз считает окно сам и
переключает ключи, чтобы не ловить 429. Клиентская авторизация —
список токенов в config.json ("api_keys": ["sk-bridge-..."]).
"""
from __future__ import annotations

import asyncio
import json
import time
from collections import deque
from pathlib import Path

from aiohttp import web, ClientSession, ClientTimeout

ROOT = Path(__file__).resolve().parent
UPSTREAM = "https://api.sandbase.ai"
FREE_MODEL = "deepseek/deepseek-v4.1-flash:free"

DEFAULTS = {
    "listen": "127.0.0.1:12063",
    "keys_file": "keys.jsonl",
    "api_keys": [],
    "upstream": UPSTREAM,
    "free_model": FREE_MODEL,
    "key_rpm": 30,
    "rpm_window_s": 60,
    "max_wait_s": 5,
    "cooldown_401_s": 3600,
    "cooldown_402_s": 1800,
    "cooldown_429_s": 65,
    "cooldown_5xx_s": 20,
    "request_timeout_s": 600,
}


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def load_config():
    cfg = dict(DEFAULTS)
    p = ROOT / "config.json"
    if p.exists():
        cfg.update(json.loads(p.read_text(encoding="utf-8")))
    return cfg


class Key:
    __slots__ = ("label", "key", "events", "cooldown_until", "fails", "last_used", "cfg")

    def __init__(self, rec, cfg):
        self.label = str(rec.get("label") or rec.get("email") or "key")
        self.key = str(rec.get("key") or rec.get("api_key") or "").strip()
        self.events = deque()
        self.cooldown_until = 0.0
        self.fails = 0
        self.last_used = 0.0
        self.cfg = cfg

    def _trim(self, now):
        win = self.cfg["rpm_window_s"]
        while self.events and now - self.events[0] >= win:
            self.events.popleft()

    def used(self, now=None):
        now = now or time.time()
        self._trim(now)
        return len(self.events)

    def available(self, now=None):
        now = now or time.time()
        return (bool(self.key) and now >= self.cooldown_until
                and self.used(now) < self.cfg["key_rpm"])

    def slot_in(self, now=None):
        """Через сколько секунд освободится слот (0 — уже свободен)."""
        now = now or time.time()
        if now < self.cooldown_until:
            return self.cooldown_until - now
        self._trim(now)
        if len(self.events) < self.cfg["key_rpm"]:
            return 0.0
        return max(0.0, self.cfg["rpm_window_s"] - (now - self.events[0]))


class Pool:
    def __init__(self, cfg):
        self.cfg = cfg
        self.path = ROOT / cfg["keys_file"]
        self.keys = []
        self.mtime = 0.0
        self.reload(True)

    def reload(self, force=False):
        try:
            m = self.path.stat().st_mtime
        except OSError:
            return
        if not force and m == self.mtime:
            return
        out = []
        for line in self.path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            k = Key(rec, self.cfg)
            if k.key:
                out.append(k)
        self.keys = out
        self.mtime = m
        log(f"pool: {len(out)} keys loaded")

    def pick(self, exclude):
        self.reload()
        cands = [k for k in self.keys if k.label not in exclude and k.available()]
        if not cands:
            return None
        cands.sort(key=lambda k: (k.used(), k.last_used))
        k = cands[0]
        k.events.append(time.time())
        k.last_used = time.time()
        return k

    def wait_slot(self):
        waits = [k.slot_in() for k in self.keys if k.key]
        return min(waits) if waits else None

    def note(self, k, status):
        now = time.time()
        k.fails += 1
        if status == 401:
            k.cooldown_until = now + self.cfg["cooldown_401_s"]
        elif status == 402:
            k.cooldown_until = now + self.cfg["cooldown_402_s"]
        elif status == 429:
            k.cooldown_until = now + self.cfg["cooldown_429_s"]
        elif status >= 500 or status == 0:
            k.cooldown_until = now + self.cfg["cooldown_5xx_s"]
        else:
            return
        log(f"key {k.label}: HTTP {status} -> cooldown {int(k.cooldown_until-now)}s")

    def snapshot(self):
        now = time.time()
        return [{"label": k.label, "available": k.available(now),
                 "used_1m": k.used(now), "rpm": self.cfg["key_rpm"],
                 "cooldown_s": max(0, int(k.cooldown_until - now)), "fails": k.fails}
                for k in self.keys]


def authorized(request, cfg):
    keys = cfg.get("api_keys") or []
    if not keys:
        return True
    auth = request.headers.get("Authorization", "")
    given = auth[7:] if auth.lower().startswith("bearer ") else request.headers.get("x-api-key", "")
    return given in keys


def error(message, status, typ="bridge_error"):
    return web.json_response({"error": {"message": message, "type": typ}}, status=status)


async def chat(request: web.Request) -> web.StreamResponse:
    cfg = request.app["cfg"]
    pool: Pool = request.app["pool"]
    if not authorized(request, cfg):
        return error("invalid bridge key", 401, "auth_error")

    body = await request.read()
    try:
        payload = json.loads(body)
    except ValueError:
        return error("body must be JSON", 400, "invalid_request_error")
    payload["model"] = cfg["free_model"]
    body = json.dumps(payload).encode()

    tried = set()
    started = time.time()
    for _ in range(max(1, len(pool.keys))):
        k = pool.pick(tried)
        if not k:
            wait = pool.wait_slot()
            if wait is None:
                break
            if wait > cfg["max_wait_s"]:
                return web.json_response(
                    {"error": {"message": "all keys at rpm limit", "type": "rate_limit_error"}},
                    status=429, headers={"Retry-After": str(int(wait) + 1)})
            await asyncio.sleep(wait + 0.05)
            k = pool.pick(tried)
            if not k:
                break
        tried.add(k.label)
        headers = {"Authorization": f"Bearer {k.key}",
                   "Content-Type": "application/json",
                   "Accept": request.headers.get("Accept", "*/*")}
        lock = request.app["lock"]
        async with lock:
            await asyncio.sleep(1 / 20)  # мягкий темп, чтобы не долбить upstream
        try:
            async with request.app["session"].post(
                    cfg["upstream"] + "/v1/chat/completions", data=body, headers=headers,
                    timeout=ClientTimeout(total=cfg["request_timeout_s"])) as up:
                status = up.status
                if status >= 400:
                    err = await up.read()
                    if status in (401, 402, 429) or status >= 500:
                        pool.note(k, status)
                        continue
                    return web.Response(status=status, body=err,
                                        content_type=up.headers.get("Content-Type", "application/json"))
                resp = web.StreamResponse(status=status)
                resp.headers["Content-Type"] = up.headers.get("Content-Type", "application/json")
                resp.headers["Cache-Control"] = "no-cache"
                resp.headers["X-Bridge-Key"] = k.label
                await resp.prepare(request)
                async for chunk in up.content.iter_any():
                    await resp.write(chunk)
                await resp.write_eof()
                log(f"/chat key={k.label} {int((time.time()-started)*1000)}ms")
                return resp
        except asyncio.TimeoutError:
            pool.note(k, 0)
        except Exception as exc:  # noqa: BLE001
            pool.note(k, 0)
            log("upstream:", type(exc).__name__)

    return error("no available keys", 503)


async def models(request):
    cfg = request.app["cfg"]
    if not authorized(request, cfg):
        return error("invalid bridge key", 401, "auth_error")
    return web.json_response({"object": "list", "data": [
        {"id": cfg["free_model"], "object": "model", "owned_by": "deepseek"},
        {"id": "deepseek/deepseek-v4.1-flash", "object": "model", "owned_by": "deepseek"},
    ]})


async def health(request):
    pool: Pool = request.app["pool"]
    now = time.time()
    return web.json_response({"ok": True, "model": request.app["cfg"]["free_model"],
                              "keys": len(pool.keys),
                              "available": sum(1 for k in pool.keys if k.available(now)),
                              "rpm_per_key": request.app["cfg"]["key_rpm"]})


async def pool_view(request):
    if not authorized(request, request.app["cfg"]):
        return error("invalid bridge key", 401, "auth_error")
    return web.json_response({"keys": request.app["pool"].snapshot()})


async def root(request):
    return web.json_response({"service": "deepseek-free-bridge",
                              "model": request.app["cfg"]["free_model"],
                              "base": "/v1"})


async def on_startup(app):
    app["session"] = ClientSession()
    app["lock"] = asyncio.Lock()


async def on_cleanup(app):
    await app["session"].close()


async def main():
    cfg = load_config()
    app = web.Application(client_max_size=64 * 1024 * 1024)
    app["cfg"] = cfg
    app["pool"] = Pool(cfg)
    app.on_startup.append(on_startup)
    app.on_cleanup.append(on_cleanup)
    app.router.add_get("/", root)
    app.router.add_get("/health", health)
    app.router.add_get("/pool", pool_view)
    app.router.add_get("/v1/models", models)
    app.router.add_post("/v1/chat/completions", chat)

    host, _, port = cfg["listen"].rpartition(":")
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, host or "127.0.0.1", int(port))
    await site.start()
    log(f"listening on {cfg['listen']} model={cfg['free_model']}")
    await asyncio.Event().wait()


if __name__ == "__main__":
    asyncio.run(main())
