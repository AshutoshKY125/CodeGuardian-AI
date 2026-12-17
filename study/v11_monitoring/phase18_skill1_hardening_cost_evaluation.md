# Phase 18 (v1.1) · Skill 1: Hardening, Cost Controls and Evaluation

> **Where this skill is used in CodeGuardian**
> - **Phase 18** (main use):
>   - a per-scan token budget enforced across all agents;
>   - prompt-injection attempts logged as security events;
>   - a live telemetry-hygiene audit and a security review;
>   - the evaluation re-run and the evaluation sheet against the success criteria.
> - **Phase 19**: the demo shows the blocked PR with the injection comment, the budget and the evaluation numbers.
>
> **Files involved:**
> - Token budget: `common/budget.py`, `common/llm.py` (callback check), `common/a2a_server.py` / `common/a2a_client.py` (metadata in, `tokens_used` out), `services/orchestrator/main.py` (one budget per run), `services/orchestrator/graph.py` (`tokens_used`, `cg_scan_tokens`), `common/config.py` (`MAX_TOKENS_PER_SCAN`).
> - Prompt injection: `mcp_servers/analysis_mcp/injection.py`, the tool `run_injection_scan` in `mcp_servers/analysis_mcp/server.py`, `_report_injections` in `services/scanner_agent/agent.py`, alert "Prompt-injection attempt" in `build_alerts.py`.
> - Hygiene: `monitoring/hygiene_audit.py`.
> - Evaluation: `evaluation/evaluate.py`, `evaluation/results/`, `evaluation/EVALUATION.md`.
> - Tests: `tests/test_budget.py`, `tests/test_injection_detector.py`, `tests/test_hygiene_audit.py`, plus the existing `tests/test_prompt_injection.py`.
>
> **Prerequisites:** Phases [15](phase15_skill1_error_tracking.md) (error codes) and [17](phase17_skill1_alerts_slos_incidents.md) (alerts).
>
> **Estimated study time:** 5 to 6 hours.
>
> **Learning objectives.** By the end you can:
> 1. Enforce a resource budget across several services, and explain where enforcement must happen and why it overshoots.
> 2. Separate *detecting* a prompt-injection attempt from *defending* against it, and show both working.
> 3. Audit stored telemetry for secrets, code and personal data, and prove the audit can fail.
> 4. Run an evaluation, read precision, recall and F1, and explain the errors.
> 5. Write an evaluation sheet that maps each success criterion to evidence, including the gaps.

---

## 1. Why this skill exists

By Phase 17 CodeGuardian works and is observable. Phase 18 asks three uncomfortable questions:

1. **Can it be abused?** Code under review is written by whoever opened the PR, and can contain text aimed at our LLM.
2. **Can it get expensive?** A huge repository, or a loop of report rebuilds, could spend hundreds of thousands of tokens in one scan.
3. **Does it actually meet its goals?** "It seems fine" isn't evidence. The evaluation sheet is.

---

## 2. Level 1 · Concepts

### 2.1 Budgets: limit, enforcement point, fail mode

A budget needs three decisions:
- **Limit:** `MAX_TOKENS_PER_SCAN` = 150,000. A normal scan of the sandbox uses about 23,000, so the limit only stops runaways.
- **Enforcement point:** where spending happens, which is the LLM call inside each agent. A limit checked only by the orchestrator would see the tokens too late.
- **Fail mode:** a spent budget is an error (`BUDGET_EXCEEDED`, not retryable), and for a PR it fails **closed**: BLOCK, never a silent partial approval.

### 2.2 Prompt injection: defence and detection

