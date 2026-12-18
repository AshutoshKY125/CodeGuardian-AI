# ruff: noqa: E501  (URLs read best on one line)
"""ELK stack: capture PNG screenshots of the 7 Kibana dashboards as the read-only viewer.

    pip install -r requirements-dev.txt                       # playwright (uses the installed Chrome)
    python monitoring/elk/kibana/screenshot_dashboards.py [--from now-24h] [--kibana http://127.0.0.1:5601]

Writes docs/dashboards/kibana/<dashboard>.png. Password: KIBANA_VIEWER_PASSWORD in .env (never printed).
"""

from __future__ import annotations

import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[3]
UIDS = ["cg-platform", "cg-agents", "cg-llm", "cg-gate", "cg-errors", "cg-slo", "cg-host"]


def arg(name: str, default: str) -> str:
    return sys.argv[sys.argv.index(name) + 1] if name in sys.argv else default


def main() -> int:
    env = {ln.split("=", 1)[0]: ln.split("=", 1)[1].strip() for ln in (ROOT / ".env").read_text(encoding="utf-8").splitlines()
           if "=" in ln and not ln.startswith("#")}  # fmt: skip
    base, frm = arg("--kibana", "http://127.0.0.1:5601"), arg("--from", "now-24h")
    out = ROOT / "docs/dashboards/kibana"
    out.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome", headless=True)
        page = browser.new_page(viewport={"width": 1680, "height": 1300})
        login = {"providerType": "basic", "providerName": "basic", "currentURL": f"{base}/login",
                 "params": {"username": "viewer", "password": env["KIBANA_VIEWER_PASSWORD"]}}  # fmt: skip
        res = page.request.post(f"{base}/internal/security/login", data=login,
                                headers={"kbn-xsrf": "true", "Content-Type": "application/json"})  # fmt: skip
        if not res.ok:
            print("login failed:", res.status)
            return 1
        for uid in UIDS:
            page.goto(
                f"{base}/app/dashboards#/view/{uid}?_g=(time:(from:{frm},to:now))&embed=true",
                wait_until="networkidle",
            )
            page.wait_for_timeout(9000)  # TSVB panels load after the page
            height = page.evaluate(
                "document.querySelector('.dshDashboardViewport, main')?.scrollHeight || 2000"
            )
            page.set_viewport_size({"width": 1680, "height": min(int(height) + 60, 4200)})
            page.wait_for_timeout(4000)
            page.screenshot(path=str(out / f"{uid}.png"), full_page=True)
            page.set_viewport_size({"width": 1680, "height": 1300})
            print("saved", (out / f"{uid}.png").relative_to(ROOT))
        browser.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
