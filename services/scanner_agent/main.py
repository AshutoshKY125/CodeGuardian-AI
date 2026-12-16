"""scanner-agent A2A service.  Run: uvicorn services.scanner_agent.main:app --port 8201"""

from common.a2a_server import Skill, build_a2a_app
from common.contracts import ScanInput
from common.health import check_aoai, check_search
from services.scanner_agent.agent import ScanResult
from services.scanner_agent.skills import scan_files

SKILLS = {
    "scan_files": Skill(ScanInput, ScanResult, scan_files, "Full or file-scoped scan -> ScanResult"),
    "scan_diff": Skill(ScanInput, ScanResult, scan_files, "PR scan of changed files -> ScanResult"),
}
app = build_a2a_app(
    "scanner-agent",
    "CodeGuardian Repo Scanner: static analysis + LLM review.",
    SKILLS,
    ready_checks={"aoai": check_aoai, "search": check_search},
)
