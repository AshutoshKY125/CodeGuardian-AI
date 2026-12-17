"""Orchestrator workflow (Phase 8): LangGraph state machine with retries, fail-closed routing,
a global time budget and a human-review interrupt.

prepare_repo -> scan -> validate_findings -> build_report -> validate_report
   validate_report: approved -> decide_pr (pr) | publish (full); defects -> build_report (once); else fail
   decide_pr -> publish -> human_review (only if BLOCK) -> END
Any node error or budget overrun -> fail (decision BLOCK, fail closed).
Agents are called in-process here; Phase 9 swaps these calls for A2A clients.
"""

from __future__ import annotations

import asyncio
import logging
import operator
import re
import time
from typing import Annotated, Any, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from common.config import get_settings
from common.contracts import BuildInput, GateInput, ReportCheckInput, ScanInput, ValidateInput
from common.errors import ErrorCode, code_in_text
from common.logging import get_logger, log_event, scan_id_var
from common.memory import active_suppressions, diff_findings, split_suppressed
from common.models import Finding
from common.report import Report
from common.storage import get_store
from common.telemetry import record_error, report_validation, set_attrs, span, step_duration_ms, timed
from services.orchestrator import agents

log = get_logger("orchestrator")


class ScanState(TypedDict, total=False):
    scan_id: str
    repo: str  # logical repo name, e.g. owner/name (memory partition)
    repo_url: str
    ref: str
    mode: str  # full | pr
    pr_number: int
    head_sha: str
    check_run_id: int
    changed_files: list[str]
    workspace_ready: bool
    deadline: float  # epoch seconds
    scan_meta: dict
    scan_complete: bool
    candidate_findings: list[dict]
    validated_findings: list[dict]
    suppressed: list[dict]
    report_draft: dict
    report_status: str  # approved | defects
    report_defects: list[str]
    build_count: int
    decision: dict
    published: dict
    override: dict
    status: str  # running | completed | failed | awaiting_review
    errors: Annotated[list[str], operator.add]


def _f(items: list[dict]) -> list[Finding]:
    return [Finding.model_validate(d) for d in items]


def _d(items: list[Finding]) -> list[dict]:
    return [f.model_dump(mode="json") for f in items]


_NODE_ERROR = re.compile(r"^(?P<step>\w+): \[(?P<code>[A-Z0-9_]+)\]")


def node_error(step: str, code: str, detail: str) -> str:
    """Error strings in state: "<step>: [<CODE>] <detail>" (the UI and run records parse them)."""
    return f"{step}: [{code}] {detail[:300]}"


def _strip_code(text: str) -> str:
    return re.sub(r"^\[[A-Z0-9_]+\]\s*", "", text)


def first_error(errors: list[str] | None) -> tuple[str | None, str | None]:
    """(failed_step, error_code) from the first node error."""
    for e in errors or []:
        if m := _NODE_ERROR.match(e):
            return m["step"], m["code"]
    return None, None


def guarded(name: str, fn):
    """Wrap a node: enforce the time budget and turn exceptions into errors (routed to fail)."""

    async def node(state: ScanState) -> dict[str, Any]:
        scan_id_var.set(state.get("scan_id"))
        retries = max(0, state.get("build_count", 0) - 1) if name == "build_report" else 0
        node_span = span(
            f"workflow.node.{name}", node=name, scan_id=state.get("scan_id"), retry_count=retries
        )
        t0 = time.perf_counter()

        def ms() -> int:
            return round((time.perf_counter() - t0) * 1000)

        with node_span as sp, timed(step_duration_ms, agent="orchestrator", step=name):
            log_event(log, "step.started", agent="orchestrator", step=name)
            if time.time() > state.get("deadline", float("inf")):
                code = record_error(None, "orchestrator", ErrorCode.SCAN_TIMEOUT)
                log_event(log, "step.failed", logging.ERROR, agent="orchestrator", step=name,
                          error_code=code, duration_ms=0)  # fmt: skip
                return {"errors": [node_error(name, code, "global time budget exceeded")]}
            try:
                out = await fn(state)
            except Exception as exc:
                code = record_error(exc, "orchestrator")
                set_attrs(sp, status="error")
                log.exception("step.failed", extra={"ctx": {"agent": "orchestrator", "step": name,
                              "duration_ms": ms(), "error_code": code}})  # fmt: skip
                detail = f"{type(exc).__name__}: {_strip_code(str(exc))}"
                return {"errors": [node_error(name, code, detail)]}
            status = "error" if out.get("errors") else "ok"
            if status == "error":
                set_attrs(sp, status="error")
            log_event(log, "step.completed", logging.WARNING if status == "error" else logging.INFO,
                      agent="orchestrator", step=name, status=status, duration_ms=ms())  # fmt: skip
            return out

    return node


