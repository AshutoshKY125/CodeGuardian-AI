# CodeGuardian AI: Document Summary

> Source: `CodeGuardian_AI_Capstone_Project_Document 1.docx` (v1.0, 14 Dec 2026, Beulix Solutions Pvt Ltd).
> A hands-on capstone guide for the Generative AI and Agentic AI programme.

## 1. What is being built

**CodeGuardian AI** is a multi-agent system on **Microsoft Azure** with two jobs:

1. **Repository scan.** Scan a whole repository and produce a review-ready report (HTML, PDF and JSON) of vulnerabilities, bugs, code smells and errors.
2. **Pull Request security gate.** Scan every PR diff and **approve it only when it has no blocking findings**. Otherwise block the merge.

The core design rule: **deterministic tools find the evidence, the LLM explains, prioritises and validates, and plain code makes the final gate decision.** The LLM must never invent a file path, line number or CVE.

## 2. Scope

| In scope | Out of scope |
|---|---|
| Python repositories (optional JavaScript) | Auto-fixing and auto-commit (stretch goal only) |
| Static analysis plus LLM reasoning | DAST and penetration testing |
| RAG knowledge base (OWASP, CWE, org standards) | Every programming language |
| GitHub PR integration (webhook, check run, review) | Multi-tenant billing and user management |
| Container deployment on Azure Container Apps | |
| Basic observability and evaluation | |

## 3. Success criteria

- **Recall ≥ 80%** of seeded defects (vulnerabilities ≥ 90%) and **≤ 20% false positives**.
- Every finding has a file, line range, evidence, severity, explanation, CWE or rule reference, and a fix.
- A PR with a seeded critical or major vulnerability is **blocked**. A clean PR is **approved** within the time limit (for example under 5 minutes).
- Every service runs from ACR images and is deployed by repeatable scripts.
- **No secrets in code or images.** Services use managed identity and Key Vault.

## 4. Architecture at a glance

All services run as containers in **one Azure Container Apps environment**. Only the Orchestrator has external ingress.

| Agent | Role | Built with |
|---|---|---|
| **Orchestrator** | Entry point (scan API and PR webhook). Plans, routes, retries, handles human approval, persists state. | LangGraph, checkpointer, A2A client |
| **Repo Scanner** | Static-analysis output plus LLM reasoning gives candidate findings | LangChain, repo/analysis MCP, RAG |
| **Code Validation** | Re-reads 30 to 60 lines around each finding. Confirms or rejects it, sets final severity and confidence, applies known false positives from memory. | LangChain, repo MCP, memory |
| **Report Generator** | Deduplicates, groups and explains findings, then builds the HTML/PDF/JSON report | Templates, Blob Storage |
| **Report Validation** | Checks evidence, that paths and lines exist, count consistency and duplicates. Mechanical checks run in Python; the LLM only makes judgement calls. | **Foundry Agent Service** (agent as a service) |
| **PR Gate** | Applies the deterministic gate policy and posts the check run and review | github-mcp, **Microsoft Agent Framework** track |

- **MCP servers (tools):** `repo-mcp` (clone, list, read by line range, search, hash), `analysis-mcp` (Semgrep, Bandit, pip-audit, Gitleaks, Ruff, normalised to Finding JSON), `github-mcp` (PR files and diff, check runs, reviews, comments), and an optional `report-mcp`.
- **A2A:** each agent is its own service with an agent card and skills (`scan_files`, `validate_findings`, `build_report`, `validate_report`, `decide_pr`, and so on). Calls are authenticated and correlated by `scan_id`.
- **Azure services:** Azure OpenAI (chat and embeddings), AI Search (hybrid RAG, plus a semantic-memory index), Cosmos DB (findings, feedback, runs), Blob Storage (reports), Key Vault with managed identity, ACR, App Insights and Log Analytics.

### Flows
- **Flow A: full scan.** Request → clone (repo-mcp) → scan → validate findings → build report → validate report → store in Blob and Cosmos → return the report link.
- **Flow B: PR gate.** Signed webhook → verify HMAC → check run set to *in_progress* → scan changed and affected files → validate → PR Gate policy → check run and review set to approve or request changes. A human override is possible and audited.

## 5. Key specifications

