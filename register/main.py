#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""SandBase: регистрация через GitHub + создание API-ключа.

Схема: Camoufox открывает /login, Cloudflare Turnstile (interaction-only)
проходит сам и выдаёт qualification-cookie. Дальше OAuth делается по HTTP:
GitHub-логин (пароль + TOTP), consent authorize=1, sandbase отдаёт JWT,
по нему создаётся ключ POST /default/v1/keys.

Запуск:
    python3 main.py                # все аккаунты из gitaccs.txt
    START=5 COUNT=10 python3 main.py
    URNET_KEY=urn_... python3 main.py   # свежий прокси на аккаунт
    PROXY=http://user:pass@host:port python3 main.py  # один прокси на всех
"""
import base64
import hashlib
import hmac
import html
import json
import os
import re
import struct
import time
from pathlib import Path

import requests
from camoufox.sync_api import Camoufox

ROOT = Path(__file__).resolve().parent
ACCS_FILE = Path(os.environ.get("GH_ACCS", ROOT / "gitaccs.txt"))
OUT = Path(os.environ.get("OUT_FILE", ROOT / "data" / "accounts.jsonl"))
START = int(os.environ.get("START", "0"))
COUNT = int(os.environ.get("COUNT", "999"))
UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36")

APP = "https://www.sandbase.ai"
API = "https://api.sandbase.ai"


def log(*a):
    print(*a, flush=True)


def totp_now(secret, period=30, digits=6):
    s = secret.strip().upper().replace(" ", "")
    k = base64.b32decode(s + "=" * ((8 - len(s) % 8) % 8))
    c = int(time.time() // period)
    h = hmac.new(k, struct.pack(">Q", c), hashlib.sha1).digest()
    o = h[-1] & 0x0F
    return str((struct.unpack(">I", h[o:o + 4])[0] & 0x7FFFFFFF) % (10 ** digits)).zfill(digits)


def tok_from(t):
    m = re.search(r'name="authenticity_token"[^>]*value="([^"]+)"', t)
    if not m:
        m = re.search(r'value="([^"]+)"[^>]*name="authenticity_token"', t)
    return html.unescape(m.group(1)) if m else None


def turnstile_cookies():
    """Открывает /login в Camoufox и ждёт qualification-cookie."""
    with Camoufox(headless=False, humanize=True, locale="en-US") as br:
        ctx = br.new_context(viewport={"width": 1180, "height": 860})
        pg = ctx.new_page()
        pg.goto(f"{APP}/login", wait_until="domcontentloaded", timeout=90000)
        pg.wait_for_timeout(2500)
        t0 = time.time()
        while time.time() - t0 < 90:
            ck = {c["name"]: c["value"] for c in ctx.cookies()}
            if ck.get("sandbase_turnstile_qualification"):
                return ck
            pg.wait_for_timeout(1500)
    return {}


def oauth_http(email, pwd, totp, cookies, proxy=None):
    px = {"http": proxy, "https": proxy} if proxy else None
    s = requests.Session()
    s.headers.update({"User-Agent": UA, "Accept-Language": "en-US,en;q=0.9"})
    for k, v in cookies.items():
        if k.startswith(("__Host-", "__Secure-")):
            continue
        s.cookies.set(k, v, domain=".sandbase.ai")

    r = s.get(f"{APP}/service/auth/github?state=%2Fconsole%2Fkeys",
              allow_redirects=False, timeout=60, proxies=px)
    if r.status_code not in (301, 302, 303, 307):
        log("  auth start:", r.status_code, r.text[:120])
        return None
    auth_url = r.headers["location"]

    r = s.get(auth_url, allow_redirects=True, timeout=60, proxies=px)
    if "/login" in r.url and "client_id=" in r.url and "login_field" in r.text:
        r = s.post("https://github.com/session", data={
            "commit": "Sign in", "authenticity_token": tok_from(r.text),
            "login": email, "password": pwd,
            "webauthn-conditional": "undefined", "javascript-support": "true",
            "webauthn-support": "supported", "webauthn-iuvpaa-support": "unsupported",
            "return_to": "https://github.com/login"}, allow_redirects=True,
            timeout=60, proxies=px)
        for _ in range(4):
            if "app_totp" not in r.text and "two-factor" not in r.url:
                break
            r = s.post("https://github.com/sessions/two-factor", data={
                "authenticity_token": tok_from(r.text), "app_otp": totp_now(totp)},
                allow_redirects=True, timeout=60, proxies=px)

    r = s.get(auth_url, allow_redirects=True, timeout=60, proxies=px)
    if "/login/oauth/authorize" in r.url:
        fm = re.search(r'(<form[^>]+action="/login/oauth/authorize"[^>]*>.*?</form>)', r.text, re.S)
        if not fm:
            log("  consent form not found")
            return None
        data = {}
        for im in re.finditer(r"<input[^>]+>", fm.group(1)):
            tag = im.group(0)
            nm = re.search(r'name="([^"]+)"', tag)
            if not nm:
                continue
            vm = re.search(r'value="([^"]*)"', tag)
            data[nm.group(1)] = html.unescape(vm.group(1)) if vm else ""
        data["authorize"] = "1"
        r = s.post("https://github.com/login/oauth/authorize", data=data,
                   allow_redirects=True, timeout=60, proxies=px)
    m = re.search(r"[?&]token=([^&]+)", r.url)
    return m.group(1) if m else None


def make_key(token, name="default", proxy=None):
    px = {"http": proxy, "https": proxy} if proxy else None
    r = requests.post(f"{APP}/default/v1/keys", headers={
        "Authorization": "Bearer " + token, "Content-Type": "application/json"},
        json={"name": name}, timeout=60, proxies=px)
    if r.status_code not in (200, 201):
        log("  key:", r.status_code, r.text[:160])
        return None
    return (r.json().get("data") or {}).get("key")


def check(key):
    h = {"Authorization": "Bearer " + key, "User-Agent": UA}
    r = requests.get(f"{API}/v1/models", headers=h, timeout=40)
    n = len(r.json().get("data", [])) if r.ok else 0
    r2 = requests.post(f"{API}/v1/chat/completions", headers={**h, "Content-Type": "application/json"},
                       json={"model": "deepseek/deepseek-v4.1-flash",
                             "messages": [{"role": "user", "content": "hi"}],
                             "max_tokens": 2}, timeout=40)
    return r.status_code, n, r2.status_code


def load_done():
    out = set()
    if OUT.exists():
        for line in OUT.read_text(encoding="utf-8").splitlines():
            try:
                out.add(json.loads(line)["email"])
            except Exception:
                pass
    return out


def next_proxy(i, urnet):
    if os.environ.get("PROXY"):
        return os.environ["PROXY"], None
    if urnet:
        rec = urnet.create(f"sb-{i}")
        ip = urnet.wait_exit(rec["url"])
        log("  proxy exit:", ip or "?")
        return rec["url"], rec["client_id"]
    return None, None


def main():
    accs = [l.strip() for l in ACCS_FILE.read_text(encoding="utf-8").splitlines() if l.strip() and not l.startswith("#")]
    OUT.parent.mkdir(parents=True, exist_ok=True)
    done = load_done()
    urnet = None
    if os.environ.get("URNET_KEY") and not os.environ.get("PROXY"):
        from urnet import Urnet
        urnet = Urnet()

    for i, line in enumerate(accs):
        if i < START or i >= START + COUNT:
            continue
        email, pwd, totp = line.split(":")[:3]
        if email in done:
            log(f"[{i}] {email} — уже есть")
            continue
        log(f"\n=== [{i}] {email}")
        client_id = None
        try:
            ck = turnstile_cookies()
            log("  turnstile:", bool(ck.get("sandbase_turnstile_qualification")))
            if not ck:
                continue
            proxy, client_id = next_proxy(i, urnet)
            tok = oauth_http(email, pwd, totp, ck, proxy=proxy)
            if not tok:
                log("  SKIP: no token")
                continue
            key = make_key(tok, proxy=proxy)
            if not key:
                log("  SKIP: no key")
                continue
            st, n, chat = check(key)
            log(f"  KEY {key[:16]}… models={st}/{n} chat={chat}")
            rec = {"email": email, "key": key, "base": f"{API}/v1",
                   "models_status": st, "models_count": n, "chat_status": chat}
            # с кредитом -> рабочий пул, без кредита -> архив (никуда не идёт)
            dst = OUT if chat == 200 else OUT.parent / "archive.jsonl"
            with open(dst, "a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            os.chmod(dst, 0o600)
        except Exception as exc:  # noqa: BLE001
            log("  ERROR:", type(exc).__name__, str(exc)[:160])
        finally:
            if urnet and client_id:
                urnet.remove(client_id)

    log("done")


if __name__ == "__main__":
    main()