# ----------------------------------------------------------------- nodes
async def prepare_repo(s: ScanState) -> dict:
    from common.mcp_client import call_tool

    if s.get("workspace_ready"):  # tests/evaluation only: workspace pre-copied; not settable via the API
        return {"status": "running"}
    res = await call_tool(
        get_settings().repo_mcp_url,
        "clone_repo",
        {"repo_url": s["repo_url"], "ref": s["ref"], "scan_id": s["scan_id"]},
    )
    if "error" in res:
        code = record_error(None, "orchestrator", ErrorCode.TOOL_ERROR)
        return {"errors": [node_error("prepare_repo", code, f"{res['error']} {res.get('detail', '')[:200]}")]}
    # Gate rule: never approve code that was not scanned. A PR scan must have checked out exactly the PR
    # head (a wrong ref, or a push after the webhook, would scan other code); otherwise fail closed.
    # (Found in Phase 16: a PR scan of a file missing from the checkout found nothing and was APPROVED.)
    if s.get("mode") == "pr" and s.get("head_sha") and res.get("commit") != s["head_sha"]:
        code = record_error(None, "orchestrator", ErrorCode.VALIDATION_FAILED)
        got = (res.get("commit") or "unknown")[:12]
        detail = f"checked-out commit {got} is not the PR head {s['head_sha'][:12]} (ref {s['ref']})"
        return {"errors": [node_error("prepare_repo", code, detail)]}
    return {"status": "running"}


async def scan(s: ScanState) -> dict:
    files = s.get("changed_files") if s.get("mode") == "pr" else None
    result = await agents.scan(ScanInput(repo=s["scan_id"], files=files), **_call(s))
    meta = result.model_dump(exclude={"findings"})
    return {"candidate_findings": _d(result.findings), "scan_meta": meta, "scan_complete": result.complete}


async def validate_findings(s: ScanState) -> dict:
    suppressions = active_suppressions(await asyncio.to_thread(get_store().list_feedback, s["repo"]))
    inp = ValidateInput(repo=s["scan_id"], candidates=_f(s.get("candidate_findings", [])),
                        suppressed_fingerprints=sorted(suppressions))  # fmt: skip
    res = await agents.validate(inp, **_call(s))
    _, suppressed = split_suppressed(res.suppressed, suppressions)
    return {"validated_findings": _d(res.validated), "suppressed": suppressed}


async def build_report(s: ScanState) -> dict:
    findings = _f(s.get("validated_findings", []))
    first = s.get("build_count", 0) == 0
    flagged: set[str] = set()
    if (
        not first
    ):  # rebuild: re-explain exactly the findings the validator flagged (ids are CG-NNNN by position)
        prev = {i["finding"]["id"]: i["finding"]["fingerprint"] for i in _report_items(s)}
        flagged = {prev[d.split(" ")[0].rstrip(":")] for d in s.get("report_defects", [])
                   if d.split(" ")[0].rstrip(":") in prev}  # fmt: skip
    store = get_store()
    previous = await asyncio.to_thread(store.previous_fingerprints, s["repo"])
    statuses, _ = diff_findings(findings, previous)
    # "fixed" only for deterministic tool findings: LLM findings are not reproducible run to run
    deterministic = await asyncio.to_thread(store.previous_fingerprints, s["repo"], deterministic_only=True)
    _, fixed = diff_findings(findings, deterministic, _suppressed_fps(s))
    if s.get("mode") == "pr":
        fixed = []  # a PR scan only sees part of the repo: never mark findings fixed from it
    inp = BuildInput(
        scan_id=s["scan_id"], repo=s["repo"], ref=s["ref"], mode=s.get("mode", "full"), findings=findings,
        statuses=statuses, fixed=fixed, suppressed=s.get("suppressed", []),
        meta={**s.get("scan_meta", {}), "model": get_settings().chat_deployment},
        defects_to_fix=s.get("report_defects"), enrich_all=first, enrich_fingerprints=sorted(flagged),
    )  # fmt: skip
    out = await agents.build(inp, **_call(s))
    return {"report_draft": out.report.model_dump(mode="json"), "build_count": s.get("build_count", 0) + 1,
            "validated_findings": _d(out.findings)}  # fmt: skip


