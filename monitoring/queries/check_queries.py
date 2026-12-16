"""Run every query in queries.yaml against the local Prometheus and Loki and report the results.

Usage:  python monitoring/queries/check_queries.py [--scan-id scan-xxxx] [--container orchestrator]
Exit code 1 if any query is rejected (syntax error, unknown function). An empty result is reported
but is not an error: it can just mean the event has not happened yet.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
URLS = {"prometheus": "http://localhost:9090", "loki": "http://localhost:3100"}


def run(ds: str, expr: str) -> tuple[bool, str]:
    now = int(time.time())
    if ds == "prometheus":
        url = f"{URLS[ds]}/api/v1/query?" + urllib.parse.urlencode({"query": expr})
    else:  # Loki: range query over the last 24 h covers both log and metric queries
        params = {"query": expr, "start": f"{now - 86400}000000000", "end": f"{now}000000000", "limit": 50}
        url = f"{URLS[ds]}/loki/api/v1/query_range?" + urllib.parse.urlencode(params)
    try:
        with urllib.request.urlopen(url, timeout=30) as r:  # noqa: S310 - fixed localhost URLs
            body = json.load(r)
    except urllib.error.HTTPError as e:
        return False, e.read().decode()[:200]
    except OSError as e:
        return False, f"unreachable: {e}"
    result = body.get("data", {}).get("result", [])
    rows = sum(len(s.get("values", [])) for s in result) if ds == "loki" else len(result)
    return body.get("status") == "success", f"{len(result)} series, {rows} rows"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--scan-id", default="scan-000000000000")
    ap.add_argument("--container", default="orchestrator")
    a = ap.parse_args()
    pack = yaml.safe_load((HERE / "queries.yaml").read_text(encoding="utf-8"))
    ok_all = True
    for q in pack["queries"]:
        for expr in filter(None, [q["expr"], q.get("extra")]):
            expr = expr.strip().replace("$scan_id", a.scan_id).replace("$container", a.container)
            ok, info = run(q["datasource"], expr)
            ok_all &= ok
            print(f"  {'PASS' if ok else 'FAIL'}  {q['id']:28} {q['datasource']:10} {info}")
    return 0 if ok_all else 1


if __name__ == "__main__":
    sys.exit(main())
