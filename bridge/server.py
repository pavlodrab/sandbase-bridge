#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""SandBase API bridge — OpenAI-совместимый шлюз с пулом ключей.

  Клиент -> :12062 -> https://api.sandbase.ai

Пул в keys.jsonl. Шлюз подставляет ключ, ротирует его на 401/402/429,
уводит в кулдаун и стримит SSE без буферизации.
"""
from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path

from aiohttp import web, ClientSession, ClientTimeout

ROOT = Path(__file__).resolve().parent
UPSTREAM = "https://api.sandbase.ai"

DEFAULTS = {
    "listen": "127.0.0.1:12062",
    "keys_file": "keys.jsonl",
    "api_key": "",
    "upstream": UPSTREAM,
    "cooldown_401_s": 3600,
    "cooldown_402_s": 1800,
    "cooldown_429_s": 60,
    "cooldown_5xx_s": 20,
    "request_timeout_s": 600,
    "retries": 4,
    "model_map": {"deepseek/deepseek-v4.1-flash": "deepseek/deepseek-v4.1-flash:free"},
}

HOP = {"connection", "keep-alive", "transfer-encoding", "te", "trailer",
       "upgrade", "proxy-authenticate", "proxy-authorization", "host",
       "content-length", "accept-encoding"}


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def load_config():
    cfg = dict(DEFAULTS)
    p = ROOT / "config.json"
    if p.exists():
        cfg.update(json.loads(p.read_text(encoding="utf-8")))
    return cfg


class Key:
    __slots__ = ("label", "key", "cooldown_until", "fails", "last_used")

    def __init__(self, rec):
        self.label = str(rec.get("label") or rec.get("email") or "key")
        self.key = str(rec.get("key") or rec.get("api_key") or "").strip()
        self.cooldown_until = 0.0
        self.fails = 0
        self.last_used = 0.0

    def available(self):
        return bool(self.key) and time.time() >= self.cooldown_until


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
            k = Key(rec)
            if k.key:
                out.append(k)
        self.keys = out
        self.mtime = m
        log(f"pool: {len(out)} keys loaded")

    def pick(self, exclude):
        self.reload()
        cands = [k for k in self.keys if k.available() and k.label not in exclude]
        if not cands:
            return None
        cands.sort(key=lambda k: (k.last_used, k.fails))
        k = cands[0]
        k.last_used = time.time()
        return k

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
        return [{"label": k.label, "available": k.available(),
                 "cooldown_s": max(0, int(k.cooldown_until - now)), "fails": k.fails}
                for k in self.keys]


async def proxy(request: web.Request) -> web.StreamResponse:
    cfg = request.app["cfg"]
    pool: Pool = request.app["pool"]
    path = request.path
    if not path.startswith("/v1/"):
        return web.json_response({"error": {"message": "not found", "type": "bridge_error"}}, status=404)

    if cfg.get("api_key"):
        auth = request.headers.get("Authorization", "")
        given = auth[7:] if auth.lower().startswith("bearer ") else request.headers.get("x-api-key", "")
        if given != cfg["api_key"]:
            return web.json_response({"error": {"message": "invalid bridge key", "type": "auth_error"}}, status=401)

    body = await request.read() if request.method in ("POST", "PUT", "PATCH") else None
    if body and "json" in (request.headers.get("Content-Type") or ""):
        try:
            j = json.loads(body)
            model = j.get("model")
            mapped = cfg.get("model_map", {}).get(model)
            if mapped:
                j["model"] = mapped
                body = json.dumps(j).encode()
        except Exception:
            pass
    tried = set()
    last_status, last_body = 502, b'{"error":{"message":"no upstream attempt","type":"bridge_error"}}'
    started = time.time()
    tries = min(int(cfg["retries"]), max(1, len(pool.keys)))

    for _ in range(tries):
        k = pool.pick(tried)
        if not k:
            break
        tried.add(k.label)
        headers = {"Authorization": f"Bearer {k.key}"}
        for h in ("Content-Type", "Accept", "anthropic-version"):
            if request.headers.get(h):
                headers[h] = request.headers[h]
        if "Content-Type" not in headers and body is not None:
            headers["Content-Type"] = "application/json"

        session: ClientSession = request.app["session"]
        try:
            async with session.request(request.method, cfg["upstream"] + path,
                                       params=request.query, data=body, headers=headers,
                                       timeout=ClientTimeout(total=cfg["request_timeout_s"])) as up:
                status = up.status
                if status >= 400:
                    err = await up.read()
                    if status in (401, 402, 403, 429) or status >= 500:
                        pool.note(k, status)
                        last_status, last_body = status, err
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
                log(f"{path} -> {status} key={k.label} {int((time.time()-started)*1000)}ms")
                return resp
        except asyncio.TimeoutError:
            pool.note(k, 0)
            last_status, last_body = 504, b'{"error":{"message":"upstream timeout","type":"bridge_error"}}'
        except Exception as exc:  # noqa: BLE001
            pool.note(k, 0)
            last_status = 502
            last_body = json.dumps({"error": {"message": f"upstream error: {type(exc).__name__}",
                                              "type": "bridge_error"}}).encode()
        log(f"{path} key={k.label} failed, next")

    log(f"{path} -> {last_status} (all keys failed)")
    return web.Response(status=last_status, body=last_body, content_type="application/json")


async def health(request):
    pool = request.app["pool"]
    return web.json_response({"ok": True, "keys": len(pool.keys),
                              "available": sum(1 for k in pool.keys if k.available())})


async def pool_view(request):
    return web.json_response({"keys": request.app["pool"].snapshot()})


async def root(request):
    return web.json_response({"service": "sandbase2api", "base": "/v1",
                              "endpoints": ["/v1/models", "/v1/chat/completions"]})


async def on_startup(app):
    app["session"] = ClientSession()


async def on_cleanup(app):
    await app["session"].close()


async def main():
    cfg = load_config()
    app = web.Application(client_max_size=256 * 1024 * 1024)
    app["cfg"] = cfg
    app["pool"] = Pool(cfg)
    app.on_startup.append(on_startup)
    app.on_cleanup.append(on_cleanup)
    app.router.add_get("/", root)
    app.router.add_get("/health", health)
    app.router.add_get("/pool", pool_view)
    app.router.add_route("*", "/v1/{tail:.*}", proxy)

    host, _, port = cfg["listen"].rpartition(":")
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, host or "127.0.0.1", int(port))
    await site.start()
    log(f"listening on {cfg['listen']}")
    await asyncio.Event().wait()


if __name__ == "__main__":
    asyncio.run(main())