def _report_items(s: ScanState) -> list[dict]:
    """Report findings with the pre-masking fingerprint of each (to map CG ids back to findings)."""
    items = (s.get("report_draft") or {}).get("findings", [])
    by_pos = sorted(
        _f(s.get("validated_findings", [])), key=lambda f: (-f.severity.rank, f.file_path, f.start_line)
    )
    return [
        {"finding": {"id": i["finding"]["id"], "fingerprint": f.fingerprint}}
        for i, f in zip(items, by_pos, strict=False)
    ]


async def validate_report(s: ScanState) -> dict:
    inp = ReportCheckInput(report=Report.model_validate(s["report_draft"]), repo=s["scan_id"])
    v = await agents.check_report(inp, **_call(s))
    report_validation.add(1, {"result": "approved" if v.approved else "defects"})
    draft = s["report_draft"] | {"validation": v.model_dump()}
    return {"report_status": "approved" if v.approved else "defects", "report_defects": v.defects,
            "report_draft": draft}  # fmt: skip


async def decide_pr(s: ScanState) -> dict:
    report = Report.model_validate(s["report_draft"])
    inp = GateInput(findings=[i.finding for i in report.findings], scan_ok=s.get("scan_complete", False),
                    report_ok=True)  # fmt: skip
    result = await agents.decide(inp, **_call(s))
    return {"decision": result.model_dump(mode="json")}


def _suppressed_fps(s: ScanState) -> set[str]:
    return {Finding.model_validate(e["finding"]).fingerprint for e in s.get("suppressed", [])}


def _call(s: ScanState) -> dict:
    return {"scan_id": s["scan_id"], "deadline": s.get("deadline")}


async def publish(s: ScanState) -> dict:
    from services.report_agent.builder import publish as upload

    report = Report.model_validate(s["report_draft"])

    def persist() -> dict:  # Cosmos + report rendering + Blob upload: blocking, so off the event loop
        store = get_store()
        _, fixed = diff_findings(
            _f(s.get("validated_findings", [])),
            store.previous_fingerprints(s["repo"], deterministic_only=True),
            _suppressed_fps(s),
        )
        store.save_findings(s["repo"], s["scan_id"], _f(s.get("validated_findings", [])),
                            fixed if s.get("mode") != "pr" else [])  # fmt: skip
        st = get_settings()
        return upload(report) if st.blob_account_url or st.storage_connection_string else {}

    blobs = await asyncio.to_thread(persist)
    if s.get("mode") == "pr" and s.get("pr_number") and _github_configured():
        blobs["github"] = (await _publish_github(s, report, s["decision"])).model_dump()
    status = "awaiting_review" if s.get("decision", {}).get("decision") == "block" else "completed"
    await asyncio.to_thread(_save_run, s, status, blobs)
    return {"published": blobs, "status": status}


