"""report-agent A2A service.  Run: uvicorn services.report_agent.main:app --port 8203"""

from common.a2a_server import Skill, build_a2a_app
from common.contracts import BuildInput, BuildOutput
from common.health import check_aoai, check_search
from services.report_agent.skills import build_report

SKILLS = {"build_report": Skill(BuildInput, BuildOutput, build_report)}
app = build_a2a_app(
    "report-agent",
    "CodeGuardian Report Generator: explains findings and builds the report.",
    SKILLS,
    ready_checks={"aoai": check_aoai, "search": check_search},
)
