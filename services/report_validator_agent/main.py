"""report-validator-agent A2A service.  Run: uvicorn services.report_validator_agent.main:app --port 8204"""

from common.a2a_server import Skill, build_a2a_app
from common.contracts import ReportCheckInput
from common.health import check_aoai
from services.report_validator_agent.checks import ReportValidation
from services.report_validator_agent.skills import validate_report

SKILLS = {"validate_report": Skill(ReportCheckInput, ReportValidation, validate_report)}
app = build_a2a_app(
    "report-validator-agent",
    "CodeGuardian Report Validation Agent.",
    SKILLS,
    ready_checks={"aoai": check_aoai},
)
