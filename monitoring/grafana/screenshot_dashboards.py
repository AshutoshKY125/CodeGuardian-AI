"""Phase 16: capture PNG screenshots of the five dashboards (for the report and the demo slides).

    pip install -r requirements-dev.txt          # playwright; uses the Chrome already installed
    python monitoring/grafana/screenshot_dashboards.py [--from now-3h] [--out docs/dashboards]

Logs in as the read-only `viewer` user (password from GRAFANA_VIEWER_PASSWORD in .env, never printed),
so the screenshots show exactly what a manager sees.
"""

from __future__ import annotations

import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[2]
UIDS = ["cg-platform", "cg-agents", "cg-llm", "cg-gate", "cg-errors", "cg-slo"]


def env(key: str, default: str = "") -> str:
    for line in (ROOT / ".env").read_text(encoding="utf-8").splitlines():
        if line.startswith(key + "="):
            return line.split("=", 1)[1].strip().strip('"')
    return default


def arg(name: str, default: str) -> str:
    return sys.argv[sys.argv.index(name) + 1] if name in sys.argv else default


def main() -> int:
    base = f"http://localhost:{env('GRAFANA_HOST_PORT', '3001')}"
    out = ROOT / arg("--out", "docs/dashboards")
    out.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome", headless=True)
        page = browser.new_page(viewport={"width": 1680, "height": 1050}, device_scale_factor=1)
        login = {"user": "viewer", "password": env("GRAFANA_VIEWER_PASSWORD")}
        res = page.request.post(f"{base}/login", data=login)
        if not res.ok:
            print("login failed:", res.status, "- run python monitoring/grafana/create_viewer.py")
            return 1
        for uid in UIDS:
            url = f"{base}/d/{uid}?orgId=1&from={arg('--from', 'now-3h')}&to=now&kiosk"
            page.goto(url, wait_until="networkidle")
            page.wait_for_timeout(4000)  # let panels finish rendering
            height = page.evaluate("document.querySelector('.react-grid-layout')?.scrollHeight || 2000")
            page.set_viewport_size({"width": 1680, "height": min(int(height) + 80, 4000)})
            page.wait_for_timeout(2500)
            path = out / f"{uid}.png"
            page.screenshot(path=str(path), full_page=True)
            page.set_viewport_size({"width": 1680, "height": 1050})
            print("saved", path.relative_to(ROOT))
        browser.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
