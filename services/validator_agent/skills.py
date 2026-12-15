"""validator-agent skills."""

from common.contracts import ValidateInput
from services.validator_agent.agent import ValidationResult
from services.validator_agent.agent import validate_findings as _validate


async def validate_findings(inp: ValidateInput) -> ValidationResult:
    return await _validate(inp.repo, inp.candidates, set(inp.suppressed_fingerprints))
