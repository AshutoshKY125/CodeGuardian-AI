# ruff: noqa: E501, E741, S603, S607  (check definitions read best one per line; runs local docker/gh/pytest)
"""End-to-end feature check of the running system (v1.1). Re-run it on demo day.

    python -m evaluation.e2e_check                 # all checks, writes docs/e2e_report.md
    python -m evaluation.e2e_check --no-github     # skip checks that post check runs/reviews to the PRs

Exercises every feature through the real stack (Docker Compose + Azure): health and readiness, agent
cards, UI, security controls (auth, validation, webhook HMAC, dedupe, path safety, reviewer roles),
a full scan (report, memory, RAG, tracing, logs, metrics, prompt-injection event, token budget,
evaluation), the PR gate (block, approve, fail closed, GitHub check runs) and the monitoring stack
(dashboards, alerts, SLOs, probes, telemetry hygiene). Secrets come from .env and are never printed.

Each check is PASS / FAIL / SKIP with one line of evidence. Exit code 1 if anything FAILs.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import os
import subprocess
import sys
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ORCH = "http://127.0.0.1:8080"
USER = "AshutoshKY125"  # a configured reviewer (FEEDBACK_REVIEWERS)
REPO = "AshutoshKY125/codeguardian-sandbox"
REPO_URL = "https://github.com/" + REPO
SERVICES = {"orchestrator": 8080, "scanner-agent": 8201, "validator-agent": 8202, "report-agent": 8203,
            "report-validator-agent": 8204, "pr-gate-agent": 8205, "repo-mcp": 8101, "analysis-mcp": 8102,
            "github-mcp": 8103}  # fmt: skip
AGENTS = ["scanner-agent", "validator-agent", "report-agent", "report-validator-agent", "pr-gate-agent"]
RESULTS: list[tuple[str, str, str, str]] = []  # (area, feature, status, evidence)
CTX: dict = {}


# ------------------------------------------------------------------ helpers
def env(key: str) -> str:
    for line in (ROOT / ".env").read_text(encoding="utf-8").splitlines():
        if line.startswith(key + "="):
            return line.split("=", 1)[1].strip().strip('"')
    return ""


def http(method: str, url: str, body=None, headers=None, raw: bytes | None = None, timeout=120):
    h = {"Content-Type": "application/json", **(headers or {})}
    data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
    req = urllib.request.Request(url, data=data, headers=h, method=method)  # noqa: S310 (local stack)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310
            text = r.read().decode("utf-8", "replace")
            return r.status, text
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", "replace")


def jget(url, **kw):
    code, text = http("GET", url, headers={"X-User": USER, **kw.pop("headers", {})}, **kw)
    return code, (json.loads(text) if text.strip().startswith(("{", "[")) else text)


def check(area: str, feature: str):
    def deco(fn):
        def run():
            t0 = time.time()
            try:
                out = fn()
                status, evidence = ("PASS", out) if not isinstance(out, tuple) else out
            except AssertionError as exc:
                status, evidence = "FAIL", str(exc) or "assertion failed"
            except Exception as exc:
                status, evidence = "FAIL", f"{type(exc).__name__}: {exc}"[:300]
                traceback.print_exc()
            evidence = f"{evidence} ({time.time() - t0:.0f}s)"
            RESULTS.append((area, feature, status, evidence))
            print(f"[{status}] {area} · {feature}: {evidence}", flush=True)

        run.label = f"{area} {feature}"
        CHECKS.append(run)
        return fn

    return deco


CHECKS: list = []


def wait_scan(scan_id: str, limit: int = 900) -> dict:
    t0 = time.time()
    while time.time() - t0 < limit:
        code, st = jget(f"{ORCH}/scans/{scan_id}")
        if code == 200 and st.get("status") not in ("running", None):
            st["_seconds"] = round(time.time() - t0)
            return st
        time.sleep(4)
    raise AssertionError(f"{scan_id} did not finish in {limit}s")


def run_record(scan_id: str) -> dict:
    for _ in range(5):
        code, runs = jget(f"{ORCH}/api/runs?repo={REPO}")
        rec = next((r for r in runs if r.get("scan_id") == scan_id), None) if code == 200 else None
        if rec:
            return rec
        time.sleep(3)
    return {}


def loki(query: str, minutes: int = 30, limit: int = 2000) -> list[dict]:
    now = time.time()
    p = {"query": query, "start": f"{int(now - minutes * 60)}000000000", "end": f"{int(now)}000000000",
         "limit": limit, "direction": "forward"}  # fmt: skip
    _, d = jget("http://127.0.0.1:3100/loki/api/v1/query_range?" + urllib.parse.urlencode(p))
    return [json.loads(v[1]) for s in d["data"]["result"] for v in s["values"] if v[1].startswith("{")]


def prom(expr: str) -> list[dict]:
    _, d = jget("http://127.0.0.1:9090/api/v1/query?" + urllib.parse.urlencode({"query": expr}))
    return d["data"]["result"]


def grafana(path: str):
    import base64

    auth = base64.b64encode(f"admin:{env('GRAFANA_ADMIN_PASSWORD')}".encode()).decode()
    return jget(
        f"http://127.0.0.1:{env('GRAFANA_HOST_PORT') or '3001'}{path}",
        headers={"Authorization": f"Basic {auth}"},
    )


# ------------------------------------------------------------------ A. platform
@check("Platform", "Liveness /health on all 9 services")
def _():
    bad = [
        n for n, p in SERVICES.items() if http("GET", f"http://127.0.0.1:{p}/health", timeout=10)[0] != 200
    ]
    assert not bad, f"not live: {bad}"
    return "9/9 return 200"


@check("Platform", "Readiness /ready (Azure OpenAI, Search, Cosmos, Blob, tools, GitHub)")
def _():
    out = {}
    for n, p in SERVICES.items():
        code, body = http("GET", f"http://127.0.0.1:{p}/ready", timeout=30)
        out[n] = (code, json.loads(body).get("checks", {}))
    bad = {n: c for n, (code, c) in out.items() if code != 200}
    assert not bad, f"not ready: {bad}"
    deps = sorted({k for _, c in out.values() for k in c})
    return f"9/9 ready; dependencies checked: {', '.join(deps)}"


@check("Platform", "A2A agent cards (5 agents, skills advertised)")
def _():
    skills = {}
    for a in AGENTS:
        _, card = jget(f"http://127.0.0.1:{SERVICES[a]}/.well-known/agent-card.json")
        skills[a] = [s["id"] for s in card["skills"]]
    assert all(skills.values())
    return "; ".join(f"{a}: {', '.join(s)}" for a, s in skills.items())


@check("Platform", "Web UI and presentation served")
def _():
    codes = {p: http("GET", ORCH + p)[0] for p in ("/ui/", "/ui/presentation.html", "/ui/app.js")}
    code, cfg = jget(f"{ORCH}/api/config")
    assert all(c == 200 for c in codes.values()) and code == 200, codes
    return f"/ui/, presentation, app.js 200; default repo {cfg.get('default_repo')}"


# ------------------------------------------------------------------ B. security controls
@check("Security", "Caller identity required (no X-User → 401)")
def _():
    code, _ = http("POST", f"{ORCH}/scans", {"repo": REPO, "repo_url": REPO_URL})
    assert code == 401, code
    return "POST /scans without identity → 401"


@check("Security", "Input validation (bad repo name, non-https URL)")
def _():
    a, _ = http("POST", f"{ORCH}/scans", {"repo": "../etc", "repo_url": REPO_URL}, {"X-User": USER})
    b, _ = http("POST", f"{ORCH}/scans", {"repo": REPO, "repo_url": "file:///etc/passwd"}, {"X-User": USER})
    assert a == 422 and b == 422, (a, b)
    return "repo '../etc' → 422; repo_url file:// → 422"


@check("Security", "Webhook HMAC (X-Hub-Signature-256) over the raw body")
def _():
    body = json.dumps({"zen": "e2e"}).encode()
    hdr = {"X-GitHub-Event": "ping", "X-GitHub-Delivery": str(uuid.uuid4())}
    bad, _ = http(
        "POST",
        f"{ORCH}/webhooks/github",
        raw=body,
        headers=hdr | {"X-Hub-Signature-256": "sha256=" + "0" * 64},
    )
    secret = env("WEBHOOK_SECRET")
    if not secret:
        return "SKIP", f"forged → {bad}; WEBHOOK_SECRET not set, valid signature not testable"
    sig = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    good, text = http("POST", f"{ORCH}/webhooks/github", raw=body, headers=hdr | {"X-Hub-Signature-256": sig})
    CTX["hook"] = (body, hdr, sig)
    assert bad == 401 and good in (200, 202), (bad, good, text[:100])
    return f"forged signature → 401; valid signature (ping) → {good} {text[:60]}"


def signed_post(event: str, payload: dict, delivery: str) -> tuple[int, str]:
    body = json.dumps(payload).encode()
    sig = "sha256=" + hmac.new(env("WEBHOOK_SECRET").encode(), body, hashlib.sha256).hexdigest()
    hdr = {"X-GitHub-Event": event, "X-GitHub-Delivery": delivery, "X-Hub-Signature-256": sig}
    return http("POST", f"{ORCH}/webhooks/github", raw=body, headers=hdr)


@check(
    "Security", "Webhook: real signed 'opened' event accepted once, redelivery deduplicated, others ignored"
)
def _():
    if "hook" not in CTX or NO_GITHUB:
        return "SKIP", "needs WEBHOOK_SECRET and GitHub writes"
    out = subprocess.run(["gh", "pr", "view", "2", "-R", REPO, "--json", "headRefOid,headRefName"],
                         capture_output=True, text=True, timeout=60)  # fmt: skip
    head = json.loads(out.stdout)
    payload = {"action": "opened", "repository": {"full_name": REPO},
               "pull_request": {"number": 2, "head": {"sha": head["headRefOid"], "ref": head["headRefName"],
                                                      "repo": {"clone_url": REPO_URL + ".git"}}}}  # fmt: skip
    delivery = str(uuid.uuid4())
    first = signed_post("pull_request", payload, delivery)
    again = signed_post("pull_request", payload, delivery)
    closed = signed_post("pull_request", payload | {"action": "closed"}, str(uuid.uuid4()))
    assert "accepted" in first[1] and "duplicate" in again[1] and "ignored" in closed[1], (
        first,
        again,
        closed,
    )
    return (f"opened → {first[1]} (starts the PR #2 gate exactly as GitHub would); same delivery id → "
            f"{again[1]}; action 'closed' → {closed[1]}")  # fmt: skip


@check("Security", "Path safety in repo-mcp (traversal rejected)")
def _():
    from common.mcp_client import call_tool

    try:
        res = asyncio.run(
            call_tool("http://127.0.0.1:8101/mcp", "read_file", {"repo": "../../etc", "path": "passwd"})
        )
        text = json.dumps(res)
    except Exception as exc:  # the server raises; the client turns it into MCPToolError
        text = str(exc)
    assert "root:" not in text and "outside workspace" in text, text[:200]
    return "read_file('../../etc', 'passwd') → rejected: path outside workspace"


@check("Security", "Reviewer role for overrides and suppressions")
def _():
    o, _ = http("POST", f"{ORCH}/scans/scan-none/override", {"approve": True, "reason": "e2e role check only"},
                {"X-User": "not-a-reviewer"})  # fmt: skip
    f, _ = http("POST", f"{ORCH}/feedback", {"repo": REPO, "fingerprint": "0" * 64, "decision": "false_positive",
                                              "reason": "e2e check"}, {"X-User": "not-a-reviewer"})  # fmt: skip
    assert o == 403 and f == 403, (o, f)
    return "override by non-reviewer → 403; false-positive by non-reviewer → 403"


@check("Security", "A2A service auth (agent rejects a call without the token)")
def _():
    _, card = jget("http://127.0.0.1:8202/.well-known/agent-card.json")
    path = urllib.parse.urlparse(card["supportedInterfaces"][0]["url"]).path  # /a2a/jsonrpc
    code, _ = http(
        "POST",
        f"http://127.0.0.1:8202{path}",
        {"jsonrpc": "2.0", "id": 1, "method": "SendMessage", "params": {}},
    )
    assert code in (401, 403), code
    return f"unauthenticated JSON-RPC to validator-agent {path} → {code}"


# ------------------------------------------------------------------ C. full scan
@check("Full scan", "Full scan completes (clone → analysers → LLM review → validate → report → publish)")
def _():
    code, text = http(
        "POST", f"{ORCH}/scans", {"repo": REPO, "repo_url": REPO_URL, "mode": "full"}, {"X-User": USER}
    )
    assert code == 202, (code, text[:200])
    sid = json.loads(text)["scan_id"]
    st = wait_scan(sid)
    CTX["full"] = sid
    assert st["status"] == "completed", st
    counts = st.get("counts") or {}
    return f"{sid} completed in {st['_seconds']} s; findings by severity {counts}"


@check("Full scan", "Findings carry file, line, severity, category, CWE (one schema)")
def _():
    _, f = jget(f"{ORCH}/api/scans/{CTX['full']}/findings")
    rows = f["findings"]
    missing = [
        r["id"]
        for r in rows
        if not (r.get("file") and r.get("line") and r.get("severity") and r.get("category"))
    ]
    CTX["findings"] = rows
    assert rows and not missing, missing
    cwe = sum(1 for r in rows if r.get("cwe"))
    return f"{len(rows)} findings, all with file/line/severity/category; {cwe} with CWE"


@check("Full scan", "HTML report (executive summary, findings, fixes)")
def _():
    code, html = http("GET", f"{ORCH}/api/scans/{CTX['full']}/report", headers={"X-User": USER})
    assert code == 200 and len(html) > 2000, (code, len(html))
    keys = [k for k in ("Executive summary", "CWE", "fix") if k.lower() in html.lower()]
    return f"{len(html):,} bytes; contains {keys}"


@check("Full scan", "Run history, Blob report links, token use")
def _():
    rec = run_record(CTX["full"])
    assert rec, "run not in history"
    CTX["full_rec"] = rec
    return (f"history: status {rec.get('status')}, complete {rec.get('complete')}, {rec.get('duration_ms')} ms, "
            f"{rec.get('tokens_used')} tokens (budget {env('MAX_TOKENS_PER_SCAN') or 150000})")  # fmt: skip


@check("Full scan", "Memory: findings compared with the previous run (new / existing / fixed)")
def _():
    statuses = {}
    for r in CTX["findings"]:
        statuses[r.get("status")] = statuses.get(r.get("status"), 0) + 1
    assert statuses.get("existing", 0) > 0, statuses
    return f"statuses {statuses} (Cosmos memory of earlier scans)"


@check("Full scan", "RAG: knowledge-base retrieval used for guidance")
def _():
    rag = [l for l in loki(f'{{container=~".+"}} | scan_id="{CTX["full"]}" | json | event=~"rag.*"')]
    spans = CTX.setdefault("trace_spans", trace_spans(CTX["full"]))
    n = sum(1 for s in spans if s[1].startswith("rag"))
    assert n > 0 or rag, "no rag spans or logs"
    return f"{n} rag.retrieve spans in the scan trace (AI Search, index security-knowledge)"


def trace_spans(scan_id: str) -> list[tuple[str, str]]:
    lines = loki(f'{{service="orchestrator"}} | scan_id="{scan_id}" | json | trace_id != ""', limit=5)
    tid = next(ln["trace_id"] for ln in lines if ln.get("trace_id"))
    CTX["trace_id"] = tid
    _, t = jget(f"http://127.0.0.1:3200/api/traces/{tid}")
    out = []
    for b in t["batches"]:
        svc = next(
            a["value"]["stringValue"] for a in b["resource"]["attributes"] if a["key"] == "service.name"
        )
        out += [(svc, sp["name"]) for ss in b["scopeSpans"] for sp in ss["spans"]]
    return out


@check("Full scan", "Prompt-injection attempt in scanned code logged as a security event")
def _():
    ev = loki(
        f'{{service="scanner-agent"}} | scan_id="{CTX["full"]}" | json | event="security.prompt_injection"'
    )
    assert ev, "no security.prompt_injection event"
    return "; ".join(f"{e['pattern']} at {e['file_path']}:{e['line']}" for e in ev[:3])


@check("Full scan", "Evaluation against ground truth (precision / recall)")
def _():
    sys.path.insert(0, str(ROOT))
    from evaluation.evaluate import evaluate, load_truth

    fs = [{"file_path": r["file"], "start_line": r["line"], "end_line": r["line"], "category": r["category"],
           "severity": r["severity"]} for r in CTX["findings"]]  # fmt: skip
    ev = evaluate(fs, load_truth())
    CTX["eval"] = ev
    ok = ev["recall"] >= 0.8 and ev["precision"] >= 0.8
    return ("PASS" if ok else "FAIL",
            f"precision {ev['precision']}, recall {ev['recall']}, vuln recall {ev['vuln_recall']}, F1 {ev['f1']} (targets ≥ 0.8)")  # fmt: skip


# ------------------------------------------------------------------ D. PR gate
def pr_scan(n: int) -> tuple[str, dict]:
    code, text = http("POST", f"{ORCH}/api/prs/scan", {"repo": REPO, "pr_number": n}, {"X-User": USER})
    assert code == 202, (code, text[:200])
    d = json.loads(text)
    return d["scan_id"], d["pr"]


@check("PR gate", "Open PRs listed from GitHub (github-mcp)")
def _():
    code, prs = jget(f"{ORCH}/api/prs?repo={REPO}")
    assert code == 200 and prs, (code, prs)
    return f"{len(prs)} open PRs: " + ", ".join(f"#{p.get('number')}" for p in prs)


@check("PR gate", "PR with vulnerabilities is BLOCKED (check run + review on GitHub)")
def _():
    if NO_GITHUB:
        return "SKIP", "--no-github"
    sid, pr = pr_scan(1)
    st = wait_scan(sid)
    d = st.get("decision") or {}
    CTX["pr1"] = (sid, pr)
    assert d.get("decision") == "block" and not d.get("reason", "").startswith("fail closed"), d
    return f"PR #1 {sid}: BLOCK in {st['_seconds']} s - {d.get('reason')}"


@check("PR gate", "Docs-only PR is APPROVED")
def _():
    if NO_GITHUB:
        return "SKIP", "--no-github"
    sid, _ = pr_scan(2)
    st = wait_scan(sid)
    d = st.get("decision") or {}
    assert d.get("decision") == "approve", d
    return f"PR #2 {sid}: APPROVE in {st['_seconds']} s - {d.get('reason')}"


@check("PR gate", "Check run published on GitHub with the gate's conclusion")
def _():
    if NO_GITHUB or "pr1" not in CTX:
        return "SKIP", "needs the PR #1 scan"
    sha = CTX["pr1"][1]["head_sha"]
    out = subprocess.run(["gh", "api", f"repos/{REPO}/commits/{sha}/check-runs", "--jq",
                          '[.check_runs[] | select(.name=="CodeGuardian AI")][0] | "\\(.conclusion) \\(.output.title)"'],
                         capture_output=True, text=True, timeout=60)  # fmt: skip
    assert "failure" in out.stdout, out.stdout or out.stderr
    return f"PR #1 head {sha[:8]}: check run '{out.stdout.strip()}'"


@check("PR gate", "Human-in-the-loop: blocked PR waits for an authorised reviewer")
def _():
    if "pr1" not in CTX:
        return "SKIP", "needs the PR #1 scan"
    sid = CTX["pr1"][0]
    _, st = jget(f"{ORCH}/scans/{sid}")
    code, _ = http("POST", f"{ORCH}/scans/{sid}/override", {"approve": True, "reason": "e2e role check only"},
                   {"X-User": "not-a-reviewer"})  # fmt: skip
    assert st.get("status") == "awaiting_review" and code == 403, (st.get("status"), code)
    return (
        f"{sid} status awaiting_review (next: human_review); override by non-reviewer → 403 (not overridden)"
    )


@check("PR gate", "Fail closed: PR scan of the wrong commit is BLOCKED")
def _():
    if NO_GITHUB:
        return "SKIP", "--no-github"
    body = {"repo": REPO, "repo_url": REPO_URL, "mode": "pr", "pr_number": 2, "ref": "main",
            "head_sha": "e9fb625ade24761812da707a050effc85415b741", "changed_files": ["README.md"]}  # fmt: skip
    code, text = http("POST", f"{ORCH}/scans", body, {"X-User": USER})
    st = wait_scan(json.loads(text)["scan_id"])
    d = st.get("decision") or {}
    assert d.get("decision") == "block" and "VALIDATION_FAILED" in d.get("reason", ""), d
    return f"BLOCK - {d.get('reason', '')[:110]}"


# ------------------------------------------------------------------ E. observability
@check("Observability", "One trace per scan across all services")
def _():
    spans = CTX.get("trace_spans") or trace_spans(CTX["full"])
    svcs = sorted({s for s, _ in spans})
    assert len(svcs) >= 7, svcs
    names = {n.split(" ")[0] for _, n in spans}
    kinds = [
        k
        for k in ("scan.run", "workflow.node.scan", "agent.scan", "tool.call", "llm.call", "rag.retrieve")
        if any(n.startswith(k) for n in names)
    ]  # noqa: E501
    return f"trace {CTX['trace_id'][:12]}: {len(spans)} spans, {len(svcs)} services; span kinds {kinds}"


@check("Observability", "Structured JSON logs in Loki, joined by scan_id and trace_id")
def _():
    lines = loki(f'{{container=~".+"}} | scan_id="{CTX["full"]}"', limit=5000)
    svcs = sorted({l.get("service") for l in lines})
    same_trace = sum(1 for ln in lines if ln.get("trace_id") == CTX.get("trace_id"))
    assert len(svcs) >= 5, svcs
    return f"{len(lines)} lines from {len(svcs)} services; {same_trace} carry the scan's trace_id"


@check("Observability", "Business metrics in Prometheus")
def _():
    names = ["cg_scans_total", "cg_findings_total", "cg_llm_tokens", "cg_tool_calls", "cg_pr_decisions",
             "cg_scan_tokens_count", "cg_security_events", "cg_errors_total"]  # fmt: skip
    missing = [n for n in names if not prom(n)]
    assert not missing, missing
    scans = sum(float(r["value"][1]) for r in prom("sum(cg_scans_total)"))
    return f"{len(names)} metric families present; cg_scans_total = {scans:.0f} since the last restart"


@check("Observability", "Seven Grafana dashboards provisioned (6 own + host 1860); all panel queries run")
def _():
    code, ds = grafana("/api/search?tag=codeguardian")
    assert code == 200 and len(ds) == 7, (code, len(ds) if isinstance(ds, list) else ds)
    out = subprocess.run([sys.executable, "monitoring/grafana/check_dashboards.py", "--range", "3h"], cwd=ROOT,
                         capture_output=True, text=True, timeout=600)  # fmt: skip
    last = out.stdout.strip().splitlines()[-1]
    assert out.returncode == 0, last
    return f"{len(ds)} dashboards; {last}"


@check("Observability", "15 alert rules healthy; contact point receiving")
def _():
    code, d = grafana("/api/prometheus/grafana/api/v1/rules")
    rules = [r for g in d["data"]["groups"] for r in g["rules"]]
    unhealthy = [r["name"] for r in rules if r["health"] != "ok"]
    _, sink = jget("http://127.0.0.1:9096/alerts")
    firing = sorted({r["name"] for r in rules if r["state"] == "firing"})
    assert len(rules) == 15 and not unhealthy, (len(rules), unhealthy)
    return f"{len(rules)} rules, all healthy; firing now: {firing or 'none'}; {len(sink)} deliveries held by alert-sink"


@check("Observability", "SLO recording rules evaluated")
def _():
    sli = {
        r["metric"]["__name__"].split(":")[1]: round(float(r["value"][1]), 4)
        for r in prom('{__name__=~"cg:sli.*"}')
    }
    assert len(sli) == 4, sli
    return "; ".join(f"{k} {v:.2%}" for k, v in sli.items())


@check("Observability", "Host metrics (node-exporter): disk and memory headroom")
def _():
    disk = prom(
        'min by (mountpoint) (node_filesystem_avail_bytes{job="node", fstype=~"ext4|xfs", mountpoint=~"/|/var/lib"} / node_filesystem_size_bytes{job="node", fstype=~"ext4|xfs", mountpoint=~"/|/var/lib"})'
    )
    mem = prom('min(node_memory_MemAvailable_bytes{job="node"} / node_memory_MemTotal_bytes{job="node"})')
    assert disk and mem, "no node-exporter data"
    d = ", ".join(f"{x['metric']['mountpoint']} {float(x['value'][1]):.0%} free" for x in disk)
    return f"disk: {d}; memory {float(mem[0]['value'][1]):.0%} available (alerts at 15 % / 10 %)"


@check("Observability", "Slack notifications from alert-sink")
def _():
    _, st = jget("http://127.0.0.1:9096/status")
    if st.get("slack") != "on":
        return "SKIP", "SLACK_WEBHOOK_URL not set (alerts still reach the webhook contact point)"
    assert st["failed"] == 0 or st["sent"] > 0, f"{st['failed']} Slack deliveries failed"
    return f"Slack on; {st['sent']} messages delivered, {st['failed']} failed since alert-sink started"


@check("Observability", "Blackbox probes (liveness and readiness, 18 targets)")
def _():
    r = prom("probe_success")
    up = sum(1 for x in r if x["value"][1] == "1")
    assert len(r) == 18 and up == 18, f"{up}/{len(r)} up"
    return "18/18 probes up"


@check("Observability", "Telemetry hygiene audit (no secrets, code or personal data stored)")
def _():
    out = subprocess.run([sys.executable, "monitoring/hygiene_audit.py", "--hours", "6", "--traces", "20"], cwd=ROOT,
                         capture_output=True, text=True, timeout=900)  # fmt: skip
    lines = [l for l in out.stdout.splitlines() if l.strip()]
    assert out.returncode == 0, lines[-3:]
    return " · ".join(lines[-2:])


# ------------------------------------------------------------------ F. quality
@check("Quality", "Unit tests")
def _():
    out = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"], cwd=ROOT,
                         capture_output=True, text=True, timeout=900)  # fmt: skip
    n = out.stdout.count(".") if "passed" not in out.stdout else 0
    tail = out.stdout.strip().splitlines()[-1]
    assert out.returncode == 0, tail
    return f"all passed ({tail if 'passed' in tail else str(n) + ' tests'})"


# ------------------------------------------------------------------ report
def merge_previous() -> None:
    """--only re-runs some checks: keep the other results of the last full run, replaced in place."""
    prev = ROOT / "docs" / "e2e_report.json"
    if not prev.exists():
        return
    new = {(a, f): (a, f, st, e) for a, f, st, e in RESULTS}
    old = [
        (r["area"], r["feature"], r["status"], r["evidence"])
        for r in json.loads(prev.read_text("utf-8"))["results"]
    ]
    keys = {(a, f) for a, f, _, _ in old}
    RESULTS[:] = [new.get((a, f), (a, f, st, e)) for a, f, st, e in old] + [
        r for k, r in new.items() if k not in keys
    ]


def update_presentation(now: str, counts: dict) -> None:
    """Write the results into the proof section of the presentation (between the E2E markers)."""
    import html
    import re

    page = ROOT / "services/orchestrator/ui/presentation.html"
    if not page.exists():
        return
    cls = {"PASS": "pass", "FAIL": "fail", "SKIP": "skip"}
    rows = "\n".join(
        f'    <tr><td>{html.escape(a)}</td><td>{html.escape(f)}</td><td class="{cls[s]}">{s}</td>'
        f'<td class="small">{html.escape(e)}</td></tr>'
        for a, f, s, e in RESULTS
    )
    block = (f'<div class="kpi"><div class="g">{counts["PASS"]} passed</div>'
             f'<div class="{"r" if counts["FAIL"] else "g"}">{counts["FAIL"]} failed</div><div>{counts["SKIP"]} skipped</div>'
             f'<div>run {now}</div></div>\n  <table class="tight"><tr><th>Area</th><th>Feature</th><th>Result</th>'
             f"<th>Evidence (live)</th></tr>\n{rows}\n  </table>")  # fmt: skip
    text = page.read_text(encoding="utf-8")
    text = re.sub(r"<!--E2E_START-->.*?<!--E2E_END-->", lambda _: f"<!--E2E_START-->\n  {block}\n  <!--E2E_END-->",
                  text, flags=re.S)  # fmt: skip
    total = counts["PASS"] + counts["FAIL"]
    text = re.sub(
        r"<!--E2E_HERO-->.*?<!--/E2E_HERO-->",
        f"<!--E2E_HERO-->{counts['PASS']}/{total}<!--/E2E_HERO-->",
        text,
    )
    page.write_text(text, encoding="utf-8", newline="\n")


def write_report() -> None:
    now = datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC")
    counts = {s: sum(1 for r in RESULTS if r[2] == s) for s in ("PASS", "FAIL", "SKIP")}
    lines = [
        "# End-to-end feature check",
        "",
        f"Run {now} by `python -m evaluation.e2e_check` against {TARGET} with live Azure services.",
        "",
        f"**{counts['PASS']} passed · {counts['FAIL']} failed · {counts['SKIP']} skipped**",
        "",
        "| Area | Feature | Result | Evidence |",
        "|---|---|---|---|",
    ]
    icon = {"PASS": "✅ PASS", "FAIL": "❌ FAIL", "SKIP": "⏭ SKIP"}
    lines += [f"| {a} | {f} | {icon[s]} | {e.replace('|', '/')} |" for a, f, s, e in RESULTS]
    (ROOT / "docs" / "e2e_report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    update_presentation(now, counts)
    (ROOT / "docs" / "e2e_report.json").write_text(json.dumps(
        {"run": now, "results": [dict(zip(("area", "feature", "status", "evidence"), r, strict=True)) for r in RESULTS]},
        indent=2) + "\n", encoding="utf-8")  # fmt: skip


NO_GITHUB = "--no-github" in sys.argv
TARGET = os.environ.get("E2E_TARGET", "the local Docker Compose stack")  # e.g. the VM, via an SSH tunnel

if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")  # Windows consoles default to cp1252
    only = sys.argv[sys.argv.index("--only") + 1].lower() if "--only" in sys.argv else ""
    for c in CHECKS:
        if only and only not in c.__qualname__.lower() and only not in getattr(c, "label", "").lower():
            continue
        c()
    if only:
        merge_previous()
    write_report()
    print("\nwrote docs/e2e_report.md")
    sys.exit(1 if any(r[2] == "FAIL" for r in RESULTS) else 0)
