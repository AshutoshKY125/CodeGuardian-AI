---
name: mcp-server
description: Use when building or extending a CodeGuardian MCP server (repo-mcp, analysis-mcp, github-mcp, report-mcp), adding an MCP tool, or loading MCP tools into a LangChain agent.
---

# MCP servers

Agents reach tools **only** through MCP. Servers use `mcp.server.fastmcp.FastMCP` with the `streamable-http` transport and live in `mcp_servers/<name>/server.py`, each with its own Dockerfile.

## Tool inventory (keep names stable)
| Server | Tools |
|---|---|
| repo-mcp | `clone_repo, list_files, read_file(repo, path, start, end), search_code, get_file_hash` |
| analysis-mcp | `run_semgrep, run_bandit, run_dependency_audit, run_secret_scan, run_linter`, each returning `list[Finding]` JSON |
| github-mcp | `get_pr_files, get_pr_diff, create_check_run, update_check_run, submit_review, post_comment` |
| report-mcp (optional) | `save_report, get_report, list_reports` |

## Rules for every tool
- Give each tool a clear docstring (agents read it) and typed parameters, and return JSON-serialisable data.
- **Path safety** in repo-mcp: `p = (ROOT / path).resolve()` and reject unless `p == ROOT or ROOT in p.parents`. Add a unit test for `../../etc/passwd`.
- `read_file` returns lines prefixed with their numbers (`"42: code"`) so evidence can be checked.
- Clone into a sandboxed `/work/<scan_id>`, shallow (`--depth 1`), with no hooks. **Never run code from the repository.**
- Subprocess calls to scanners use an argument list (never `shell=True`), a timeout and size-capped output.
- Least privilege: repo-mcp and analysis-mcp hold no GitHub write credentials. github-mcp gets the GitHub App token from Key Vault.
- Return errors as structured results (`{"error": "..."}`) and do not crash the server.

## Local testing
```powershell
python mcp_servers/repo_mcp/server.py
```
```powershell
npx @modelcontextprotocol/inspector
```
Connect to `http://localhost:8000/mcp` and check that you can list files, read a line range, and that `run_bandit` returns valid Finding JSON on `evaluation/seeded_repo`.

## Using from LangChain
Load the tools with the MCP adapters (`langchain-mcp-adapters` `MultiServerMCPClient` with the `*_MCP_URL` config), then bind them to the agent next to `security_knowledge_search`. Check the current adapter API before writing code.
