"""Phase 16: run every dashboard panel query against the live stack and report errors and empty panels.

    python monitoring/grafana/check_dashboards.py [--range 6h]

Dashboard variables are replaced with "All" values ($service, $repository -> .*), $__range with --range,
$__rate_interval with 2m. A panel with "no data" is not always wrong (no overrides yet, no bad signatures),
so empty results are listed as warnings; query errors make the script exit 1.
"""

from __future__ import annotations

import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

DIR = Path(__file__).parent / "dashboards"
PROM = "http://localhost:9090/api/v1/query"
LOKI = "http://localhost:3100/loki/api/v1/query"
LOKI_RANGE = "http://localhost:3100/loki/api/v1/query_range"


def substitute(expr: str, rng: str) -> str:
    for k, v in {
        "${scan_id}": "", "$scan_id": "", "$service": ".*", "$repository": ".*", "$__range": rng,
        "$__rate_interval": "2m", "$__interval": "5m",
        "$price_in": "2", "$price_out": "8", "$daily_budget": "5", "$scan_token_budget": "150000",
    }.items():  # fmt: skip
        expr = expr.replace(k, v)
    return expr


def run(kind: str, expr: str, is_log: bool) -> tuple[str | None, int]:
    now = int(time.time())
    if kind == "prometheus":
        url = PROM + "?" + urllib.parse.urlencode({"query": expr})
    elif is_log:  # log queries cannot run as instant queries
        url = LOKI_RANGE + "?" + urllib.parse.urlencode({"query": expr, "start": f"{now - 6 * 3600}000000000",
                                                         "end": f"{now}000000000", "limit": 20})  # fmt: skip
    else:
        url = LOKI + "?" + urllib.parse.urlencode({"query": expr, "time": f"{now}000000000"})
    try:
        data = json.load(urllib.request.urlopen(url, timeout=30))  # noqa: S310 (fixed localhost URLs)
    except urllib.error.HTTPError as exc:
        return exc.read().decode()[:300], 0
    except OSError as exc:
        return str(exc), 0
    return None, len(data["data"]["result"])


def main() -> int:
    rng = sys.argv[sys.argv.index("--range") + 1] if "--range" in sys.argv else "6h"
    errors = empty = total = 0
    for f in sorted(DIR.glob("cg-*.json")):  # our dashboards; 1860 is upstream-maintained
        d = json.loads(f.read_text())
        print(f"\n== {d['title']}")
        for p in d["panels"]:
            for t in p.get("targets", []):
                kind = t.get("datasource", {}).get("type")
                if kind not in ("prometheus", "loki") or not t.get("expr"):
                    continue
                total += 1
                expr = substitute(t["expr"], rng)
                is_log = kind == "loki" and p["type"] == "logs"
                err, n = run(kind, expr, is_log)
                mark = "ERROR" if err else "empty" if n == 0 else f"{n:>3} series"
                errors += bool(err)
                empty += not err and n == 0
                print(f"  {mark:>10}  {p['title']} [{t['refId']}]" + (f"\n             {err}" if err else ""))
    print(f"\n{total} queries: {errors} errors, {empty} empty")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
