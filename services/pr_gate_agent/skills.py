"""pr-gate-agent skills. decide_pr is deterministic code; publish_result arrives in Phase 10."""

from common.contracts import GateInput
from services.pr_gate_agent.policy import GateResult, decide


async def decide_pr(inp: GateInput) -> GateResult:
    return decide(inp.findings, inp.scan_ok, inp.report_ok)
