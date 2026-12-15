"""Report Generator (Phase 6): validated findings -> Report draft (JSON) -> HTML/PDF -> Blob Storage."""

from __future__ import annotations

from collections import Counter
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape

from common.logging import mask_secrets
from common.models import Finding, Severity
from common.report import Report, ReportFinding

TEMPLATES = Path(__file__).parent / "templates"
_env = Environment(loader=FileSystemLoader(TEMPLATES), autoescape=select_autoescape(["html", "j2"]))


def _risk(counts: Counter) -> str:
    if counts["critical"]:
        return "critical"
    if counts["major"]:
        return "high"
    return "medium" if counts["minor"] else "low"


def build_report(
    *,
    scan_id: str,
    repo: str,
    ref: str,
    mode: str,
    findings: list[Finding],
    statuses: dict[str, str] | None = None,  # fingerprint -> new | existing
    fixed: list[str] | None = None,
    suppressed: list[dict] | None = None,
    meta: dict | None = None,
    defects_to_fix: list[str] | None = None,  # from a previous validation round
) -> Report:
    statuses = statuses or {}
    order = sorted(findings, key=lambda f: (-f.severity.rank, f.file_path, f.start_line))
    items = []
    for n, f in enumerate(order, 1):
        status = statuses.get(f.fingerprint, "new")  # look up BEFORE masking changes the evidence
        masked = f.model_copy(update={"id": f"CG-{n:04d}", "evidence": mask_secrets(f.evidence)})
        items.append(ReportFinding(finding=masked, status=status))
    sev = Counter(i.finding.severity.value for i in items)
    cat = Counter(i.finding.category.value for i in items)
    per_file = Counter(i.finding.file_path for i in items)
    ids = {s: [i.finding.id for i in items if i.finding.severity is s] for s in Severity}
    meta = meta or {}
    report = Report(
        scan_id=scan_id,
        repo=repo,
        ref=ref,
        mode=mode,
        model=meta.get("model", ""),
        prompt_version=meta.get("prompt_version", ""),
        tools=meta.get("tools", ["semgrep", "bandit", "pip-audit", "gitleaks", "ruff"]),
        files_scanned=meta.get("files_scanned", 0),
        files_skipped=meta.get("files_skipped", []),
        overall_risk=_risk(sev),
        summary_counts={s.value: sev.get(s.value, 0) for s in Severity},
        category_counts=dict(cat),
        change_counts={
            "new": sum(i.status == "new" for i in items),
            "existing": sum(i.status == "existing" for i in items),
            "fixed": len(fixed or []),
        },
        top_files=per_file.most_common(5),
        findings=items,
        suppressed=suppressed or [],
        fixed=fixed or [],
        recommendations={
            "fix_first": ids[Severity.CRITICAL],
            "fix_next": ids[Severity.MAJOR],
            "backlog": ids[Severity.MINOR] + ids[Severity.INFO],
        },
        limitations=meta.get("limitations", [])
        + (["Previous draft defects: " + "; ".join(defects_to_fix)] if defects_to_fix else []),  # fmt: skip
    )
    return report


def render_html(report: Report) -> str:
    return _env.get_template("report.html.j2").render(r=report)


def render_pdf(html: str) -> bytes | None:
    """Optional: needs WeasyPrint (+ its native libs). Returns None if unavailable."""
    try:
        from weasyprint import HTML  # type: ignore[import-not-found]
    except Exception:
        return None
    return HTML(string=html).write_pdf()


def publish(report: Report) -> dict:
    """Render and upload JSON/HTML/PDF to Blob Storage. Returns blob names."""
    from common.azure_clients import blob_service_client
    from common.config import get_settings

    s = get_settings()
    container = blob_service_client().get_container_client(s.report_container)
    html = render_html(report)
    files = {"json": (report.model_dump_json(indent=2), "application/json"), "html": (html, "text/html")}
    pdf = render_pdf(html)
    if pdf:
        files["pdf"] = (pdf, "application/pdf")
    from azure.storage.blob import ContentSettings

    out = {}
    for ext, (data, ctype) in files.items():
        name = f"{report.repo.replace('/', '_')}/{report.scan_id}/report.{ext}"
        container.upload_blob(
            name, data, overwrite=True, content_settings=ContentSettings(content_type=ctype)
        )
        out[ext] = name
    out["pdf_status"] = "ok" if pdf else "skipped (WeasyPrint not installed)"
    return out