- **Finding schema** (Pydantic): `id, category, severity, title, file_path, start_line, end_line, evidence, explanation, rule_id, cwe, owasp, suggested_fix, confidence, validated`.
- **Categories:** vulnerability, bug, code_smell, error. **Severities:** critical, major, minor, info.
- **Gate policy (enforced in code, not by the LLM):**

| Condition | Decision |
|---|---|
| Any critical or major vulnerability, bug or error | **BLOCK** (check fails, request changes) |
| Only minor findings or smells | **APPROVE with warnings** |
| No findings | **APPROVE** |
| Scan failed, timed out, or report validation failed | **BLOCK (fail closed)** |
| Reviewer override | APPROVE (reason, user and time recorded in Cosmos) |

- **Memory:** short-term memory is LangGraph state plus a checkpointer (one thread per scan or PR). Long-term memory is findings history and feedback (false positives, suppressions) in Cosmos, partitioned by repo. Semantic memory is embeddings of confirmed findings in AI Search.
- **RAG:** OWASP Top 10, selected CWE entries, secure-coding guides, org standards and remediation pairs. Chunks are 500 to 800 tokens with 10 to 15% overlap. Search is hybrid with top-k of 4 to 6, and every explanation cites its source.
- **LangGraph:** nodes are `prepare_repo, scan, validate_findings, build_report, validate_report, decide_pr, publish, human_review, fail`. The report is rebuilt at most 2 times before the run fails. The scan fans out over file groups and the results are merged with a reducer.

## 6. The 14 implementation phases

| Stage | Phases | Outcome |
|---|---|---|
| 1. Foundation | 1 Azure resources · 2 Project skeleton | Resource group, AOAI deployments, shared `Finding` schema |
| 2. Tools and knowledge | 3 MCP servers · 4 RAG index | Tools testable in MCP Inspector. Retrieval works for 9 of 10 test queries. |
| 3. Single to multi-agent | 5 Scanner · 6 Validators · 7 Memory | Baseline recall, fewer false positives, suppression and "new/existing/fixed" tags |
| 4. Orchestration | 8 LangGraph · 9 A2A services | One governed workflow. All hops traced with one correlation id. |
| 5. PR gate and Microsoft platform | 10 PR gate · 11 Foundry and MAF | Bad PR blocked, clean PR approved. Foundry-hosted validator. MAF comparison. |
| 6. Ship | 12 Containerise and deploy · 13 Observability, hardening, eval · 14 Demo | Running on Azure, success criteria measured, 20-minute demo |

## 7. Report specification

The report has 9 sections: an executive summary, scope and method, findings overview, detailed findings, suppressed findings, dependency and secret scan, code quality, a prioritised set of recommendations, and the validation record, plus a raw-JSON appendix. It must be readable in 5 minutes.

## 8. Testing and evaluation

- **Test levels:** unit, tool, agent, workflow, integration, security and end to end.
- **Metrics:** recall, precision, report validity (100%), PR decision accuracy (100% on 10 PRs), gate latency, cost per scan.
- **Experiments:** at least 2 prompt versions and 2 retrieval settings (for example with and without RAG, top-k 3 vs 6).
- **Seeded repository:** at least 4 injection, 2 secrets, 2 deserialisation or crypto, 1 vulnerable dependency, 5 bugs and 10 smells, recorded in `ground_truth.csv`.

## 9. Security and Responsible AI

- **Prompt injection.** Repository content is untrusted data and the gate is decided by code.
- **Hallucinations.** Every finding needs evidence, and the validator checks that it exists.
- **Approval risk.** Rely on branch protection, a human override with an audit trail, and fail-closed behaviour.
- **Secrets and permissions.** Use managed identity and Key Vault, mask secrets, use read-only scan tokens, and keep agent ingress internal.
- **Running scanned code.** Never execute it. Run analysers in an isolated container.
- **Cost.** Set token budgets, iteration limits and timeouts.

## 10. Assessment (100 marks)

| Area | Marks |
|---|---|
| Scanning quality | 15 |
| Validation agents | 15 |
| Architecture and design | 10 |
| RAG and memory | 10 |
| LangChain and LangGraph | 10 |
| PR gate | 10 |
| Containerisation and deployment | 10 |
| Microsoft agent platform | 8 |
| Security and observability | 7 |
| Documentation and demo | 5 |

**Deliverables:** the system running on Azure, sample reports, the PR gate, a repository following Appendix A, an evaluation sheet, a design note (LangGraph vs MAF) and a 20-minute demo.