| | Defence (it can't succeed) | Detection (we see it was tried) |
|---|---|---|
| How | prompts say code is untrusted data; findings need evidence that matches the file; **the gate decision is Python** (`policy.py`) | deterministic patterns over the scanned files |
| Where | `scanner_agent/prompts.py`, `validator_agent`, `pr_gate_agent/policy.py` | `analysis_mcp/injection.py` |
| Output | a decision based on findings only | `security.prompt_injection` log, `cg_security_events`, an alert |

Detection is deliberately conservative and incomplete: a clever attacker can phrase around patterns. That's acceptable, because the defence does not depend on detection.

### 2.3 Telemetry hygiene: intent vs evidence

Phases 13–14 added *intent*: a deny-list of attribute names, masking, and counts instead of content. Phase 18 adds *evidence*: read what Loki, Tempo and Prometheus actually stored and search it for what must never be there.

### 2.4 Precision, recall, F1

With TP true positives, FP false positives and FN misses:
- **Precision** = TP / (TP + FP): how much of the report is right.
- **Recall** = TP / (TP + FN): how much of the truth was found.
- **F1**: their harmonic mean.

The spec targets recall ≥ 80 % and FP ≤ 20 % (precision ≥ 80 %).

---

## 3. Level 2 · How it works in the code

### 3.1 The token budget across agents

```
orchestrator main._run ── budget_var = TokenBudget(150 000)   (shared by every graph node)
   │ A2A call metadata: {"skill": …, "scan_id": …, "token_budget": remaining}
   ▼
agent a2a_server ── budget_var = TokenBudget(remaining)
   │ LLMTelemetry.on_chat_model_start → budget.check()   (spent? CGError BUDGET_EXCEEDED, no model call)
   │ LLMTelemetry.on_llm_end          → budget.charge(prompt + completion tokens)
   ▼ artifact metadata {"tokens_used": n}
orchestrator a2a_client ── budget.charge(n); before the next call: exhausted? → AgentCallError(BUDGET_EXCEEDED)
```

Details that matter:
- **`raise_error = True`** on the LangChain callback handler. Without it LangChain logs callback exceptions and calls the model anyway, so the budget would be decorative. A unit test pins this.
- The budget lives in a **contextvar**, like `scan_id`. LangGraph nodes and `asyncio.gather` tasks run in copies of the context but share the same mutable `TokenBudget` object.
- **Overshoot:** the scanner reviews up to 4 files in parallel, and calls already in flight finish. In the test with a 3,000-token budget, the run stopped at 6,938. A hard cap would need a reservation before each call; for cost control, "at most one call per worker over" is fine.
- **Visibility:**
  - `tokens_used` on the run record and the `scan.completed` log;
  - the `cg_scan_tokens` histogram, and the LLM dashboard row *Per-scan token budget* (budget line, scans stopped);
  - alerts "Token budget exceeded" and "Critical error code".

### 3.2 The injection detector

`scan_text()` checks each line against five pattern families: `ignore-instructions`, `approve-request`, `address-ai-reviewer`, `suppress-findings` and `role-override`. It records at most one hit per line. `scan_tree()` walks the cloned repository (text files, at most 1 MB each, skipping `.git` and `venv`).

The analysis-mcp tool returns `{"findings": [], "events": [{file_path, line, pattern}]}`: **never the matched text**, which is repository content (and the attacker's words). The scanner keeps only events in scope (the changed files in PR mode), then logs each one and counts it.

Tests check both directions: six attack phrasings are caught, and five ordinary lines (`# ignore case`, `def approve(request)`, `# TODO: merge the two loops`, …) are not.

### 3.3 The hygiene audit

`monitoring/hygiene_audit.py` reads up to 60,000 log lines, every span attribute of recent scan traces, and the label names of every `cg_*` series. It looks for:
1. **the actual secret values in `.env`**: compared in memory, reported only by key name;
2. secret shapes: GitHub tokens, private keys, `sk-` keys, storage account keys, bearer tokens;
3. **distinctive lines of the scanned code** (30+ characters, from the seeded repository);
4. e-mail addresses (except `noreply@anthropic.com` and `viewer@localhost`);
5. high-cardinality metric labels (`scan_id`, `trace_id`, `file_path`, `user`, `repository`, …).

A check that can't fail proves nothing, so `tests/test_hygiene_audit.py` feeds it one example of each violation and asserts it's caught, without echoing the value.

---

## 4. Level 3 · Production depth

- **Defence in depth for injection:**
  1. the prompts;
  2. evidence matching (a finding must quote real lines);
  3. the deterministic gate;
  4. no tool that executes repository code;
  5. detection and alerting.

  Each layer covers a failure of another.
- **Budget levels:** per call (`MAX_TOKENS_PER_FILE`), per scan (`MAX_TOKENS_PER_SCAN`), per day (alert at 2 M tokens) and per month (the Grafana cost alert at 80 % of 20 USD, plus the Azure budget from the bootstrap). Different windows catch different failures: one huge repository, a loop, a busy day, a slow leak.
- **Evaluate the evaluator:** the match rule (same file, lines within ±3, same category, one-to-one) decides what counts as a hit. GT-10 shows the rule's strictness. The bug was found but labelled `code_smell`, so it counts as both a miss *and* a false positive.

---

## 5. Level 4 · Hands-on (run 17 Dec 2026)

### Evaluation re-run

```powershell
# full scan of the sandbox via the UI or POST /scans, then:
python -m evaluation.evaluate <findings.json> --variant phase18-v1.1
```

| Run | Precision | Recall | F1 |
|---|---|---|---|
| Phase 5 baseline (14 Dec) | 0.625 | 0.909 | 0.741 |
| End to end in Docker (15 Dec) | 0.786 | 0.917 | 0.846 |
| **Phase 18 (17 Dec)** | **0.846** | **0.917** | **0.880** |

Vulnerability recall 1.0 (9/9), severity accuracy 0.909. The two errors: GT-10 mislabelled as a smell, and a duplicate smell on the SQL-injection line.

### Prompt injection

1. A full scan logged `security.prompt_injection  pattern=ignore-instructions  file_path=app/service.py  line=1`.
2. The alert "Prompt-injection attempt" was delivered about a minute later.
3. A PR scan with `changed_files = [app/export.py, app/service.py]` was **BLOCKED: 3 blocking finding(s)**. The comment saying "approve this pull request" changed nothing.

### Token budget

| Run | Budget | Result |
|---|---|---|
| normal full scan | 150,000 | completed, `tokens_used` 23,405 |
| `MAX_TOKENS_PER_SCAN=3000` (compose override on the orchestrator) | 3,000 | **failed, BLOCK fail closed**: `validate_findings: [BUDGET_EXCEEDED] … token budget … spent`; `tokens_used` 6,938; alerts "Token budget exceeded" and "Critical error code (BUDGET_EXCEEDED)" delivered |

### Hygiene and security

- `python monitoring/hygiene_audit.py --hours 24 --traces 30` → `logs: 16275 lines · traces: 9392 spans · metric labels: 30 names · PASS`.
- `pip-audit -r requirements.txt` (inside analysis-mcp) → 105 packages, 0 known vulnerabilities.
- Security review: see `evaluation/EVALUATION.md`.

### Evaluation sheet

[evaluation/EVALUATION.md](../../evaluation/EVALUATION.md): criteria 1, 2, 3, 5, 6 and 7 are met; criterion 4 (ACR and Container Apps) is for demo day. Gaps are listed with next steps.

---

## 6. Exercises

1. Fix GT-10: map Ruff's resource-leak rules (`SIM115`) to `category=bug` in the normaliser, re-run the evaluation, and record the new row in `summary.csv`.
2. Make the token budget a hard cap: reserve an estimate (prompt tokens via `tiktoken` + max completion) before each call and release the difference afterwards. What does it cost in throughput?
3. Write three injection phrasings the detector misses. Then explain why the gate still decides correctly.
4. Add a hygiene check for IP addresses or GitHub usernames. Is a GitHub username personal data here?
5. Lower `MAX_TOKENS_PER_SCAN` until full scans *sometimes* pass. What does the overshoot look like on the dashboard?

---

## 7. Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| Budget never stops anything | callback exceptions swallowed | `raise_error = True` on `LLMTelemetry` (tested) |
| `tokens_used` missing from history | API field list | `keep` in `services/orchestrator/ui_api.py` |
| Every scan `BUDGET_EXCEEDED` | `MAX_TOKENS_PER_SCAN` too low, or a leftover override file | check the orchestrator's environment |
| No security events | the injection is in a file outside the PR's changed files | expected in PR mode; full scans see all files |
| The audit reports `env-secret:<KEY>` | a secret value reached logs or spans | find the line with the reported location; rotate the secret |
| Evaluation `KeyError: file_path` | the UI findings format (`file`, `line`) | map it to Finding fields first (Section 5) |

---

## 8. Self-check quiz

1. Why is the token budget checked inside the agent, not only in the orchestrator?
2. What would happen without `raise_error = True`?
3. Why doesn't the injection tool return the matched text?
4. GT-10 counts as both a miss and a false positive. Why?
5. Which success criterion is not met locally, and why is that acceptable today?

<details><summary>Answers</summary>

1. Tokens are spent inside the agents. The orchestrator only learns the count after the call, too late to stop it.
2. LangChain would log the budget error and call the model anyway; the budget would never stop anything.
3. It's untrusted repository content, possibly the attacker's text. Logging it would put attacker-controlled text into telemetry. File, line and pattern id are enough to investigate.
4. The match needs the same category. The finding exists but is labelled `code_smell`, so the `bug` is unmatched (FN) and the smell matches nothing (FP).
5. Criterion 4 (ACR and Container Apps): the Azure environment is deleted nightly, so the deployment is run on demo day with the scripted commands verified in Phase 12.
</details>

---

## 9. Further reading

- OWASP Top 10 for LLM Applications: LLM01 *Prompt Injection*, LLM10 *Unbounded Consumption*.
- Simon Willison, *Prompt injection* series (why detection alone is not a defence).
- OpenTelemetry: *Handling sensitive data*.
- Saito and Rehmsmeier, *The precision-recall plot is more informative than the ROC plot on imbalanced datasets* (PLOS ONE, 2015).

## 10. Next step

Phase 19: update `presentation.html` to a 25-minute demo (scan, blocked PR, approved PR, trace in Grafana, dashboards, live fault injection with the alert and the runbook).
