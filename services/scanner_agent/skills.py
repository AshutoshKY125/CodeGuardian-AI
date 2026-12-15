"""scanner-agent skills (pure functions over contracts; used by the A2A service and by local mode)."""

from common.contracts import ScanInput
from services.scanner_agent.agent import ScanResult, scan_repository


async def scan_files(inp: ScanInput) -> ScanResult:
    return await scan_repository(inp.repo, files=inp.files)
