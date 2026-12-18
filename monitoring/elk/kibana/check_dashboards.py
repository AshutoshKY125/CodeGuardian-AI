"""ELK stack: render every Kibana dashboard panel against the live data and report errors and empty panels.

    python monitoring/elk/kibana/check_dashboards.py [--range now-24h]

For each TSVB visualization in codeguardian.ndjson it calls the endpoint Kibana itself uses to draw the panel
(/internal/metrics/vis/data) and checks for errors; it also checks that all dashboards, searches and
data views exist in Kibana. "Empty" is a warning (no overrides yet, no errors today); errors exit 1.
"""

from __future__ import annotations

import base64
import json
import sys
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).parent
ROOT = HERE.parents[2]
KIBANA = "http://127.0.0.1:5601"


def env(key: str) -> str:
    for line in (ROOT / ".env").read_text(encoding="utf-8").splitlines():
        if line.startswith(key + "="):
            return line.split("=", 1)[1].strip().strip('"')
    return ""


def call(method: str, path: str, body: dict | None = None) -> dict:
    auth = base64.b64encode(f"elastic:{env('ELASTIC_PASSWORD')}".encode()).decode()
    req = urllib.request.Request(  # noqa: S310 (local Kibana)
        KIBANA + path, method=method, data=json.dumps(body).encode() if body is not None else None,
        headers={"kbn-xsrf": "true", "Content-Type": "application/json", "Authorization": "Basic " + auth,
                 "x-elastic-internal-origin": "Kibana", "elastic-api-version": "1"},
    )  # fmt: skip
    with urllib.request.urlopen(req, timeout=90) as r:  # noqa: S310
        return json.load(r)


def main() -> int:
    rng = sys.argv[sys.argv.index("--range") + 1] if "--range" in sys.argv else "now-24h"
    objs = [
        json.loads(line) for line in (HERE / "codeguardian.ndjson").read_text(encoding="utf-8").splitlines()
    ]
    errors = empty = total = 0
    missing = []
    for o in objs:
        try:
            call("GET", f"/api/saved_objects/{o['type']}/{o['id']}")
        except urllib.error.HTTPError:
            missing.append(f"{o['type']}/{o['id']}")
    titles = {o["id"]: o["attributes"]["title"] for o in objs}
    for d in [o for o in objs if o["type"] == "dashboard"]:
        print(f"\n== {d['attributes']['title']}")
        for ref in d["references"]:
            if ref["type"] != "visualization":
                continue
            params = json.loads(next(o for o in objs if o["id"] == ref["id"])["attributes"]["visState"])[
                "params"
            ]
            if params["type"] == "markdown":
                continue
            total += 1
            body = {"timerange": {"min": rng, "max": "now", "timezone": "UTC"}, "query": [], "filters": [],
                    "panels": [params], "state": {}}  # fmt: skip
            try:
                res = call("POST", "/internal/metrics/vis/data", body).get(params["id"], {})
                err = res.get("error") or next(
                    (s.get("error") for s in res.get("series", []) if s.get("error")), None
                )
                data = [p for s in res.get("series", []) for p in s.get("data", []) if p[1] not in (None, 0)]
            except urllib.error.HTTPError as exc:
                err, data = f"HTTP {exc.code}", []
            mark = "ERROR" if err else ("empty" if not data else "ok")
            errors += bool(err)
            empty += mark == "empty"
            print(f"  {mark:>6}  {titles[ref['id']]}" + (f"\n          {str(err)[:200]}" if err else ""))
    print(
        f"\n{total} panels: {errors} errors, {empty} empty; saved objects missing in Kibana: {len(missing)}"
    )
    for m in missing:
        print("  missing", m)
    return 1 if errors or missing else 0


if __name__ == "__main__":
    sys.exit(main())
