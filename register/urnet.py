"""Минимальный клиент URnetwork: свежий residential-прокси на аккаунт.

Ключ: env URNET_KEY (или аргумент). Возвращает URL http://token:x@host:port.
"""
import json
import os
import time

import requests

API = "https://api.bringyour.com"


class Urnet:
    def __init__(self, key=None, country="us"):
        self.key = (key or os.environ.get("URNET_KEY", "")).strip()
        self.country = country.lower()
        self.s = requests.Session()
        self.s.headers.update({"Authorization": f"Bearer {self.key}",
                               "Content-Type": "application/json"})

    def location_id(self):
        r = self.s.get(f"{API}/network/provider-locations", timeout=40)
        r.raise_for_status()
        for loc in (r.json().get("locations") or []):
            if str(loc.get("country_code", "")).lower() == self.country:
                return loc["location_id"]
        raise RuntimeError(f"no location for {self.country}")

    def create(self, name="proxy"):
        body = {"description": name,
                "proxy_config": {"initial_device_state": {
                    "location": {"connect_location_id": {"location_id": self.location_id()}}}}}
        r = self.s.post(f"{API}/network/auth-client", json=body, timeout=60)
        r.raise_for_status()
        d = r.json() or {}
        p = d.get("proxy_config_result") or {}
        token, host = p.get("auth_token"), p.get("proxy_host")
        port = p.get("http_proxy_port") or p.get("https_proxy_port")
        if not (token and host and port):
            raise RuntimeError(f"auth-client incomplete: {list(p)}")
        rec = {"url": f"http://{token}:x@{host}:{port}", "client_id": d.get("client_id")}
        return rec

    def remove(self, client_id):
        try:
            self.s.post(f"{API}/network/remove-client", json={"client_id": client_id}, timeout=30)
        except Exception:
            pass

    def wait_exit(self, url, timeout=75):
        px = {"http": url, "https": url}
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                r = requests.get("https://api.ipify.org?format=json", proxies=px, timeout=15)
                if r.ok:
                    return (r.json() or {}).get("ip", "")
            except Exception:
                pass
            time.sleep(4)
        return ""
