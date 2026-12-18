# ruff: noqa: E501  (query bodies read best one per line)
"""Run every ES|QL query of queries.yaml against the live Elasticsearch and report errors and row counts.

python monitoring/elk/queries/check_queries.py [--scan-id scan-xxxx] [--service orchestrator]
"""

from __future__ import annotations

import base64
import json
import sys
import urllib.error
import urllib.request
from pathlib import Path

import yaml

HERE = Path(__file__).parent
ROOT = HERE.parents[2]


def env(key: str) -> str:
    for line in (ROOT / ".env").read_text(encoding="utf-8").splitlines():
        if line.startswith(key + "="):
            return line.split("=", 1)[1].strip().strip('"')
    return ""


def esql(query: str) -> tuple[str | None, int]:
    auth = base64.b64encode(f"elastic:{env('ELASTIC_PASSWORD')}".encode()).decode()
    req = urllib.request.Request(  # noqa: S310 (local Elasticsearch)
        "http://127.0.0.1:9200/_query?format=json", data=json.dumps({"query": query}).encode(),
        headers={"Content-Type": "application/json", "Authorization": f"Basic {auth}"},
    )  # fmt: skip
    try:
        with urllib.request.urlopen(req, timeout=60) as r:  # noqa: S310
            return None, len(json.load(r)["values"])
    except urllib.error.HTTPError as exc:
        return exc.read().decode()[:300], 0


def arg(name: str, default: str) -> str:
    return sys.argv[sys.argv.index(name) + 1] if name in sys.argv else default


def main() -> int:
    scan = arg("--scan-id", "")
    if not scan:
        latest = "FROM logs-codeguardian-* | WHERE cg.scan_id IS NOT NULL | SORT @timestamp DESC | KEEP cg.scan_id | LIMIT 1"
        auth = base64.b64encode(f"elastic:{env('ELASTIC_PASSWORD')}".encode()).decode()
        req = urllib.request.Request("http://127.0.0.1:9200/_query?format=json", data=json.dumps({"query": latest}).encode(),
                                     headers={"Content-Type": "application/json", "Authorization": f"Basic {auth}"})  # fmt: skip  # noqa: S310
        with urllib.request.urlopen(req, timeout=60) as r:  # noqa: S310
            rows = json.load(r)["values"]
            scan = rows[0][0] if rows else "scan-none"
    errors = 0
    for q in yaml.safe_load((HERE / "queries.yaml").read_text(encoding="utf-8"))["queries"]:
        text = q["esql"].replace("$scan_id", scan).replace("$service", arg("--service", "orchestrator"))
        err, n = esql(text)
        errors += bool(err)
        print(
            f"  {'ERROR' if err else f'{n:>4} rows'}  {q['id']}: {q['title']}"
            + (f"\n          {err}" if err else "")
        )
    print(f"\n{errors} errors (scan_id used: {scan})")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
