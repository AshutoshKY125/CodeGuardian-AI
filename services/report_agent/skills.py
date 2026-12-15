"""report-agent skills: enrich (LLM writes explanation/fix only) then build the report."""

from common.contracts import BuildInput, BuildOutput
from services.report_agent.builder import build_report as _build
from services.report_agent.enrich import enrich


async def build_report(inp: BuildInput) -> BuildOutput:
    if inp.enrich_all:
        findings = await enrich(inp.findings)
    elif inp.enrich_fingerprints:
        findings = await enrich(inp.findings, only_fingerprints=set(inp.enrich_fingerprints))
    else:
        findings = inp.findings
    report = _build(scan_id=inp.scan_id, repo=inp.repo, ref=inp.ref, mode=inp.mode, findings=findings,
                    statuses=inp.statuses, fixed=inp.fixed, suppressed=inp.suppressed, meta=inp.meta,
                    defects_to_fix=inp.defects_to_fix)  # fmt: skip
    return BuildOutput(report=report, findings=findings)
