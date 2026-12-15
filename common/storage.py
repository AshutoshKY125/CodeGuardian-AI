"""Long-term memory store. Cosmos DB in Azure; an in-memory fake for local runs and tests.

Containers (partition key /repo): findings, feedback, runs.
"""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from typing import Protocol

from common.models import Finding


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _doc_id(*parts: str) -> str:
    return hashlib.sha256("|".join(parts).encode()).hexdigest()[:32]


class MemoryStore(Protocol):
    def previous_fingerprints(self, repo: str, deterministic_only: bool = False) -> set[str]: ...
    def save_findings(self, repo: str, scan_id: str, findings: list[Finding], fixed: list[str]) -> None: ...
    def get_finding(self, repo: str, fingerprint: str) -> dict | None: ...
    def add_feedback(self, repo: str, item: dict) -> dict: ...
    def list_feedback(self, repo: str) -> list[dict]: ...
    def save_run(self, repo: str, run: dict) -> None: ...
    def get_run(self, scan_id: str) -> dict | None: ...
    def list_runs(self, repo: str, limit: int = 20) -> list[dict]: ...


class InMemoryStore:
    def __init__(self) -> None:
        self.findings: dict[tuple[str, str], dict] = {}
        self.feedback: list[dict] = []
        self.runs: dict[str, dict] = {}

    def previous_fingerprints(self, repo, deterministic_only=False):
        def keep(d: dict) -> bool:
            is_llm = (d["finding"].get("rule_id") or "").startswith("llm:")
            return d["state"] == "open" and not (deterministic_only and is_llm)

        return {fp for (r, fp), d in self.findings.items() if r == repo and keep(d)}

    def save_findings(self, repo, scan_id, findings, fixed):
        for f in findings:
            key = (repo, f.fingerprint)
            first = self.findings.get(key, {}).get("first_seen", _now())
            self.findings[key] = {"id": _doc_id(repo, f.fingerprint), "repo": repo,
                                  "fingerprint": f.fingerprint,
                                  "finding": f.model_dump(mode="json"), "state": "open", "first_seen": first,
                                  "last_seen": _now(), "last_scan_id": scan_id}  # fmt: skip
        for fp in fixed:
            if (repo, fp) in self.findings:
                self.findings[(repo, fp)] |= {"state": "fixed", "fixed_in_scan": scan_id}

    def get_finding(self, repo, fingerprint):
        return self.findings.get((repo, fingerprint))

    def add_feedback(self, repo, item):
        doc = {"id": _doc_id(repo, item["fingerprint"], _now()), "repo": repo, "timestamp": _now(), **item}
        self.feedback.append(doc)
        return doc

    def list_feedback(self, repo):
        return [f for f in self.feedback if f["repo"] == repo]

    def save_run(self, repo, run):
        self.runs[run["scan_id"]] = {"id": run["scan_id"], "repo": repo, "saved_at": _now(), **run}

    def list_runs(self, repo, limit=20):
        return [r for r in reversed(list(self.runs.values())) if r["repo"] == repo][:limit]

    def get_run(self, scan_id):
        return self.runs.get(scan_id)


class CosmosMemoryStore:
    def __init__(self) -> None:
        from common.azure_clients import cosmos_client
        from common.config import get_settings

        db = cosmos_client().get_database_client(get_settings().cosmos_db)
        self.c_findings = db.get_container_client("findings")
        self.c_feedback = db.get_container_client("feedback")
        self.c_runs = db.get_container_client("runs")

    def previous_fingerprints(self, repo, deterministic_only=False):
        q = "SELECT VALUE c.fingerprint FROM c WHERE c.repo = @repo AND c.state = 'open'"
        if deterministic_only:  # tool findings only: LLM findings are not reproducible run to run
            q += " AND NOT STARTSWITH(c.finding.rule_id, 'llm:')"
        return set(
            self.c_findings.query_items(q, parameters=[{"name": "@repo", "value": repo}], partition_key=repo)
        )

    def save_findings(self, repo, scan_id, findings, fixed):
        for f in findings:
            existing = self.get_finding(repo, f.fingerprint)
            self.c_findings.upsert_item({
                "id": _doc_id(repo, f.fingerprint), "repo": repo, "fingerprint": f.fingerprint,
                "finding": f.model_dump(mode="json"), "state": "open",
                "first_seen": existing["first_seen"] if existing else _now(), "last_seen": _now(),
                "last_scan_id": scan_id,
            })  # fmt: skip
        for fp in fixed:
            doc = self.get_finding(repo, fp)
            if doc:
                self.c_findings.upsert_item(doc | {"state": "fixed", "fixed_in_scan": scan_id})

    def get_finding(self, repo, fingerprint):
        from azure.cosmos.exceptions import CosmosResourceNotFoundError

        try:
            return self.c_findings.read_item(_doc_id(repo, fingerprint), partition_key=repo)
        except CosmosResourceNotFoundError:
            return None

    def add_feedback(self, repo, item):
        doc = {"id": _doc_id(repo, item["fingerprint"], _now()), "repo": repo, "timestamp": _now(), **item}
        return self.c_feedback.create_item(doc)

    def list_feedback(self, repo):
        q = "SELECT * FROM c WHERE c.repo = @repo"
        return list(
            self.c_feedback.query_items(q, parameters=[{"name": "@repo", "value": repo}], partition_key=repo)
        )

    def save_run(self, repo, run):
        self.c_runs.upsert_item({"id": run["scan_id"], "repo": repo, "saved_at": _now(), **run})

    def list_runs(self, repo, limit=20):
        q = "SELECT TOP @limit * FROM c WHERE c.repo = @repo ORDER BY c._ts DESC"
        return list(
            self.c_runs.query_items(
                q,
                parameters=[{"name": "@repo", "value": repo}, {"name": "@limit", "value": int(limit)}],
                partition_key=repo,
            )
        )

    def get_run(self, scan_id):
        q = "SELECT * FROM c WHERE c.id = @id"
        items = list(self.c_runs.query_items(q, parameters=[{"name": "@id", "value": scan_id}],
                                             enable_cross_partition_query=True))  # fmt: skip
        return items[0] if items else None


_store: MemoryStore | None = None


def get_store() -> MemoryStore:
    """Cosmos when COSMOS_ENDPOINT is configured, otherwise the in-memory fake (local dev)."""
    global _store
    if _store is None:
        from common.config import get_settings

        _store = CosmosMemoryStore() if get_settings().cosmos_endpoint else InMemoryStore()
    return _store
