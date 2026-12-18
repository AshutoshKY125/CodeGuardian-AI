# ruff: noqa: E501  (query bodies read best one per line)
"""Phase 18: telemetry hygiene audit on the LIVE stack (spec 7.12, success criterion "telemetry contains no
secrets, source code or personal data").

    python monitoring/hygiene_audit.py [--hours 6] [--traces 40]

Reads what was actually stored in Elasticsearch (ELK stack), not what the code intends to store:
  * logs-codeguardian-*: every log document of this project's services in the window (up to 60 000);
  * traces-apm*: every span/transaction document of the most recent scan traces;
  * metrics-apm.app.*: the label NAMES of the cg.* metric documents.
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
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ES = "http://127.0.0.1:9200"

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


def es(path: str, body: dict | None = None) -> dict:
    import base64

    pw = next((v for k, v in env_all().items() if k == "ELASTIC_PASSWORD"), "")
    auth = base64.b64encode(f"elastic:{pw}".encode()).decode()
    req = urllib.request.Request(  # noqa: S310 (local stack)
        f"{ES}/{path}", data=json.dumps(body).encode() if body is not None else None,
        headers={"Content-Type": "application/json", "Authorization": f"Basic {auth}"},
    )  # fmt: skip
    with urllib.request.urlopen(req, timeout=120) as r:  # noqa: S310
        return json.load(r)


def env_all() -> dict[str, str]:
    env = ROOT / ".env"
    pairs = (
        (ln.split("=", 1) for ln in env.read_text(encoding="utf-8").splitlines() if "=" in ln)
        if env.exists()
        else ()
    )
    return {k.strip(): v.strip().strip('"') for k, v in pairs}


def stored_log_lines(hours: float, cap: int = 60_000) -> list[tuple[str, str]]:
    """Every stored log document (whole _source) of the window, newest first, via search_after."""
    out: list[tuple[str, str]] = []
    after = None
    while len(out) < cap:
        body = {"size": 5000, "sort": [{"@timestamp": "desc"}, {"_doc": "asc"}],
                "query": {"range": {"@timestamp": {"gte": f"now-{int(hours * 60)}m"}}}}  # fmt: skip
        if after:
            body["search_after"] = after
        hits = es("logs-codeguardian-*/_search", body)["hits"]["hits"]
        if not hits:
            break
        out += [(h["_source"].get("service", {}).get("name", "?"), json.dumps(h["_source"])) for h in hits]
        after = hits[-1]["sort"]
    return out


def stored_span_text(hours: float, limit: int) -> list[tuple[str, str]]:
    """Every span/transaction document (whole _source) of the most recent `limit` scan traces."""
    roots = es("traces-apm*/_search", {"size": limit, "_source": ["trace.id"], "sort": [{"@timestamp": "desc"}],
               "query": {"bool": {"filter": [{"terms": {"span.name": ["scan.run", "webhook.github"]}},
                                             {"range": {"@timestamp": {"gte": f"now-{int(hours * 60)}m"}}}]}}})  # fmt: skip
    out = []
    for tid in {h["_source"]["trace"]["id"] for h in roots["hits"]["hits"]}:
        docs = es("traces-apm*/_search", {"size": 5000, "query": {"term": {"trace.id": tid}}})["hits"]["hits"]
        out += [(f"trace {tid[:12]} {d['_source'].get('span', d['_source'].get('transaction', {})).get('name')}",
                 json.dumps(d["_source"])) for d in docs]  # fmt: skip
    return out


def metric_label_names() -> set[str]:
    """Label (dimension) names of the cg.* metric documents: OpenTelemetry attributes become labels.*."""
    caps = es("metrics-apm.app.*/_field_caps?fields=labels.*,numeric_labels.*")["fields"]
    return {name.split(".", 1)[1] for name in caps if "." in name}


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

    lines = stored_log_lines(hours)
    for svc, line in lines:
        check("logs", f"service {svc}", line)
    spans = stored_span_text(hours, traces)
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
