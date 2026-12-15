"""report-validator-agent skills."""

from common.contracts import ReportCheckInput
from services.report_validator_agent.checks import ReportValidation
from services.report_validator_agent.checks import validate_report as _check


async def validate_report(inp: ReportCheckInput) -> ReportValidation:
    return await _check(inp.report, inp.repo)
