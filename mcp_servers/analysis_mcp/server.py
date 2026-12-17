"""analysis-mcp: runs static analysers on a sandboxed repo and returns normalised Finding JSON.

Run:  python -m mcp_servers.analysis_mcp.server        (streamable HTTP on :8102/mcp)
Needs semgrep, bandit, pip-audit, gitleaks and ruff on PATH (bundled in the container image).
"""

from __future__ import annotations

import os

from mcp.server.fastmcp import FastMCP

from common.health import Readiness, check_tools
from mcp_servers.analysis_mcp.normalisers import tools as norm
from mcp_servers.safety import run_tool, safe_path

mcp = FastMCP(
    "analysis-mcp", host=os.environ.get("MCP_HOST", "127.0.0.1"), port=int(os.environ.get("PORT", 8102))
)


def _result(findings, run) -> dict:
    return {
        "findings": [f.model_dump(mode="json") for f in findings],
        "tool_ok": not run.timed_out and run.returncode in (0, 1),  # 1 = "issues found" for most tools
        "stderr": run.stderr[-1000:] if run.returncode not in (0, 1) else "",
    }


def _safe(fn, repo: str) -> dict:
    try:
        return fn(safe_path(repo))
    except Exception as exc:  # structured error instead of crashing the server
        return {"findings": [], "tool_ok": False, "stderr": f"{type(exc).__name__}: {exc}"}


@mcp.tool()
def run_bandit(repo: str) -> dict:
    """Run Bandit (Python security linter). Returns {findings: [Finding], tool_ok, stderr}."""

    def go(root):
        run = run_tool(["bandit", "-r", ".", "-f", "json", "-q", "-x", "./.venv,./tests"], cwd=root)
        return _result(norm.bandit(run.stdout, root), run)

    return _safe(go, repo)


@mcp.tool()
def run_semgrep(repo: str, config: str = "p/python") -> dict:
    """Run Semgrep with a registry ruleset or local rules file. Returns normalised findings."""

    def go(root):
        run = run_tool(
            ["semgrep", "scan", "--json", "--quiet", "--metrics=off", "--config", config, "."], cwd=root
        )
        return _result(norm.semgrep(run.stdout, root), run)

    return _safe(go, repo)


@mcp.tool()
def run_secret_scan(repo: str) -> dict:
    """Run Gitleaks on the working tree (no git history). Secrets are masked in evidence."""

    def go(root):
        run = run_tool(
            ["gitleaks", "detect", "--no-git", "--source", ".", "--report-format", "json",
             "--report-path", "-", "--no-banner", "--exit-code", "0"],
            # no --redact: the normaliser needs the raw value to mask it precisely. stdout stays in
            # this process (never logged or returned); only masked evidence leaves the server.
            cwd=root,
        )  # fmt: skip
        return _result(norm.gitleaks(run.stdout, root), run)

    return _safe(go, repo)


@mcp.tool()
def run_dependency_audit(repo: str, requirements: str = "requirements.txt") -> dict:
    """Run pip-audit on a requirements file WITHOUT installing anything (never runs repo code)."""

    def go(root):
        safe_path(requirements, root=root)
        run = run_tool(
            ["pip-audit", "-r", requirements, "--no-deps", "--disable-pip",
             "-f", "json", "--progress-spinner", "off"],
            cwd=root,
        )  # fmt: skip
        return _result(norm.pip_audit(run.stdout, root, requirements), run)

    return _safe(go, repo)


@mcp.tool()
def run_linter(repo: str) -> dict:
    """Run Ruff for bugs and code smells. Returns normalised findings."""

    def go(root):
        run = run_tool(
            ["ruff", "check", ".", "--output-format", "json", "--no-cache", "--exit-zero"], cwd=root
        )
        return _result(norm.ruff(run.stdout, root), run)

    return _safe(go, repo)


@mcp.tool()
def run_injection_scan(repo: str) -> dict:
    """Phase 18: find prompt-injection attempts aimed at AI reviewers. Returns {events: [{file_path, line,
    pattern}], findings: [], tool_ok}; never the matched text."""
    from mcp_servers.analysis_mcp.injection import scan_tree

    try:
        return {"findings": [], "events": scan_tree(safe_path(repo)), "tool_ok": True, "stderr": ""}
    except Exception as exc:
        return {"findings": [], "events": [], "tool_ok": False, "stderr": f"{type(exc).__name__}: {exc}"}


_readiness = Readiness({"analysers": check_tools("semgrep", "bandit", "pip-audit", "gitleaks", "ruff")})


@mcp.custom_route("/ready", methods=["GET"])
async def ready(_request):  # readiness: tools / workspace / credentials (common/health.py)
    return await _readiness.response()


@mcp.custom_route("/health", methods=["GET"])
async def health(_request):  # liveness probe for Docker / Container Apps (not an MCP tool)
    from starlette.responses import JSONResponse

    return JSONResponse({"status": "ok"})


if __name__ == "__main__":
    from common.telemetry import run_mcp_server

    run_mcp_server(mcp, "analysis-mcp")
