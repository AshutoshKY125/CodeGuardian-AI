"""validator-agent A2A service.  Run: uvicorn services.validator_agent.main:app --port 8202"""

from common.a2a_server import Skill, build_a2a_app
from common.contracts import ValidateInput
from common.health import check_aoai
from services.validator_agent.agent import ValidationResult
from services.validator_agent.skills import validate_findings

SKILLS = {"validate_findings": Skill(ValidateInput, ValidationResult, validate_findings)}
app = build_a2a_app(
    "validator-agent",
    "CodeGuardian Code Validation Agent: confirms or rejects findings.",
    SKILLS,
    ready_checks={"aoai": check_aoai},
)
