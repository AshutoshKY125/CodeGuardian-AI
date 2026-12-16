"""pr-gate-agent A2A service.  Run: uvicorn services.pr_gate_agent.main:app --port 8205"""

from common.a2a_server import Skill, build_a2a_app
from common.contracts import GateInput
from common.health import check_http
from services.pr_gate_agent.policy import GateResult
from services.pr_gate_agent.publish import PublishInput, PublishOutput, publish_result
from services.pr_gate_agent.skills import decide_pr

SKILLS = {
    "decide_pr": Skill(GateInput, GateResult, decide_pr, "Deterministic gate policy -> GateResult"),
    "publish_result": Skill(PublishInput, PublishOutput, publish_result, "Check run + review on GitHub"),
}
app = build_a2a_app(
    "pr-gate-agent",
    "CodeGuardian PR Gate: deterministic approve/block policy.",
    SKILLS,
    ready_checks={"github_mcp": check_http("github_mcp_url")},  # GitHub is reached only via github-mcp
)
