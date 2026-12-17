# ruff: noqa: E501, S310, S603, S607, S112  (local drill tool: fixed localhost URLs and docker compose)
"""Fault-injection drill (spec 7.11, Phase 17): inject a fault, generate traffic, measure time to detect.

    python monitoring/drills/run_drill.py            # all 4 scenarios (about 20 minutes)
    python monitoring/drills/run_drill.py 1          # only scenario 1 (stop analysis-mcp), good for a live demo

Scenarios: 1 stop analysis-mcp + 3 PR scans · 2 wrong Azure OpenAI deployment in validator-agent + 2 scans ·
3 ten webhooks with a forged signature · 4 per-scan time budget 20 s + 4 scans. Each waits for the expected
alerts at the alert-sink contact point (GET http://localhost:9096/alerts), then recovers the system.
PR scans post check runs and reviews to the sandbox PR #1, as the gate always does.
Results: monitoring/drills/last_results.json. Report of the first run: 2026-12-16-drill.md."""

import json
import subprocess
import sys
import time
import urllib.request
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path

ROOT = str(Path(__file__).resolve().parents[2])
OVR = Path(__file__).resolve().parent / "overrides"
H = {"X-User": "AshutoshKY125", "Content-Type": "application/json"}
REPO = "AshutoshKY125/codeguardian-sandbox"
URL = "https://github.com/" + REPO
FULL = {"repo": REPO, "repo_url": URL, "mode": "full"}
PR1 = {
    "repo": REPO,
    "repo_url": URL,
    "mode": "pr",
    "pr_number": 1,
    "ref": "feature/report-export",
    "head_sha": "bad1f58d7b81ef1f1383adb91619fb717ed9ee9a",
    "changed_files": ["app/export.py"],
}
RESULTS = []


def now():
    return datetime.now(UTC)


def say(*a):
    print(now().strftime("%H:%M:%S"), *a, flush=True)


def http(url, data=None, headers=H, timeout=180):
    req = urllib.request.Request(
        url, data=json.dumps(data).encode() if data is not None else None, headers=headers
    )
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def compose(*args):
    r = subprocess.run(["docker", "compose", *args], cwd=ROOT, capture_output=True, text=True)
    say("docker compose", " ".join(args), "->", r.returncode)


def scan(body):
    try:
        sid = http("http://localhost:8080/scans", body)["scan_id"]
    except Exception as e:
        say("scan start failed", repr(e))
        return
    t0 = time.time()
    while time.time() - t0 < 600:
        time.sleep(4)
        try:
            st = http(f"http://localhost:8080/scans/{sid}")
        except Exception:
            continue
        if st.get("status") not in ("running", None):
            d = st.get("decision") or {}
            say(
                f"  {body['mode']} {sid} {st['status']} {d.get('decision', '')} {(d.get('reason') or '')[:90]}"
            )
            return


def scans(bodies, workers=2):
    with ThreadPoolExecutor(workers) as ex:
        list(ex.map(scan, bodies))


def wait_alerts(t0, expected, timeout=540):
    """Wait for a firing notification of each expected alert received after t0."""
    got = {}
    end = time.time() + timeout
    while time.time() < end and len(got) < len(expected):
        for a in http("http://localhost:9096/alerts", headers={}):
            if a["status"] != "firing" or a["alertname"] not in expected or a["alertname"] in got:
                continue
            rec = datetime.fromisoformat(a["received"].replace("Z", "+00:00"))
            if rec >= t0:
                got[a["alertname"]] = (rec, a)
                say(
                    f"  ALERT {a['alertname']} ({a.get('severity')}) after {(rec - t0).total_seconds():.0f}s: {a.get('summary', '')[:110]}"
                )
        time.sleep(5)
    return got


def wait_ready(port, timeout=180):
    end = time.time() + timeout
    while time.time() < end:
        try:
            urllib.request.urlopen(f"http://localhost:{port}/ready", timeout=20)
            return True
        except Exception:
            time.sleep(5)
    return False


def scenario(n, name, expected, inject, traffic, recover, ready_port):
    say(f"=== Scenario {n}: {name}")
    t0 = now()
    inject()
    traffic()
    got = wait_alerts(t0, expected)
    t_rec = now()
    recover()
    ok = wait_ready(ready_port) if ready_port else True
    t_ok = now()
    res = {
        "n": n,
        "name": name,
        "injected": t0.isoformat(),
        "recovered_at": t_ok.isoformat(),
        "ready_after": ok,
        "recovery_s": round((t_ok - t_rec).total_seconds()),
        "alerts": {
            k: {
                "detect_s": round((v[0] - t0).total_seconds()),
                "severity": v[1].get("severity"),
                "summary": v[1].get("summary"),
            }
            for k, v in got.items()
        },
        "missing": [e for e in expected if e not in got],
    }
    RESULTS.append(res)
    say(f"  missing: {res['missing']}  recovery {res['recovery_s']}s ready={ok}")


def forged_webhooks(k=10):
    for i in range(k):
        body = json.dumps({"action": "opened", "number": 1}).encode()
        req = urllib.request.Request(
            "http://localhost:8080/webhooks/github",
            data=body,
            headers={
                "Content-Type": "application/json",
                "X-GitHub-Event": "pull_request",
                "X-GitHub-Delivery": str(uuid.uuid4()),
                "X-Hub-Signature-256": "sha256=" + "0" * 64,
            },
        )
        try:
            urllib.request.urlopen(req, timeout=10)
        except urllib.error.HTTPError as e:
            if i == 0:
                say(f"  forged webhook -> {e.code}")


which = sys.argv[1:] or ["1", "2", "3", "4"]
if "1" in which:
    scenario(
        1,
        "Stop analysis-mcp",
        ["Service down", "Container instability", "Gate fail-closed spike"],
        lambda: compose("stop", "analysis-mcp"),
        lambda: scans([PR1, PR1, PR1]),
        lambda: compose("start", "analysis-mcp"),
        8102,
    )
if "2" in which:
    scenario(
        2,
        "Wrong Azure OpenAI deployment in validator-agent",
        ["Critical error code"],
        lambda: compose(
            "-f", "docker-compose.yml", "-f", str(OVR / "wrong-deployment.yml"), "up", "-d", "validator-agent"
        ),
        lambda: (wait_ready(8080), scans([FULL, FULL])),
        lambda: compose("up", "-d", "validator-agent"),
        None,
    )
if "3" in which:
    scenario(
        3,
        "10 webhooks with a wrong signature",
        ["Webhook anomaly"],
        lambda: None,
        forged_webhooks,
        lambda: None,
        None,
    )
if "4" in which:
    scenario(
        4,
        "Per-scan time budget lowered to 20 s",
        ["Scans failing", "Critical error code"],
        lambda: compose(
            "-f", "docker-compose.yml", "-f", str(OVR / "short-timeout.yml"), "up", "-d", "orchestrator"
        ),
        lambda: (wait_ready(8080), scans([FULL] * 4)),
        lambda: compose("up", "-d", "orchestrator"),
        8080,
    )
json.dump(RESULTS, open(Path(__file__).with_name("last_results.json"), "w"), indent=2, default=str)
say("drill done")
