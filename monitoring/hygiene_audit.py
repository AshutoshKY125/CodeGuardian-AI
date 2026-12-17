"""Phase 18: telemetry hygiene audit on the LIVE stack (spec 7.12, success criterion "telemetry contains no
secrets, source code or personal data").

    python monitoring/hygiene_audit.py [--hours 6] [--traces 40]

Reads what was actually stored, not what the code intends to store:
  * Loki: every log line of this Compose project in the window (up to 60 000 lines);
  * Tempo: all attribute values of the most recent traces;
  * Prometheus: the label NAMES of every cg_* series.
and reports:
  1. secret VALUES from .env (keys ending in KEY, SECRET, PASSWORD, TOKEN, CONNECTION_STRING): compared
     in memory, never printed;
  2. secret-shaped strings (GitHub tokens, private keys, storage keys, sk- keys) that are not masked;
  3. source code: distinctive lines of the scanned repository (evaluation/seeded_repo, the sandbox's content);
  4. personal data: e-mail addresses;
  5. high-cardinality metric labels (scan_id, trace_id, file_path, user, repository, ...).
Exit code 1 if anything is found. Output names the signal, the check and a location, never the value.
"""

from __future__ import annotations

import json
import re
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LOKI = "http://localhost:3100/loki/api/v1/query_range"
TEMPO = "http://localhost:3200/api"
PROM = "http://localhost:9090/api/v1"

SECRET_SHAPES = {
    "github-token": re.compile(r"\b(ghp|gho|ghs|ghu|github_pat)_[A-Za-z0-9_]{20,}"),
    "private-key": re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    "openai-style-key": re.compile(r"\bsk-[A-Za-z0-9]{20,}"),
    "storage-account-key": re.compile(r"AccountKey=[A-Za-z0-9+/=]{20,}"),
    "bearer-token": re.compile(r"\bBearer\s+[A-Za-z0-9\-._~+/]{20,}=*"),
}
EMAIL = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
ALLOWED_EMAILS = {"noreply@anthropic.com", "viewer@localhost"}
HIGH_CARDINALITY = {"scan_id", "trace_id", "span_id", "file_path", "user", "user_name", "repository", "repo",
                    "pr_number", "head_sha", "fingerprint", "finding_id"}  # fmt: skip
SECRET_KEY = re.compile(r"(KEY|SECRET|PASSWORD|TOKEN|CONNECTION_STRING)$")


def get(url: str, params: dict | None = None, timeout: int = 60) -> dict:
    full = url + ("?" + urllib.parse.urlencode(params) if params else "")
    req = urllib.request.Request(full, headers={"Accept": "application/json"})  # noqa: S310 (local stack)
    with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310
        return json.load(r)


def env_secret_values() -> dict[str, str]:
    out = {}
    env = ROOT / ".env"
    if env.exists():
        for line in env.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                v = v.strip().strip('"')
                if SECRET_KEY.search(k.strip()) and len(v) >= 8:
                    out[k.strip()] = v
    return out


def code_lines() -> set[str]:
    """Distinctive lines of the scanned repository: long enough not to occur by chance."""
    lines = set()
    for p in (ROOT / "evaluation/seeded_repo").rglob("*.py"):
        for ln in p.read_text(encoding="utf-8", errors="ignore").splitlines():
            ln = ln.strip()
            if len(ln) >= 30 and not ln.startswith(("#", '"""', "import ", "from ")):
                lines.add(ln)
    return lines


def find_violations(text: str, secrets: dict[str, str], code: set[str]) -> list[str]:
    """Names of the checks `text` violates (never the matching value)."""
    hits = [f"env-secret:{k}" for k, v in secrets.items() if v in text]
    hits += [f"secret-shape:{name}" for name, rx in SECRET_SHAPES.items() if rx.search(text)]
    hits += [f"source-code:{len(ln)}-char line" for ln in code if ln in text][:1]
    hits += ["personal-data:email" for e in EMAIL.findall(text) if e.lower() not in ALLOWED_EMAILS][:1]
    return hits


def loki_lines(hours: float, cap: int = 60_000) -> list[tuple[str, str]]:
    end, start, out = int(time.time() * 1e9), int((time.time() - hours * 3600) * 1e9), []
    while len(out) < cap:
        data = get(LOKI, {"query": '{container=~".+", service=~".+"}', "start": start, "end": end,
                          "limit": 5000, "direction": "backward"})["data"]["result"]  # fmt: skip
        batch = [(s["stream"].get("service", "?"), v) for s in data for v in s["values"]]
        if not batch:
            break
        out += [(svc, v[1]) for svc, v in batch]
        end = min(int(v[0]) for _, v in batch) - 1
        if len(batch) < 5000:
            break
    return out


def tempo_attribute_text(hours: float, limit: int) -> list[tuple[str, str]]:
    now = int(time.time())
    q = '{ name = "scan.run" || name = "webhook.github" }'  # whole scans: the richest traces
    found = get(f"{TEMPO}/search", {"q": q, "start": now - int(hours * 3600), "end": now, "limit": limit})
    out = []
    for t in found.get("traces", []):
        trace = get(f"{TEMPO}/traces/{t['traceID']}")
        for b in trace.get("batches", []):
            for ss in b.get("scopeSpans", []):
                for sp in ss.get("spans", []):
                    vals = [json.dumps(a.get("value", {})) for a in sp.get("attributes", [])]
                    vals += [json.dumps(e) for e in sp.get("events", [])]
                    out.append((f"trace {t['traceID'][:12]} span {sp.get('name')}", " ".join(vals)))
    return out


def metric_label_names() -> set[str]:
    names = get(f"{PROM}/label/__name__/values")["data"]
    labels: set[str] = set()
    for n in [n for n in names if n.startswith("cg_")]:
        for s in get(f"{PROM}/series", {"match[]": n})["data"]:
            labels |= set(s)
    return labels


def main() -> int:
    hours = float(sys.argv[sys.argv.index("--hours") + 1]) if "--hours" in sys.argv else 6
    traces = int(sys.argv[sys.argv.index("--traces") + 1]) if "--traces" in sys.argv else 40
    secrets, code = env_secret_values(), code_lines()
    print(f"checking against {len(secrets)} secret values from .env and {len(code)} source lines")
    problems: dict[str, int] = {}
    where: dict[str, str] = {}

    def check(signal: str, location: str, text: str) -> None:
        for v in find_violations(text, secrets, code):
            key = f"{signal} {v}"
            problems[key] = problems.get(key, 0) + 1
            where.setdefault(key, location)

    lines = loki_lines(hours)
    for svc, line in lines:
        check("logs", f"service {svc}", line)
    spans = tempo_attribute_text(hours, traces)
    for loc, text in spans:
        check("traces", loc, text)
    labels = metric_label_names()
    bad_labels = sorted(labels & HIGH_CARDINALITY)

    print(f"logs: {len(lines)} lines · traces: {len(spans)} spans · metric labels: {len(labels)} names")
    for k, n in sorted(problems.items()):
        print(f"  FOUND {k}: {n}x (first at {where[k]})")
    if bad_labels:
        print("  FOUND high-cardinality metric labels:", ", ".join(bad_labels))
    ok = not problems and not bad_labels
    print("PASS: no secrets, source code or personal data found" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