async def human_review(s: ScanState) -> dict:
    """Pause until an authorised reviewer resumes with {approve, user, reason} (POST /scans/{id}/override)."""
    answer = interrupt(
        {"scan_id": s["scan_id"], "decision": s.get("decision"), "question": "override the block?"}
    )
    if answer.get("approve") and answer.get("reason") and answer.get("user"):
        fingerprints = [Finding.model_validate(d).fingerprint for d in s.get("validated_findings", [])]
        override = {**answer, "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                    "fingerprints": fingerprints}  # fmt: skip
        decision = s["decision"] | {"decision": "approve", "reason": f"reviewer override: {answer['reason']}"}
        published = dict(s.get("published", {}))
        if s.get("mode") == "pr" and s.get("pr_number") and _github_configured():
            try:
                published["github"] = (await _publish_github(s, None, decision)).model_dump()
            except Exception as exc:  # the override is recorded even if GitHub is unreachable
                published["github_error"] = str(exc)[:300]
        await asyncio.to_thread(_save_run, s | {"decision": decision, "override": override}, "completed",
                                published, override=True)  # fmt: skip
        return {"override": override, "decision": decision, "status": "completed", "published": published}
    await asyncio.to_thread(_save_run, s, "completed", s.get("published", {}), final=False)
    return {"status": "completed"}


def _github_configured() -> bool:
    """No GitHub credentials (local tests) -> nothing can be posted; the run still records BLOCK."""
    st = get_settings()
    return bool(
        st.github_token or (st.github_app_id and (st.github_private_key or st.github_private_key_path))
    )


async def _publish_github(s: ScanState, report: Report | None, decision: dict):
    from services.pr_gate_agent.publish import PublishInput

    inp = PublishInput(repo=s["repo"], pr_number=s["pr_number"], check_run_id=s.get("check_run_id"),
                       head_sha=s.get("head_sha"), decision=decision, report=report,
                       report_link=(s.get("published") or {}).get("html"))  # fmt: skip
    return await agents.publish_pr(inp, **_call(s))


async def fail(s: ScanState) -> dict:
    if not s.get("errors"):  # no node error: the report was still defective after the rebuild limit
        code = record_error(None, "orchestrator", ErrorCode.VALIDATION_FAILED)
        defects = "; ".join(s.get("report_defects", []))
        detail = f"report validation failed after {s.get('build_count', 0)} build(s): {defects}"
        s = s | {"errors": [node_error("validate_report", code, detail)]}
    why = s["errors"]
    decision = {"decision": "block", "reason": "fail closed: " + "; ".join(why)[:500]}
    published: dict = {}
    if s.get("mode") == "pr" and s.get("pr_number") and _github_configured():  # visible on the PR
        try:
            published["github"] = (await _publish_github(s, None, decision)).model_dump()
        except Exception as exc:
            published["github_error"] = str(exc)[:300]
    timeout = first_error(s["errors"])[1] == ErrorCode.SCAN_TIMEOUT
    status = "timeout" if timeout else "failed"
    await asyncio.to_thread(_save_run, s | {"decision": decision}, status, published, fail_closed=True)
    return {"decision": decision, "status": "failed", "published": published}


def _files_with_findings(findings: list[dict], top: int = 10) -> list[tuple[str, tuple[int, int]]]:
    """(file_path, (findings, vulnerabilities)) for the files with the most findings."""
    per: dict[str, list[int]] = {}
    for f in findings:
        c = per.setdefault(str(f.get("file_path")), [0, 0])
        c[0] += 1
        c[1] += str(f.get("category")) == "vulnerability"
    return sorted(((p, (n, v)) for p, (n, v) in per.items()), key=lambda x: (-x[1][1], -x[1][0], x[0]))[:top]


def _save_run(s: dict, status: str, blobs: dict, *, fail_closed: bool = False, override: bool = False,
              final: bool = True) -> None:  # fmt: skip
    """Persist the run and record its metrics. `final=False`: a human_review resume that changed
    nothing (the scan metrics were already recorded when the run reached publish)."""
    from common.budget import current as current_budget
    from common.telemetry import pr_time_to_decision_ms, record_decision, record_scan, scan_tokens

    mode = s.get("mode", "full")
    started = s.get("deadline", time.time()) - get_settings().scan_timeout_seconds
    elapsed = max(0.0, time.time() - started)
    failed_step, error_code = first_error(s.get("errors"))
    # A scan whose analysers or LLM reviews partly failed is INCOMPLETE: PR mode already fails closed
    # (the gate gets scan_ok=False); a full scan completes but must say so, with the root cause.
    complete = bool(s.get("scan_complete", True))
    if not complete and not error_code:
        tool_errors = (s.get("scan_meta") or {}).get("tool_errors") or {}
        error_code = next((str(c) for v in tool_errors.values() if (c := code_in_text(v))), "TOOL_ERROR")
        failed_step = "scan"
    metric_status = "incomplete" if status not in ("failed", "timeout") and not complete else status
    budget = current_budget()
    tokens_used = budget.used if budget is not None else None  # all agents' LLM tokens for this run
    if override:
        record_decision(None, override=True)
    elif final:
        record_scan(mode=mode, status=metric_status, duration_s=elapsed, findings=s.get("validated_findings"))
        if tokens_used is not None:
            scan_tokens.record(tokens_used, {"mode": mode})
        if mode == "pr":
            # The gate also fails closed by policy when the scan is incomplete (scan_ok=False); count that
            # as fail_closed too, not as a findings-based block (found in the Phase 17 drill).
            closed = fail_closed or not complete
            record_decision((s.get("decision") or {}).get("decision"), fail_closed=closed)
            pr_time_to_decision_ms.record(elapsed * 1000)
    decision = (s.get("decision") or {}).get("decision")
    set_attrs(status=status, decision=decision, findings_count=len(s.get("validated_findings", [])),
              complete=complete)  # fmt: skip
    changes = (s.get("report_draft") or {}).get("change_counts") or {}
    ovr = s.get("override") or {}
    if final or override:
        failed = status in ("failed", "timeout")
        event = "scan.failed" if failed else "scan.completed"
        level = logging.ERROR if failed else logging.WARNING if not complete else logging.INFO
        log_event(log, event, level,
                  repository=s.get("repo"), mode=mode, status=status, decision=decision, complete=complete,
                  override=override, pr_number=s.get("pr_number"), duration_ms=round(elapsed * 1000),
                  findings_count=len(s.get("validated_findings", [])),
                  error_count=len(s.get("errors") or []), error_code=error_code,
                  failed_step=failed_step, build_count=s.get("build_count", 0), tokens_used=tokens_used,
                  new_findings=changes.get("new"), fixed_findings=changes.get("fixed"),
                  override_user=ovr.get("user"), override_reason=(ovr.get("reason") or "")[:200] or None,
                  )  # fmt: skip
        if final and not override:  # Phase 16 "top vulnerable files": counts per path only, never code
            for path, (total, vulns) in _files_with_findings(s.get("validated_findings") or []):
                log_event(log, "report.file", repository=s.get("repo"), mode=mode, file_path=path,
                          findings=total, vulnerabilities=vulns)  # fmt: skip
    run = {
        "scan_id": s["scan_id"], "mode": s.get("mode"), "ref": s.get("ref"),
        "status": "failed" if status == "timeout" else status, "complete": complete,
        "error_code": error_code, "failed_step": failed_step, "duration_ms": round(elapsed * 1000),
        "pr_number": s.get("pr_number"), "head_sha": s.get("head_sha"),
        "decision": s.get("decision"), "override": s.get("override"), "errors": s.get("errors", []),
        "report_blobs": blobs, "build_count": s.get("build_count", 0), "tokens_used": tokens_used,
        "counts": (s.get("report_draft") or {}).get("summary_counts"),
    }  # fmt: skip
    try:
        get_store().save_run(s["repo"], run)
    except Exception:
        # Fail closed even when the store is down: the graph state still records the outcome and
        # decision, so GET /scans/{id} reports it. Never let persistence crash the `fail` node.
        log.exception("could not persist run %s (store unavailable)", s["scan_id"])


# ----------------------------------------------------------------- routing
def ok_or_fail(nxt: str):
    return lambda s: "fail" if s.get("errors") else nxt


def route_after_report_check(s: ScanState) -> str:
    if s.get("errors"):
        return "fail"
    if s.get("report_status") == "approved":
        return "decide_pr" if s.get("mode") == "pr" else "publish"
    # "max 2 report builds": the first build plus one rebuild, then fail closed
    return "build_report" if s.get("build_count", 0) < get_settings().max_report_rebuilds else "fail"


def route_after_publish(s: ScanState) -> str:
    if s.get("errors"):
        return "fail"
    return "human_review" if s.get("decision", {}).get("decision") == "block" else END


def build_graph(checkpointer=None):
    g = StateGraph(ScanState)
    nodes = {
        "prepare_repo": prepare_repo, "scan": scan, "validate_findings": validate_findings,
        "build_report": build_report, "validate_report": validate_report, "decide_pr": decide_pr,
        "publish": publish,
    }  # fmt: skip
    for name, fn in nodes.items():
        g.add_node(name, guarded(name, fn))
    g.add_node("human_review", human_review)  # not guarded: interrupt() must propagate
    g.add_node("fail", fail)
    g.add_edge(START, "prepare_repo")
    for a, b in [("prepare_repo", "scan"), ("scan", "validate_findings"),
                 ("validate_findings", "build_report"),
                 ("build_report", "validate_report"), ("decide_pr", "publish")]:  # fmt: skip
        g.add_conditional_edges(a, ok_or_fail(b), [b, "fail"])
    g.add_conditional_edges("validate_report", route_after_report_check,
                            ["decide_pr", "publish", "build_report", "fail"])  # fmt: skip
    g.add_conditional_edges("publish", route_after_publish, ["human_review", "fail", END])
    g.add_edge("human_review", END)
    g.add_edge("fail", END)
    return g.compile(checkpointer=checkpointer)
