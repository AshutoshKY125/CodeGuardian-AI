"""Agent facade for the orchestrator: the same calls run in-process (AGENT_TRANSPORT=local) or
over A2A (AGENT_TRANSPORT=a2a). In A2A mode a failed call raises AgentCallError (after one retry),
which the graph turns into an error -> fail (BLOCK)."""

from __future__ import annotations

from functools import cache

from common.config import get_settings
from common.contracts import BuildInput, BuildOutput, GateInput, ReportCheckInput, ScanInput, ValidateInput


@cache
def _client(name: str):
    from common.a2a_client import A2AAgentClient

    s = get_settings()
    url = {
        "scanner-agent": s.scanner_a2a_url,
        "validator-agent": s.validator_a2a_url,
        "report-agent": s.report_a2a_url,
        "report-validator-agent": s.report_validator_a2a_url,
        "pr-gate-agent": s.prgate_a2a_url,
    }[name]
    return A2AAgentClient(name, url, call_timeout_s=s.a2a_call_timeout_seconds)


def _a2a() -> bool:
    return get_settings().agent_transport.lower() == "a2a"


async def scan(inp: ScanInput, *, scan_id: str, deadline: float | None = None):
    from services.scanner_agent.agent import ScanResult
    from services.scanner_agent.skills import scan_files

    if _a2a():
        skill = "scan_diff" if inp.files else "scan_files"
        return await _client("scanner-agent").call(skill, inp, ScanResult, scan_id=scan_id, deadline=deadline)
    return await scan_files(inp)


async def validate(inp: ValidateInput, *, scan_id: str, deadline: float | None = None):
    from services.validator_agent.agent import ValidationResult
    from services.validator_agent.skills import validate_findings

    if _a2a():
        return await _client("validator-agent").call("validate_findings", inp, ValidationResult,
                                                     scan_id=scan_id, deadline=deadline)  # fmt: skip
    return await validate_findings(inp)


async def build(inp: BuildInput, *, scan_id: str, deadline: float | None = None) -> BuildOutput:
    from services.report_agent.skills import build_report

    if _a2a():
        return await _client("report-agent").call("build_report", inp, BuildOutput, scan_id=scan_id,
                                                  deadline=deadline)  # fmt: skip
    return await build_report(inp)


async def check_report(inp: ReportCheckInput, *, scan_id: str, deadline: float | None = None):
    from services.report_validator_agent.checks import ReportValidation
    from services.report_validator_agent.skills import validate_report

    if _a2a():
        return await _client("report-validator-agent").call("validate_report", inp, ReportValidation,
                                                            scan_id=scan_id, deadline=deadline)  # fmt: skip
    return await validate_report(inp)


async def decide(inp: GateInput, *, scan_id: str, deadline: float | None = None):
    from services.pr_gate_agent.policy import GateResult
    from services.pr_gate_agent.skills import decide_pr

    if _a2a():
        return await _client("pr-gate-agent").call("decide_pr", inp, GateResult, scan_id=scan_id,
                                                   deadline=deadline)  # fmt: skip
    return await decide_pr(inp)


async def publish_pr(inp, *, scan_id: str, deadline: float | None = None):
    from services.pr_gate_agent.publish import PublishOutput, publish_result

    if _a2a():
        return await _client("pr-gate-agent").call("publish_result", inp, PublishOutput, scan_id=scan_id,
                                                   deadline=deadline)  # fmt: skip
    return await publish_result(inp)
