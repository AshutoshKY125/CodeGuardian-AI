"""Phase 16: create (or update) the read-only Grafana user for managers and trainers.

Grafana provisions datasources and dashboards from files, but not users, so this small script does it
through the admin API. It is idempotent: run it after every fresh Grafana volume.

    python monitoring/grafana/create_viewer.py

Reads GRAFANA_ADMIN_PASSWORD and GRAFANA_VIEWER_PASSWORD from .env (if GRAFANA_VIEWER_PASSWORD is empty,
a random one is generated and written to .env). Login: `viewer`. Role: Viewer (can open and filter
dashboards and use Explore links, cannot edit or change data sources). Prints no password.
"""

from __future__ import annotations

import base64
import json
import os
import secrets
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ENV = ROOT / ".env"
LOGIN = "viewer"


def read_env() -> dict[str, str]:
    out = {}
    for line in ENV.read_text(encoding="utf-8").splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            k, v = line.split("=", 1)
            out[k.strip()] = v.strip().strip('"')
    return out


def save_env(key: str, value: str) -> None:
    lines = ENV.read_text(encoding="utf-8").splitlines()
    lines = [ln for ln in lines if not ln.startswith(key + "=")] + [f"{key}={value}"]
    ENV.write_text("\n".join(lines) + "\n", encoding="utf-8")


def call(base: str, auth: str, method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
    req = urllib.request.Request(  # noqa: S310 (local Grafana URL)
        base + path,
        method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Authorization": "Basic " + auth, "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as r:  # noqa: S310 (local Grafana URL)
            return r.status, json.load(r)
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read() or b"{}")


def main() -> int:
    env = read_env()
    admin = env.get("GRAFANA_ADMIN_PASSWORD") or os.environ.get("GRAFANA_ADMIN_PASSWORD")
    if not admin:
        print("GRAFANA_ADMIN_PASSWORD is not set in .env")
        return 1
    pw = env.get("GRAFANA_VIEWER_PASSWORD")
    if not pw:
        pw = secrets.token_urlsafe(18)
        save_env("GRAFANA_VIEWER_PASSWORD", pw)
        print("generated GRAFANA_VIEWER_PASSWORD in .env")
    base = f"http://localhost:{env.get('GRAFANA_HOST_PORT', '3001')}"
    auth = base64.b64encode(f"admin:{admin}".encode()).decode()

    code, user = call(base, auth, "GET", f"/api/users/lookup?loginOrEmail={LOGIN}")
    if code == 404:
        code, user = call(base, auth, "POST", "/api/admin/users",
                          {"name": "CodeGuardian viewer", "login": LOGIN, "email": "viewer@localhost",
                           "password": pw})  # fmt: skip
        if code != 200:
            print("could not create user:", code, user.get("message"))
            return 1
        print("created user", LOGIN)
    else:
        call(base, auth, "PUT", f"/api/admin/users/{user['id']}/password", {"password": pw})
        print("user", LOGIN, "exists; password synced from .env")
    uid = user["id"]
    code, res = call(base, auth, "PATCH", f"/api/org/users/{uid}", {"role": "Viewer"})
    print("role Viewer:", "ok" if code == 200 else f"{code} {res.get('message')}")
    return 0 if code == 200 else 1


if __name__ == "__main__":
    sys.exit(main())
