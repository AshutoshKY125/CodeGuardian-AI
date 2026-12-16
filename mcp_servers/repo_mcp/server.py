"""repo-mcp: read-only access to a sandboxed clone of a repository.

Run:  python -m mcp_servers.repo_mcp.server        (streamable HTTP on :8101/mcp)
"""

from __future__ import annotations

import hashlib
import os
import re
from urllib.parse import urlparse

from mcp.server.fastmcp import FastMCP

from common.health import Readiness, check_tools, check_writable
from mcp_servers.safety import WORK_ROOT, run_tool, safe_path

mcp = FastMCP(
    "repo-mcp", host=os.environ.get("MCP_HOST", "127.0.0.1"), port=int(os.environ.get("PORT", 8101))
)

MAX_FILE_BYTES = 1_000_000
SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", "dist", "build"}
_SCAN_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


@mcp.tool()
def clone_repo(repo_url: str, ref: str, scan_id: str) -> dict:
    """Shallow-clone an https Git repository at `ref` into the sandbox as `scan_id`.
    Hooks and submodules are disabled; the code is never executed."""
    if urlparse(repo_url).scheme != "https":
        return {"error": "only https repository URLs are allowed"}
    if not _SCAN_ID_RE.match(scan_id) or ref.startswith("-"):
        return {"error": "invalid scan_id or ref"}
    dest = safe_path(scan_id)
    if dest.exists():
        return {"error": f"workspace {scan_id} already exists"}
    WORK_ROOT.mkdir(parents=True, exist_ok=True)
    auth = _github_auth_args(repo_url)
    run = run_tool(
        ["git", *auth, "-c", "core.hooksPath=/dev/null", "-c", "protocol.file.allow=never", "clone",
         "--depth", "1", "--single-branch", "--no-tags", "--branch", ref, "--", repo_url, str(dest)],
        cwd=WORK_ROOT, timeout=180,
    )  # fmt: skip
    if run.returncode != 0:
        return {"error": "clone failed", "detail": run.stderr[-2000:]}
    # The commit actually checked out: a PR scan compares it with the PR head (fail closed on mismatch).
    head = run_tool(["git", "-C", str(dest), "rev-parse", "HEAD"], cwd=WORK_ROOT, timeout=30)
    commit = head.stdout.strip() if head.returncode == 0 else None
    return {"repo": scan_id, "files": len(list_files(scan_id, "**/*")), "commit": commit}


def _github_auth_args(repo_url: str) -> list[str]:
    """For github.com URLs, authenticate with an App/PAT token via an HTTP header (not in the URL)."""
    import base64

    u = urlparse(repo_url)
    if u.hostname != "github.com":
        return []
    try:
        from common.github_auth import token_for

        repo = u.path.strip("/").removesuffix(".git")
        tok = token_for(repo)
    except Exception:
        return []  # public repos still clone anonymously
    basic = base64.b64encode(f"x-access-token:{tok}".encode()).decode()
    return ["-c", f"http.https://github.com/.extraheader=AUTHORIZATION: basic {basic}"]


@mcp.tool()
def list_files(repo: str, pattern: str = "**/*.py") -> list[str]:
    """List files in a cloned repo matching a glob pattern (repository-relative POSIX paths)."""
    base = safe_path(repo)
    out = []
    for f in base.glob(pattern):
        rel = f.relative_to(base)
        if f.is_file() and not f.is_symlink() and not SKIP_DIRS.intersection(rel.parts):
            out.append(rel.as_posix())
    return sorted(out)


@mcp.tool()
def read_file(repo: str, path: str, start: int = 1, end: int = 200) -> dict:
    """Read lines start..end (1-based, inclusive) of a file. Each line is prefixed 'N: '."""
    f = safe_path(f"{repo}/{path}", root=WORK_ROOT)
    safe_path(path, root=safe_path(repo))  # also confine to this repo
    if not f.is_file() or f.stat().st_size > MAX_FILE_BYTES:
        return {"error": "file not found or too large"}
    lines = f.read_text(encoding="utf-8", errors="replace").splitlines()
    start, end = max(1, start), min(len(lines), end)
    text = "\n".join(f"{i}: {lines[i - 1]}" for i in range(start, end + 1))
    return {"path": path, "start": start, "end": end, "total_lines": len(lines), "text": text}


@mcp.tool()
def search_code(repo: str, pattern: str, glob: str = "**/*.py", max_results: int = 100) -> list[dict]:
    """Regex search across files; returns [{path, line, text}] (at most max_results)."""
    rx = re.compile(pattern)
    base = safe_path(repo)
    hits: list[dict] = []
    for rel in list_files(repo, glob):
        f = base / rel
        if f.stat().st_size > MAX_FILE_BYTES:
            continue
        for n, line in enumerate(f.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            if rx.search(line):
                hits.append({"path": rel, "line": n, "text": line[:300]})
                if len(hits) >= max_results:
                    return hits
    return hits


@mcp.tool()
def get_file_hash(repo: str, path: str) -> str:
    """SHA-256 of a file's bytes (used to cache analysis results by content)."""
    safe_path(path, root=safe_path(repo))
    return hashlib.sha256(safe_path(f"{repo}/{path}").read_bytes()).hexdigest()


_readiness = Readiness({"git": check_tools("git"), "workspace": check_writable(str(WORK_ROOT))})


@mcp.custom_route("/ready", methods=["GET"])
async def ready(_request):  # readiness: tools / workspace / credentials (common/health.py)
    return await _readiness.response()


@mcp.custom_route("/health", methods=["GET"])
async def health(_request):  # liveness probe for Docker / Container Apps (not an MCP tool)
    from starlette.responses import JSONResponse

    return JSONResponse({"status": "ok"})


if __name__ == "__main__":
    from common.telemetry import run_mcp_server

    run_mcp_server(mcp, "repo-mcp")
