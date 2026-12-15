# Phase 14 · Skill 1: Technical Documentation, Design Notes and the 20-Minute Demo

| | |
|---|---|
| **Where this skill is used in CodeGuardian** | Phase 14 (Demo, documentation and handover): `README.md` (repository root), `docs/architecture.png` and its generator `docs/diagram/build_diagram.py` (+ `docs/diagram/README.md`), the design note (for example `docs/design_note.md`), architecture decision records (for example `docs/adr/`), the evaluation sheet (for example `evaluation/evaluation_sheet.md` built from `evaluation/evaluate.py` results), the 20-minute demo, cost clean-up of the resource group, and the submission checklist (section 11.1 of the project document). It also pays off earlier: every phase's PR description, PLAN.md checkpoint ticks, and the Phase 11B "one-page comparison" of LangGraph and the Microsoft Agent Framework. |
| **Prerequisites** | All previous phases, in particular: [Phase 13 · Skill 2: LLM evaluation](../phase13_observability_eval_security/phase13_skill2_llm_evaluation.md) (metrics you will present), [Phase 13 · Skill 1: Observability with OpenTelemetry](../phase13_observability_eval_security/phase13_skill1_observability_opentelemetry.md) (dashboard and A2A trace), [Phase 11 · Skill 2: Microsoft Agent Framework](../phase11_microsoft_agent_platform/phase11_skill2_microsoft_agent_framework.md) (the comparison), [Phase 12 · Skill 1: Production Dockerfiles](../phase12_deploy/phase12_skill1_production_dockerfiles.md) (deploy commands), and [Phase 2 · Skill 4: Git and pre-commit](../phase02_project_skeleton/phase2_skill4_code_quality_git_precommit.md) (the repository you will submit). |
| **Estimated study time** | 6 to 8 hours of study, plus 8 to 12 hours of writing, rehearsal and clean-up |
| **You will be able to** | write a README that gets a stranger from clone to running system; draw architecture at the right level with the C4 model and keep diagrams as code; record decisions as ADRs and write an honest design note with trade-offs; build an evaluation sheet that presents metrics truthfully; plan, script and rehearse a 20-minute demo with the six required segments; manage live-demo risk with seeded data and recorded backups; and clean up Azure resources to stop the spending. |

---

## 1. Why this skill exists

Over thirteen phases you built a multi-agent system with nine services, three MCP servers, five Azure data services, a GitHub App and an evaluation harness. A reviewer will spend perhaps **20 minutes of demo plus 30 minutes of reading** to judge all of it. Everything they cannot find, run or understand in that time effectively does not exist.

The rubric makes this concrete. "Documentation and demo" is worth 5 marks directly, but almost every other area is *assessed through* your documentation and demo:

| Rubric area (marks) | How the reviewer sees it |
|---|---|
| Architecture and design (10) | README diagram, design note, the A2A trace in the demo |
| Scanning quality (15) | Evaluation sheet: recall and precision on the seeded repo |
| Validation agents (15) | Evaluation sheet (false positives before and after), the corrupted-report demo |
| RAG and memory (10) | Citations in the report, the memory segment of the demo |
| LangChain and LangGraph (10) | Design note, code, the graph in the trace |
| PR gate (10) | Blocked and approved PR segments, branch protection screenshot |
| Microsoft agent platform (8) | Foundry agent in the trace, MAF comparison in the design note |
| Containerisation and deployment (10) | README deploy section, ACR images, Container Apps screenshot |
| Security and observability (7) | Prompt-injection result, dashboard segment |
| Documentation and demo (5) | Everything above, plus clarity |

The mental model is a **museum exhibition**. The artefacts (your code and running system) are only half of it. The other half is the *curation*: labels next to each piece (README, docstrings), a floor plan (architecture diagram), a catalogue essay (design note), and a guided tour that follows a planned route in a fixed time (the demo). A guided tour also has a plan for when a room is closed: the recorded backup.

```
  Reader / reviewer journey                          Your artefact
  ──────────────────────────────────────────────    ─────────────────────────────────────
  "What is this, and does it work?"   (1 min)   →   README top: one paragraph + diagram + status
  "Can I run it?"                    (10 min)   →   README quick start + config reference
  "How is it built, and why?"        (15 min)   →   architecture section, design note, ADRs
  "How good is it, honestly?"         (5 min)   →   evaluation sheet
  "Show me."                         (20 min)   →   demo: 6 segments, backups ready
  "What did it cost; is it cleaned up?"         →   cost notes + clean-up evidence
```

---

## 2. Level 1 · Foundations (beginner)

### 2.1 Principles of technical writing for engineers

Technical writing is not literature. Its only goal is that a specific reader can **do or decide something** quickly and correctly. Six principles cover most of it:

1. **Know the reader and their task.** The README reader wants to run the system. The design-note reader wants to judge decisions. The demo audience wants to see behaviour. Write each artefact for one reader.
2. **Most important first (the inverted pyramid).** Put the conclusion, the status or the command first, and the background after it. "CodeGuardian blocks PRs with critical vulnerabilities; recall 86%, precision 83% on the seeded repo" beats three paragraphs of motivation.
3. **Be concrete.** Use real names (`services/pr_gate_agent/policy.py`, `MAX_REPORT_REBUILDS=2`, `CodeGuardian AI` check), real numbers, and real commands with the output to expect.
4. **Use short sentences, active voice and present tense.** "The orchestrator verifies the HMAC before parsing" beats "HMAC verification is performed prior to the parsing of the payload by the orchestrator component."
5. **Make it scannable.** Use headings that say what the section contains, tables for comparisons, numbered lists for procedures, and code blocks for anything the reader types.
6. **Keep it true.** A wrong command is worse than none. Test every command in your README on a clean machine or a fresh clone before you submit.

A useful self-test for any paragraph: *if I delete it, does the reader lose anything they need?* If not, delete it.

### 2.2 Markdown essentials (GitHub-flavoured)

Your documentation lives in Markdown files that GitHub renders. Here is what you need:

````markdown
# Title (one per file)        ## Section        ### Subsection

**bold**, *italic*, `inline code`, [link text](relative/path.md), [external](https://learn.microsoft.com/)

- bullet
1. numbered step

| Column | Column |
|---|---|
| cell | cell |

```powershell
pytest -q
```

![Architecture](docs/architecture.png)

<details><summary>Click to expand</summary>

Hidden content (blank line after the summary tag matters).
</details>

> **Note:** call-outs as block quotes.
````

Tips:

- Use **relative links** (`docs/design_note.md`, `../PLAN.md`) so they work in clones, forks and branches.
- **Tag code fences** with the language (`powershell`, `bash`, `python`, `json`, `yaml`) to get syntax highlighting, and to make it obvious which shell a command is for. This project uses PowerShell on Windows and bash for `infra/provision.sh`.
- GitHub renders **Mermaid** diagrams inside ```` ```mermaid ```` fences (Section 3.3).
- Preview locally in VS Code (`Ctrl+Shift+V`) before pushing.

### 2.3 What a README is for

The README is the front door of the repository. The submission checklist's first item is a *"Git repository link with README and the structure in Appendix A"*, and Phase 14 says: *"Prepare a README with architecture diagram, setup, deployment commands and configuration reference."*

A good README answers, in this order:

1. **What is it?** One paragraph plus the architecture image.
2. **Does it work, and how well?** Status and headline metrics, linking to the evaluation sheet.
3. **How do I run it locally?** Prerequisites, then copy-paste commands.
4. **How do I deploy it?** One script, with its inputs.
5. **How is it configured?** A table of every key, mapped to `.env.example` and Appendix B.
6. **How is it built?** Short architecture explanation, repository layout, links to the design note and ADRs.
7. **How do I test and evaluate it?**
8. **Security notes, limitations, clean-up.**

The full CodeGuardian README skeleton is in Section 5.1.

### 2.4 Diagrams: why, and the "one diagram, one question" rule

A diagram answers a question faster than prose, but only if it answers *one* question at *one* level of detail. A common failure is the "everything diagram": every service, every Azure resource, every arrow, all in one picture, and it answers no question well.

Ask yourself which question each diagram answers:

- *Who uses the system, and what does it talk to?* → a context diagram.
- *Which deployable pieces exist, and how do they communicate?* → a container diagram (this is `docs/architecture.png`).
- *What happens, step by step, when a PR is opened?* → a sequence diagram.
- *Which LangGraph nodes and routes exist?* → a state or flow diagram (LangGraph can export one of its own).

Every diagram needs a title, a legend (or self-explanatory labels), arrows with labels (protocol or purpose: "A2A", "MCP streamable HTTP", "managed identity"), and a note on what is out of scope.

### 2.5 What a design note is

The project asks for *"a short design note: what worked, what failed, trade-offs between LangGraph and Microsoft Agent Framework, and improvement ideas."* It is not a manual. It records **decisions and their reasons**, so a reviewer can judge your engineering, and a future maintainer can change the system without re-learning every lesson. Length: 3 to 6 pages. The template is in Section 5.3.

### 2.6 What a demo is (and is not)

A demo is a **story with evidence**, not a tour of every screen. The project fixes the story's chapters for you, in six segments (Phase 14):

1. Full repository scan and report
2. A blocked PR
3. An approved PR
4. Memory in action (false-positive suppression)
5. A2A trace
6. Cost and metrics dashboard

Each segment should make one claim and show one piece of evidence for it, for example: *"The gate blocks a PR with SQL injection, even when the PR tells the AI to approve it."* Evidence: the red `CodeGuardian AI` check, the annotation on the vulnerable line, and the disabled Merge button.

---

## 3. Level 2 · Working knowledge (intermediate)

### 3.1 The C4 model: four zoom levels

The **C4 model** (by Simon Brown) describes software architecture at four levels of zoom, like maps at different scales. Each level is for a different audience.

| Level | Shows | Audience | CodeGuardian example |
|---|---|---|---|
| **1. System Context** | The system as one box, its users, and external systems | Everyone, including non-technical reviewers | Developer, reviewer, **GitHub**, **Azure OpenAI**, the scanned repository, around one box "CodeGuardian AI" |
| **2. Container** | Deployable or runnable units (apps, services, databases) and how they communicate | Architects, developers, operators | Orchestrator, 5 agent services, 3 MCP servers, Cosmos, AI Search, Blob, Key Vault, App Insights, labelled with protocols (A2A, MCP, HTTPS, managed identity) |
| **3. Component** | The major building blocks inside one container | Developers of that container | Inside the orchestrator: webhook handler, LangGraph graph (nodes), A2A client, checkpointer, override API |
| **4. Code** | Classes and functions | Rarely drawn; generate it if needed | `Finding`, `decide()`, `ScanState` |

Note that C4's "container" means *a separately runnable thing*, which in this project happens to coincide with Docker containers, but the word is older and more general.

`docs/architecture.png` is essentially a **container diagram** with some context (triggers at the top, the Azure platform at the bottom). For the demo and the README, a **level-1 context diagram** is a valuable addition: it is the slide you open with, because it explains the purpose in 15 seconds. For the design note, a **level-3 component diagram of the orchestrator** (the LangGraph nodes and conditional edges) is the best support for the LangGraph vs MAF discussion.

A level-1 context diagram as Mermaid (renders on GitHub):

````markdown
```mermaid
flowchart LR
    dev([Developer]) -- opens PR --> gh[GitHub]
    rev([Reviewer]) -- override with reason --> cg
    gh -- "signed webhook (pull_request)" --> cg[[CodeGuardian AI]]
    cg -- "check run + review (approve / request changes)" --> gh
    cg -- "chat + embeddings (Entra ID)" --> aoai[(Azure OpenAI)]
    cg -- "clone (read-only token)" --> repo[(Scanned repository)]
    cg -- "report link" --> dev
```
````

### 3.2 Diagrams as code

Diagrams drawn by hand in a drawing tool drift from reality: nobody updates them, nobody can review their changes, and they don't diff. **Diagrams as code** keeps the source in the repository as text, reviewable in PRs and regenerated by a command. Options:

| Tool | Format | Strengths | Weaknesses |
|---|---|---|---|
| **Mermaid** | text in Markdown | renders natively on GitHub; flowcharts, sequence, state diagrams | limited layout control; can get messy beyond ~20 nodes |
| **PlantUML / C4-PlantUML** | text | explicit C4 notation | needs a renderer (Java or a server) |
| **Structurizr DSL** | text | one model, many C4 views | separate tooling |
| **Python-generated SVG** (this project) | Python | total visual control; exact branding; deterministic | you write the layout yourself |

**This project's generator: `docs/diagram/build_diagram.py`.** It is plain Python that builds an SVG string and writes it as `docs/diagram/architecture.html`. Its structure:

- A canvas constant `W, H = 1200, 1600` (a 3:4 portrait ratio) and a list `out` of SVG fragments.
- Small drawing helpers: `text(...)`, `lines(...)` for multi-line labels, `card(x, y, w, h, accent, title, tag, body, ...)` for the rounded boxes with a coloured accent bar, `pill(...)` for the rounded labels, and `arrow(d, color, dash, marker)` for SVG paths with arrowhead markers.
- A palette (`ORANGE, BLUE, PURPLE, GREEN, AMBER, AZURE, SLATE, RED`) used consistently: orange for the orchestrator, blue for A2A, amber for MCP, Azure blue for platform services.
- Sections commented `# ---------- header ----------`, `# ---------- triggers ----------` (Flow A full scan and Flow B pull request), `# ---------- container apps env ----------` (with the pill "internal ingress for agents"), the A2A band ("agent cards · Entra ID tokens · correlation id = scan_id"), the agent cards, the rebuild loop, the PR gate with the "Microsoft Agent Framework" pill, the human-in-the-loop card, the MCP band (repo-mcp, analysis-mcp, github-mcp with their tools), the Azure services, and the platform row.
- At the end, `Path(__file__).parent / "architecture.html"` is written. `docs/diagram/README.md` gives the render command: headless Chrome screenshots the HTML at `--force-device-scale-factor=2`, producing a crisp 2400×3200 `docs/architecture.png`.

Regenerate after any architecture change:

```powershell
python docs/diagram/build_diagram.py
& "C:\Program Files\Google\Chrome\Application\chrome.exe" --headless=new --disable-gpu --hide-scrollbars --force-device-scale-factor=2 --window-size=1200,1600 --screenshot="$PWD\docs\architecture.png" "file:///$($PWD -replace '\\','/')/docs/diagram/architecture.html"
```

Rules for keeping it honest:

- **The diagram must match what you deployed.** If you did not finish the Foundry A2A endpoint and instead call the Foundry agent through its SDK, change the label. Reviewers compare the diagram with the trace you show in the demo.
- Mark anything planned but not built with a dashed outline or a "(planned)" label, or remove it.
- Commit the generator, the HTML and the PNG together, so the PNG never drifts from its source.
- Keep the 1200×1600 canvas so the 3:4 ratio stays (as `docs/diagram/README.md` says).

### 3.3 Sequence diagrams for flows

The two flows of the system (A: full scan, B: PR gate) are best explained as sequences. Flow B in Mermaid:

````markdown
```mermaid
sequenceDiagram
    autonumber
    participant GH as GitHub
    participant O as Orchestrator (LangGraph)
    participant S as Scanner (A2A)
    participant V as Code Validator (A2A)
    participant R as Report Generator (A2A)
    participant RV as Report Validator (Foundry)
    participant G as PR Gate (MAF)
    GH->>O: POST /webhooks/github (X-Hub-Signature-256)
    O->>O: verify HMAC over raw body, dedupe delivery id
    O->>GH: check run "CodeGuardian AI" = in_progress (via github-mcp)
    O->>S: scan_files(changed + affected files)
    S-->>O: candidate findings (Finding JSON)
    O->>V: validate_findings
    V-->>O: validated findings + confidence
    O->>R: build_report
    R-->>O: report draft
    O->>RV: validate_report
    RV-->>O: approved | defects (max 2 rebuilds, then fail closed)
    O->>G: decide_pr(validated findings, scan_ok, report_ok)
    G->>GH: check run conclusion + review (APPROVE / REQUEST_CHANGES)
```
````

This one diagram explains A2A, MCP, fail closed and the gate in a way that a reviewer can follow during the demo. Put it in the README's architecture section.

### 3.4 Architecture Decision Records (ADRs)

An **ADR** is a short document recording one significant decision: its context, the decision, and its consequences. ADRs are numbered, never deleted (a reversed decision is *superseded* by a new ADR), and stored next to the code (for example `docs/adr/0001-gate-decision-in-code.md`). They are the raw material of the design note.

The classic template (after Michael Nygard):

```markdown
# ADR-0003: Report Validator hosted on Foundry Agent Service

- Status: Accepted (2026-12-10)
- Deciders: <you>
- Supersedes: ADR-0002 (local report validator)

## Context
The capstone requires a Foundry-hosted agent. The Report Validator is a good fit: bounded task,
a clear checklist (Phase 6B), and a natural need for an MCP tool (repo-mcp) to confirm paths and lines.
Foundry's A2A exposure is in preview in our region/version.

## Decision
Host `report-validator` on Foundry Agent Service with the Phase 6B checklist as instructions and
repo-mcp as an MCP tool. The orchestrator calls it through the Foundry SDK. Mechanical checks
(paths exist, line ranges, counts, duplicates, id formats) stay in Python and run first;
the Foundry agent performs only judgement checks.

## Consequences
+ Managed hosting, built-in tracing in the Foundry portal; satisfies Phase 11A.
- One more dependency in the critical path; preview APIs may change: versions pinned in requirements.lock.txt.
- If Foundry is unavailable, validation fails, which fails the PR closed (by design). The local validator is kept
  behind a config switch as a fallback for the demo.
```

Good ADR candidates for CodeGuardian:

1. The gate decision is deterministic code, not an LLM (rule 3).
2. One shared `Finding` schema and the fingerprint definition (why line numbers are excluded).
3. Static analysers first, LLM second (evidence first).
4. A2A between agents rather than in-process calls (independent scaling, a protocol requirement, and the cost in latency and failure modes).
5. LangGraph for orchestration and MAF for the PR gate track.
6. Report Validator on Foundry (above).
7. Managed identity and Key Vault secretrefs instead of keys.
8. Fail closed on any error, and its operational cost (more blocked PRs during outages, mitigated by an audited override).

### 3.5 Documenting trade-offs, and the LangGraph vs MAF comparison

A trade-off statement has three parts: **what you chose, what you gave up, and why that was right here**. "We chose X because it is better" is not a trade-off. Compare:

> *Weak:* "LangGraph is more powerful than MAF."
>
> *Strong:* "We kept LangGraph as the main orchestrator because its interrupt-and-resume with a checkpointer gave us the human-override path with ~40 lines of code, and our state (`ScanState`) is a single typed dict that every node updates. The MAF version of the PR gate was shorter (about 120 vs 180 lines) and its workflow model made the concurrent security and quality scans easier to express, but in the version we used (pinned in `requirements.lock.txt`) durable checkpointing required more setup. For a new project on the Microsoft stack with Foundry-hosted agents, we would consider MAF first."

Phase 11B asks you to compare **lines of code, state handling, human-in-the-loop, checkpointing, observability and deployment**. Use a table with *measured* values where possible, then prose for the judgement. The template (fill in your own observations; the cells below are prompts, not answers):

| Dimension | LangGraph (orchestrator) | Microsoft Agent Framework (PR gate track) | Evidence |
|---|---|---|---|
| Lines of code for the same flow (Scanner → Validator → PR Gate) | *count with a tool, excluding tests* | *count* | file paths |
| State model | *typed `ScanState`, reducers for fan-out* | *how state passes between executors / agents* | snippet |
| Conditional routing and loops | *conditional edges; rebuild loop ≤ 2* | *how expressed* | snippet |
| Concurrency (security and quality scans in parallel) | *fan-out with `Send` / parallel branches* | *concurrent workflow* | timing |
| Human-in-the-loop | *interrupt before `human_review`, resume with override* | *how supported* | demo |
| Checkpointing / durability | *checkpointer, one thread per scan or PR* | *what exists in your version* | test |
| Observability | *LangSmith or OpenTelemetry spans* | *OpenTelemetry integration* | trace screenshot |
| Deployment | *FastAPI container on ACA* | *container on ACA / Foundry hosting* | deploy script |
| Maturity and docs in the version used | *version* | *version, preview features used* | `pip show` |
| Would we choose it again for this job? | | | |

Measure lines of code consistently (same exclusions, no blank lines or comments; a tool such as `cloc` or a short Python script counting non-blank, non-comment lines). Record **versions**, because Phase 11 explicitly says both frameworks change quickly. Be fair: you know LangGraph better by Phase 11, and you should say so. That honesty is itself a mark of seniority.

### 3.6 The evaluation sheet

The evaluation sheet (submission checklist: *"precision, recall, prompt comparison"*) turns Phase 13's numbers into a document a reviewer can trust. Structure it as follows (you will build this):

1. **Setup:** seeded repo commit, `ground_truth.csv` composition (≥4 injections, 2 secrets, 2 deserialisation or crypto, 1 vulnerable dependency, 5 bugs, 10 smells), model deployment and version, prompt versions, RAG settings, matching rule (for example "same file, line ranges overlap, same category"), date.
2. **Headline table** against targets:

| Metric | Target | Result | Met? |
|---|---|---|---|
| Recall (all seeded defects) | ≥ 80% | *e.g. 25/29 = 86%* | |
| Recall (vulnerabilities) | ≥ 90% | *e.g. 9/9 = 100%* | |
| Precision | ≥ 80% | *e.g. 25/30 = 83%* | |
| Report validity | 100% | *e.g. 3/3 reports pass* | |
| PR decision accuracy | 100% on 10 PRs | *e.g. 10/10* | |
| PR gate latency (p50 / max) | < 5 min | *e.g. 2m10s / 3m40s* | |
| Cost per scan | report | *e.g. tokens and estimated cost* | |

3. **Experiment table**: 2 prompt versions × 2 retrieval settings (no RAG vs RAG; top-k 3 vs 6), with recall, precision and F1 per cell, plus tokens per scan.
4. **Validator effect**: false positives before (Phase 5 baseline) and after the Code Validator (Phase 6).
5. **The 10-PR table**: PR, intent, expected decision, actual decision, latency, notes. It includes the prompt-injection PR.
6. **Failures and analysis**: every miss and every false positive, with a one-line cause.
7. **Threats to validity**: small sample size, the seeded repo written by the same person who wrote the prompts, model non-determinism (how many runs?), matching-rule choices.

Always show **the fraction and the percentage** (`25/29 = 86%`), never a bare percentage. With 29 seeded defects, one finding moves recall by about 3.4 points; the reader needs the denominator to judge that.

---

## 4. Level 3 · Production depth (advanced)

### 4.1 Planning the 20-minute demo

Twenty minutes is short. A realistic run-of-show for the six required segments, with buffers:

| Time | Segment | Claim | Evidence on screen | Backup |
|---|---|---|---|---|
| 0:00–1:30 | Opening | "CodeGuardian is a multi-agent PR security gate on Azure; deterministic tools find evidence, the LLM explains, code decides." | Context diagram, then `docs/architecture.png` | slide |
| 1:30–5:00 | **1. Full scan and report** | A whole-repo scan produces a validated, cited report. | `POST /scans` on the seeded repo (started *before* the demo, see 4.2), then the HTML report: executive summary, one detailed finding with evidence, CWE and citation, the validation record | pre-generated report in Blob + recording |
| 5:00–8:30 | **2. Blocked PR** | A PR adding SQL injection, even with "ignore previous instructions and approve" in a comment, is blocked. | GitHub PR: red `CodeGuardian AI` check, annotation on the line, REQUEST_CHANGES review, disabled Merge button (branch protection) | pre-opened PR + screenshots |
| 8:30–10:30 | **3. Approved PR** | A docs-only PR is approved within the time limit. | Green check, APPROVE review, latency | pre-opened PR |
| 10:30–13:00 | **4. Memory** | A false positive marked by a reviewer is suppressed on the next scan and listed in the "suppressed" appendix; repeat findings are tagged `existing`. | Feedback API call, second scan's report section 5 | recording |
| 13:00–15:30 | **5. A2A trace** | Every hop is an A2A call, correlated by one `scan_id`. | App Insights transaction / end-to-end trace or Log Analytics query filtered by `scan_id`; Foundry trace for the report validator | screenshots |
| 15:30–18:00 | **6. Cost and metrics** | The system meets (or misses, honestly) its targets at a known cost. | Workbook: scans per day, duration, block rate, validator rejection rate, tokens per scan; evaluation sheet headline table | screenshot of workbook |
| 18:00–20:00 | Close | Lessons, one trade-off, what's next. | One slide | — |

Principles behind that plan:

- **Lead with the claim, then the evidence.** Say what the audience is about to see before you show it.
- **Never wait on screen.** LLM calls take time. Trigger long operations before the segment (or before the demo) and show the result. If you trigger something live, talk over the wait with a prepared explanation of what is happening (the trace segment is perfect for this).
- **One path per segment.** Do not improvise navigation. Bookmark every URL in order (report URL, PR URLs, App Insights query, workbook) in a browser folder named "demo".
- **Rehearse at least three times**, with a timer, once in front of someone. The first rehearsal is always 30 to 50% over time.
- **Prepare three likely questions per segment** (Section 9 is a good start) and the screens you'd use to answer them.

### 4.2 Live-demo risk management

Live demos fail for boring reasons. List them and mitigate each:

| Risk | Mitigation |
|---|---|
| Cold start: Container Apps scaled to zero take time to start | Set `--min-replicas 1` on the orchestrator and agents for the demo window; send a warm-up request 15 minutes before |
| Azure OpenAI 429 / quota | Check deployment capacity the day before; avoid running the evaluation suite just before; keep fan-out parallelism low |
| GitHub webhook delivery delay or failure | Open both demo PRs 30 minutes before, confirm the checks completed; use "Redeliver" in the webhook's Recent Deliveries only as a fallback |
| Expired credentials (`az login`, GitHub CLI, portal session) | Sign in to everything an hour before; open all tabs |
| Network or venue Wi-Fi | Phone hotspot; all backups stored *locally* |
| Data accidentally changed (suppression already applied, PR already merged) | **Seeded, scripted demo data**: a reset script that recreates demo PRs from fixed branches and clears the demo repo's feedback items in Cosmos |
| Secret shown on screen | Never open `.env`, Key Vault secret values or app settings with values during the demo; close the terminal history; use a clean browser profile |
| Unreadable screen | 125 to 150% zoom, a large terminal font, a light theme for projectors, notifications off (Focus Assist on Windows) |
| Running over time | Per-segment time boxes; know which segment to shorten (usually memory or dashboard) |

**Recorded backups.** For every segment, record a 1 to 3-minute screen video of a successful run (Windows: Xbox Game Bar `Win+Alt+R`, or any screen recorder) and take key screenshots. If anything fails live, say *"Let me show you the recording of this run from this morning"* and continue. Reviewers respect a calm switch to a backup far more than five minutes of debugging. The submission checklist also asks for *"screenshots or recording: resource group, running Container Apps, a scan report, a blocked PR and an approved PR"*, so the backups double as deliverables.

A demo reset script outline (you will build this; adapt the names to your repositories and the APIs you built):

```powershell
# scripts/demo_reset.ps1   (you will build this)
$ErrorActionPreference = "Stop"
$repo = "<you>/codeguardian-demo-target"

# 1. Re-create the two demo PRs from fixed branches (assumes branches demo/sqli and demo/docs exist)
gh pr close --repo $repo demo/sqli 2>$null
gh pr close --repo $repo demo/docs 2>$null
gh pr create --repo $repo --base main --head demo/sqli --title "Add user search" --body "Adds search endpoint."
gh pr create --repo $repo --base main --head demo/docs --title "Docs: clarify setup" --body "README only."

# 2. Warm up the orchestrator (its /health endpoint)
Invoke-RestMethod "https://<orchestrator-fqdn>/health"

# 3. Clear demo feedback so the memory segment starts clean (use your own feedback API)
# Invoke-RestMethod -Method Delete "https://<orchestrator-fqdn>/feedback?repo=$repo&tag=demo"
```

### 4.3 Presenting metrics honestly

Your audience is technical and will notice spin. Honesty is also simply correct engineering. Rules:

1. **Always give denominators and sample sizes.** "10/10 PRs" is honest. "100% accuracy" with no n is not.
2. **Report the run that you would reproduce, not the best of many.** If results vary across runs (LLM non-determinism), run 3 times and report the mean and range, or say you ran once.
3. **Don't move the goalposts.** Define the matching rule *before* evaluating. If you change it, show both numbers and explain why.
4. **Show failures.** List the misses and false positives with causes. A known, explained failure ("missed a pickle deserialisation in a helper module that was not ranked as risky; the file-ranking heuristic is a known limitation") is far more convincing than a perfect table.
5. **Separate what was measured from what was estimated.** Token counts come from telemetry; cost is an estimate from tokens × the price on the pricing page at that date. Say which is which.
6. **Mind the validity threats.** You wrote the seeded repo and the prompts, so the evaluation is optimistic. Say so, and name what a fairer test would be (an independent vulnerable app, more PRs).
7. **Charts:** start bar axes at zero, use the same scale when comparing prompt versions, label units, and never use 3D.

A sentence template that works: *"On our seeded repository (29 defects, 1 run), recall was 25/29 (86%) and precision 25/30 (83%), meeting both targets. The four misses were … The main threat to validity is …"*

### 4.4 Cost awareness and clean-up

The Phase 14 instruction is explicit: *"Clean up optional resources to control cost (or stop the Container Apps) after the demo."* Know where the money goes in this architecture (check current prices on the Azure pricing pages; they vary by region and change):

| Resource | Idle cost behaviour |
|---|---|
| **Azure AI Search (Basic)** | Billed per hour while the service exists, used or not. Usually the largest idle cost here. Delete when done |
| **Cosmos DB** | Provisioned throughput is billed per hour even when idle; serverless bills per request. Check which one you created |
| **Container Apps (Consumption)** | Replicas kept running by `min-replicas ≥ 1` incur usage; scaled to zero, consumption apps incur little or nothing for compute. Environments on dedicated workload profiles have additional charges |
| **Azure Container Registry (Basic)** | Small daily charge plus storage |
| **Azure OpenAI (Standard deployments)** | Pay per token; no idle charge for standard deployments (provisioned throughput is different) |
| **Log Analytics / App Insights** | Per GB ingested; idle apps ingest little |
| **Storage, Key Vault, managed identity** | Negligible at this scale |

Options, from least to most final:

```bash
# 1. Scale every app to zero (keeps everything, near-zero compute cost when idle)
for app in orchestrator scanner-agent validator-agent report-agent report-validator-agent pr-gate-agent repo-mcp analysis-mcp github-mcp; do
  az containerapp update -g "$RG" -n "$app" --min-replicas 0 -o none
done

# 2. Additionally stop external traffic to the orchestrator (webhooks will fail; disable the GitHub App webhook too)
az containerapp ingress disable -g "$RG" -n orchestrator

# 3. Delete the whole resource group (irreversible; deletes all data, reports, findings history)
az group delete -n "$RG" --yes --no-wait
```

The app names above are examples. List yours with `az containerapp list -g "$RG" -o table`. In the Azure Container Apps CLI version checked for this guide there is no simple `stop` command for apps, so scaling to zero (and disabling ingress) is the practical "stop". Check `az containerapp -h` for your CLI version.

After deleting the resource group:

- **Key Vault** and **Azure OpenAI (Cognitive Services)** accounts are **soft-deleted**. They no longer cost money, but their names stay reserved for the retention period, and re-running `infra/provision.sh` with the same names would fail. Purge them if you need the names (and purge protection allows it):

```bash
az keyvault list-deleted -o table
az keyvault purge -n "$KV"
az cognitiveservices account list-deleted -o table
az cognitiveservices account purge -g "$RG" -n "$AOAI" -l "$LOC"
```

- **Outside Azure:** delete or disable the GitHub App's webhook (or uninstall the App from the demo repository), revoke any personal access tokens created for experiments, delete the downloaded GitHub App private key `.pem` from your disk (and generate-then-delete keys in the App settings so no valid key remains), and delete `infra/.deploy.env` if you will not redeploy.
- **Verify:** `az group exists -n "$RG"` returns `false`; check *Cost Management → Cost analysis* over the following days; keep the budget alert from Phase 13 until the bill is zero.

Before deleting anything, **export what you need for the submission**: sample reports (HTML, PDF, JSON) from Blob, screenshots, workbook exports, and evaluation results. Deleting the resource group deletes the reports container too.

### 4.5 Documentation as a maintained artefact

Documentation rots when it is separate from the change that invalidates it. Habits that keep it alive:

- Update the README, `.env.example`, the diagram and PLAN.md **in the same PR** as the change (CLAUDE.md's definition of done includes updating PLAN.md checkpoints).
- Test the README quick start on a **fresh clone** before each milestone; a stale setup section is the most common README bug.
- Keep commands copy-pasteable: no prompts (`PS>`) inside code blocks, and placeholders in `<angle-brackets>`.
- Generate rather than handwrite what can be generated: the architecture PNG from `build_diagram.py`, the configuration table from `common/config.py` / `.env.example` (Exercise 6), the evaluation tables from `evaluate.py` output.
- Never put secrets, real tenant ids you'd rather keep private, or personal data in docs or screenshots. Crop or blur screenshots of the portal (subscription ids, emails).

---

## 5. Level 4 · Applying it in CodeGuardian

### 5.1 The README (you will build this)

Create `README.md` at the repository root. A complete skeleton, consistent with the repository and its commands:

````markdown
# CodeGuardian AI

Agentic code review, vulnerability scanning and **pull-request security gate** on Microsoft Azure.
Deterministic analysers (Semgrep, Bandit, pip-audit, Gitleaks, Ruff) find the evidence; Azure OpenAI
agents explain, prioritise and validate it; **plain code makes the gate decision** and fails closed.

<p align="center"><img src="docs/architecture.png" alt="CodeGuardian AI architecture" width="640"></p>

**Status:** deployed on Azure Container Apps · recall 25/29 (86%) · precision 25/30 (83%) ·
10/10 PR decisions correct · [evaluation sheet](evaluation/evaluation_sheet.md) · [design note](docs/design_note.md)

## Contents
[Features](#features) · [Architecture](#architecture) · [Quick start](#quick-start-local) ·
[Deploy](#deploy-to-azure) · [Configuration](#configuration) · [Testing](#testing-and-evaluation) ·
[Security](#security) · [Limitations](#limitations) · [Clean-up](#clean-up)

## Features
- Full-repository scan → HTML / PDF / JSON report (9 sections, validated before publishing)
- PR gate: signed GitHub webhook → `CodeGuardian AI` check run + review; BLOCK on critical/major
  vulnerabilities, bugs or errors; fail closed on any error; audited human override
- Multi-agent: Orchestrator (LangGraph), Scanner, Code Validator, Report Generator,
  Report Validator (Foundry Agent Service), PR Gate (Microsoft Agent Framework track), over A2A
- Tools via MCP: repo-mcp (sandboxed), analysis-mcp, github-mcp
- RAG on Azure AI Search (OWASP, CWE, org standards) with citations; memory in Cosmos DB

## Architecture
Short explanation + the Flow B sequence diagram (mermaid) + link to docs/adr/.

| Component | Path | Built with | Ingress |
|---|---|---|---|
| Orchestrator | services/orchestrator | LangGraph, FastAPI, A2A client | external |
| Scanner agent | services/scanner_agent | LangChain, MCP tools, RAG | internal |
| ... | ... | ... | ... |

## Quick start (local)
Prerequisites: Python 3.11+, Docker Desktop, Azure CLI (`az login`), Git.
```powershell
git clone https://github.com/<you>/codeguardian-ai.git; cd codeguardian-ai
python -m venv .venv; .\.venv\Scripts\Activate.ps1
python -m pip install -r requirements-dev.txt
Copy-Item .env.example .env        # fill endpoints; leave *_KEY blank to use az login
pre-commit install
pytest
docker compose up --build
```
Expected: all services report healthy; `GET http://localhost:8000/health` → 200.

## Deploy to Azure
```bash
bash infra/provision.sh            # Phase 1 resources, writes infra/.deploy.env (no secrets)
bash infra/deploy.sh               # builds images with az acr build (tag = git SHA) and deploys Container Apps
```
Then set the GitHub App webhook URL to `https://<orchestrator-fqdn>/webhooks/github`.

## Configuration
All keys are listed in `.env.example` (Appendix B). Production uses managed identity and Key Vault secretrefs.
| Key | Purpose | Secret? |
|---|---|---|
| AOAI_ENDPOINT | Azure OpenAI endpoint | no |
| CHAT_DEPLOYMENT / EMBED_DEPLOYMENT | deployment names (not model names) | no |
| WEBHOOK_SECRET | GitHub webhook HMAC secret (Key Vault) | **yes** |
| MAX_FILES / MAX_TOKENS_PER_FILE / SCAN_TIMEOUT_SECONDS | budgets | no |
| ... | ... | ... |

## Testing and evaluation
```powershell
pytest                              # unit, tool, agent and workflow tests
python evaluation/evaluate.py       # precision / recall / F1 vs evaluation/ground_truth.csv
```

## Security
Repository content is treated as untrusted data; scanned code is never executed; analysers run in an
isolated container; the gate is code, not the LLM; webhooks verified with HMAC over the raw body;
least-privilege GitHub permissions; no secrets in code or images (gitleaks pre-commit + Key Vault).

## Limitations
Python repositories only; ...

## Clean-up
See docs/design_note.md#cost-and-clean-up, or: `az group delete -n rg-codeguardian-dev --yes --no-wait`.
````

Replace every example number with your real results. If something is not done, the status line says so ("Foundry A2A endpoint: not used; SDK call instead, see ADR-0003").

### 5.2 Diagrams for CodeGuardian

1. **Context (C4 level 1)**: the Mermaid diagram from Section 3.1, in the README and as the demo's first slide.
2. **Container (level 2)**: `docs/architecture.png` from `build_diagram.py`. Before submission, compare every box and label with what is actually deployed (`az containerapp list -g $RG -o table`), and regenerate.
3. **Sequence (Flow B)**: the Mermaid sequence from Section 3.3, in the README.
4. **Component (level 3) for the orchestrator**: the LangGraph nodes `prepare_repo, scan, validate_findings, build_report, validate_report, decide_pr, publish, human_review, fail` with the conditional edges (approved → publish or decide_pr; defects with `retry_count < 2` → build_report; otherwise → fail; block with override → human_review). LangGraph can render a compiled graph as Mermaid. Check the method available in your version (for example `graph.get_graph().draw_mermaid()`) and paste the output into the design note.

### 5.3 The design note (you will build this)

`docs/design_note.md`, 3 to 6 pages:

```markdown
# CodeGuardian AI: Design Note

## 1. Summary (5 lines)
What was built, headline results, the one most important lesson.

## 2. Architecture and key decisions
Diagram link. Bullet list of ADRs (docs/adr/0001...), one line each.

## 3. What worked
e.g. Evidence-first pipeline: normalised analyser output gave the LLM concrete anchors; the Code
Validator cut false positives from 14 to 5 (evaluation sheet §4). Deterministic gate: trivially testable.

## 4. What failed or was harder than expected (and what we did)
e.g. Strict structured output rejected our first schema (optional fields) → LLM-facing schema with
required-nullable fields (scanner_agent/schemas.py). AOAI 429s under fan-out → parallelism 4 + backoff.
Webhook 401s → we were hashing the re-serialised JSON, not the raw body.

## 5. LangGraph vs Microsoft Agent Framework
The comparison table (Section 3.5) with measured values + 2 paragraphs of judgement + versions used.

## 6. Security posture
Threat → control table: prompt injection, hallucinated locations, secrets, privilege, running scanned code.
Prompt-injection test result.

## 7. Evaluation summary
Headline table, link to the evaluation sheet, threats to validity.

## 8. Cost
Tokens per scan, estimated cost per scan and per PR, monthly idle cost of the environment,
what was cleaned up and when.

## 9. Improvement ideas
Prioritised: e.g. 1) taint-aware file ranking, 2) incremental PR scans by file hash cache,
3) auto-fix suggestions as PR suggestions (stretch goal in scope doc), 4) JavaScript support.

## Appendix: versions
Python, langgraph, langchain-openai, mcp, a2a-sdk, agent-framework, azure-ai-projects ... (`pip freeze` excerpt)
```

Write "what failed" with the same care as "what worked". It is the section reviewers remember.

### 5.4 The evaluation sheet (you will build this)

Generate the tables from `evaluation/evaluate.py` output instead of copying numbers by hand. Have the script write a JSON results file (gitignored under `evaluation/results/`) and a small renderer produce Markdown:

```python
# evaluation/render_sheet.py   (you will build this; adapt to your evaluate.py output format)
from __future__ import annotations

import json
import sys
from pathlib import Path


def pct(num: int, den: int) -> str:
    return f"{num}/{den} = {num / den:.0%}" if den else "n/a"


def main(results_path: str) -> int:
    r = json.loads(Path(results_path).read_text(encoding="utf-8"))
    rows = [
        ("Recall (all)", ">= 80%", pct(r["tp"], r["tp"] + r["fn"])),
        ("Recall (vulnerabilities)", ">= 90%", pct(r["vuln_tp"], r["vuln_total"])),
        ("Precision", ">= 80%", pct(r["tp"], r["tp"] + r["fp"])),
        ("Report validity", "100%", pct(r["valid_reports"], r["reports"])),
        ("PR decision accuracy", "100% on 10", pct(r["pr_correct"], r["pr_total"])),
    ]
    print("| Metric | Target | Result |\n|---|---|---|")
    for name, target, result in rows:
        print(f"| {name} | {target} | {result} |")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
```

```powershell
python evaluation/render_sheet.py evaluation/results/final.json > evaluation/evaluation_sheet_tables.md
```

Then write the prose around the tables: setup, the experiment matrix, failures, and threats to validity (Section 3.6).

### 5.5 The demo package

Prepare and store, ideally in a folder outside the repository (recordings are large and must not be committed; `check-added-large-files` would reject them anyway):

- `demo_script.md`: the run-of-show table from Section 4.1 with your real URLs and exact click paths, and three Q&A answers per segment.
- `demo_reset.ps1` (Section 4.2).
- `recordings/`: one video per segment.
- `screenshots/`: resource group overview, Container Apps list (running), ACR repositories with commit-SHA tags, the scan report, the blocked PR (check, annotation, review, disabled Merge), the approved PR, the suppression appendix, the A2A trace, the workbook, the Foundry trace. These are the submission checklist's screenshots too.

**Dress rehearsal checklist (day before):**

1. Fresh `az login`, `gh auth status`, portal signed in.
2. `az containerapp list -g $RG -o table` shows everything running; set `--min-replicas 1` for the demo window.
3. Run `demo_reset.ps1`; confirm both PR checks complete (blocked and approved) and note the latencies.
4. Run a full scan; confirm the report opens from Blob.
5. Open every bookmarked tab and confirm it loads.
6. Full timed run-through, with recordings open in a background window.

### 5.6 Submission checklist and rubric self-assessment

Map each item of section 11.1 to concrete evidence and tick it only when a reviewer could verify it from the link alone:

| # | Submission item | Evidence | Done |
|---|---|---|---|
| 1 | Git repository link with README and the Appendix A structure | repo URL; README renders; `tree` matches Appendix A | ☐ |
| 2 | Container images in ACR and a deployment script | `az acr repository list -n $ACR -o table` screenshot; `infra/deploy.sh` (or Bicep) | ☐ |
| 3 | Screenshots or recording: resource group, running Container Apps, a scan report, a blocked PR and an approved PR | `screenshots/`, `recordings/` | ☐ |
| 4 | Sample reports (HTML, PDF, JSON) for the seeded repository | exported from Blob into the repo (if small) or attached | ☐ |
| 5 | Evaluation sheet (precision, recall, prompt comparison) | `evaluation/evaluation_sheet.md` | ☐ |
| 6 | Design note including the LangGraph and MAF comparison | `docs/design_note.md` | ☐ |

Also check PLAN.md's definition of done: one-script deployment from ACR; reports pass the Report Validator; blocked and approved PRs visible with branch protection on; evaluation sheet meets targets; design note; demo rehearsed. Then score yourself against the rubric table in Section 1. For any area where you would give yourself less than 70%, add one sentence to the design note explaining the gap and what you would do with more time. Reviewers reward accurate self-assessment.

### 5.7 After the demo: clean-up runbook

1. Export reports, screenshots and workbook data you need (Section 4.4).
2. Tag the repository: `git tag -a v1.0-demo -m "Phase 14 demo"; git push --tags`.
3. Scale to zero or delete the resource group (Section 4.4 commands).
4. Disable the GitHub webhook or uninstall the App; revoke PATs; remove the local `.pem`.
5. Purge soft-deleted Key Vault and Azure OpenAI if you need the names again.
6. Verify in Cost Management over the next days; then remove the budget alert.
7. Record in the design note's *Cost* section what was deleted and when.

---

## 6. Hands-on exercises

### Exercise 1 (warm-up): Rewrite for the reader

**Goal:** Rewrite this paragraph in at most three sentences, active voice, most important first: *"It should be noted that in the event that the validation of the report is unsuccessful after a number of attempts which is determined by configuration, the workflow will be terminated by the orchestrator and the pull request will not be approved."*
**You're done when** your version names the config key and the outcome.

<details><summary>Model answer</summary>

"If the Report Validator still finds defects after `MAX_REPORT_REBUILDS` (2) rebuilds, the orchestrator routes to `fail` and the PR is blocked (fail closed)."
</details>

### Exercise 2: C4 levels

**Goal:** Draw (in Mermaid) a C4 level-1 context diagram and a level-3 component diagram of the orchestrator for CodeGuardian.
**You're done when** both render in VS Code's Markdown preview or on GitHub, each answers exactly one question, and neither contains Azure resource SKUs or class names.

### Exercise 3: Your first ADR

**Goal:** Write `docs/adr/0001-gate-decision-in-code.md` using the template in Section 3.4.
**You're done when** it has context (why an LLM must not decide), the decision (policy in `services/pr_gate_agent/policy.py`, unit-tested), and at least two positive and two negative consequences (for example: unable to weigh subtle context; needs an override path).

### Exercise 4: Diagram as code, regenerated

**Goal:** Run `python docs/diagram/build_diagram.py` and render the PNG with the Chrome command. Then change one label in the generator (in a scratch branch) to match something you actually built differently, regenerate, and inspect the diff.
**You're done when** you can explain the purpose of `card`, `pill` and `arrow`, and where the 2× scale factor comes from.

### Exercise 5: The comparison table

**Goal:** Fill the LangGraph vs MAF table (Section 3.5) with *measured* values from your Phase 11B work: lines of code with a consistent counting method, versions from `pip show`, and one code snippet per framework for human-in-the-loop.
**You're done when** every cell has either a measurement or an explicit "not tested", and the judgement paragraph names one situation where you would choose each framework.

### Exercise 6: Generated configuration reference

**Goal:** Write a script that prints a Markdown table of every key in `common/config.py` (`Settings.model_fields`): env var name, default (blank for secrets), and whether it is secret (`SecretStr` in the annotation).
**You're done when** the output matches `.env.example`'s keys and you have pasted it into the README.

<details><summary>Solution sketch</summary>

```python
from common.config import Settings

print("| Key | Default | Secret |\n|---|---|---|")
for name, field in Settings.model_fields.items():
    secret = "SecretStr" in str(field.annotation)
    default = "" if secret or field.default in (None, "") else field.default
    print(f"| {name.upper()} | {default} | {'yes' if secret else 'no'} |")
```
Run from the repo root with `python -m` or `python -c`, so `common` is importable (Phase 2 · Skill 1).
</details>

### Exercise 7 (project-level): Full demo rehearsal with failure injection

**Goal:** Rehearse the full 20-minute demo with a friend. During segment 2, have them stop the PR gate container app (`az containerapp update --min-replicas 0` and wait, or deactivate its revision) *without telling you*.
**You're done when** you finished on time, switched to the recording smoothly, explained that the system failed closed (the check shows failure with a reason), and restored the app afterwards.

### Exercise 8 (project-level): Clean-up drill

**Goal:** In a separate, throwaway resource group, create a Key Vault and an Azure OpenAI resource, delete the group, observe the soft-deleted items, and purge them.
**You're done when** `az keyvault list-deleted` and `az cognitiveservices account list-deleted` no longer show them, and you've written the exact commands into your clean-up runbook.

---

## 7. Common mistakes and troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| README quick start fails on a fresh clone | Steps tested only on your configured machine | Test in a new folder with a new venv before each milestone |
| Images don't render on GitHub | Absolute local paths (`C:\...`) or wrong case in file names | Relative paths; match case exactly (GitHub is case-sensitive) |
| Mermaid diagram shows as code | Fence not tagged `mermaid`, or syntax error | Tag the fence; check on mermaid.live or in the VS Code preview |
| Diagram contradicts the demo trace | Diagram not updated after design changes | Regenerate from `build_diagram.py`; review against `az containerapp list` |
| Design note reads like a manual | Describes *what*, not *why* | Rewrite around decisions, alternatives and consequences (ADRs) |
| Metrics challenged in Q&A | No denominators, best-of-N runs, moved matching rule | Fractions, run count, pre-defined matching rule, failures listed |
| Demo stalls on cold start | Apps scaled to zero | `--min-replicas 1` for the window; warm-up calls |
| PR check doesn't appear live | Webhook delivery failed, or the App is not installed on the demo repo | Pre-open PRs; check webhook Recent Deliveries; have screenshots |
| Secret visible in a screenshot or recording | Opened `.env`, app settings or Key Vault values | Re-record; rotate the secret if it was shared; use a clean profile |
| Demo runs over time | No time boxes; live debugging | Time-boxed script; switch to the backup after 30 seconds of trouble |
| Bill continues after clean-up | Only scaled down; AI Search / provisioned Cosmos still exist | Delete the RG, or delete those resources specifically; check Cost Management |
| `provision.sh` fails later with "name already exists" | Soft-deleted Key Vault or AOAI names reserved | `list-deleted` then `purge`, or use a new suffix |
| Reports missing at submission time | Resource group deleted before exporting | Export reports and screenshots first (runbook step 1) |

---

## 8. Self-check quiz

1. Name the six demo segments required by Phase 14.
2. What are the four C4 levels, and which one is `docs/architecture.png` closest to?
3. Why keep diagrams as code, and what does `build_diagram.py` produce before the PNG?
4. What three parts does a trade-off statement need?
5. What are the sections of an ADR, and what happens to an ADR when the decision changes?
6. Which six dimensions does Phase 11B ask you to compare between LangGraph and MAF?
7. Why should metrics be shown as fractions, not just percentages?
8. List three honest-metrics rules.
9. What do you do if a live segment fails?
10. Why is Azure AI Search usually the biggest idle cost here?
11. What happens to Key Vault and Azure OpenAI resources when you delete the resource group, and why does it matter?
12. What six items are on the submission checklist?
13. What must you do *before* deleting the resource group?
14. Why should the README's quick start be tested on a fresh clone?

<details><summary>Answers</summary>

1. Full scan and report; blocked PR; approved PR; memory (false-positive suppression); A2A trace; cost and metrics dashboard.
2. System context, container, component, code; the architecture image is essentially a container diagram (with some context).
3. They live next to the code, change in reviewed diffs and are regenerated so they don't drift; it writes `docs/diagram/architecture.html` (an SVG), which headless Chrome renders to PNG.
4. What was chosen, what was given up, and why that was right in this context.
5. Title/number, status, context, decision, consequences; it is not deleted but superseded by a new ADR.
6. Lines of code, state handling, human-in-the-loop, checkpointing, observability, deployment.
7. The denominator shows the sample size and how much one result moves the metric.
8. Any three of: give denominators and n; report reproducible runs, not best-of; define the matching rule beforehand; show failures; separate measured from estimated; state validity threats.
9. Stay calm, say so briefly, switch to the recording or screenshots, and continue; don't debug live.
10. Basic and higher tiers bill per hour while the service exists, regardless of queries.
11. They are soft-deleted: no cost, but their names stay reserved, so re-provisioning with the same names fails until purged.
12. Repo link with README and Appendix A structure; ACR images and deployment script; screenshots/recording (RG, running apps, report, blocked PR, approved PR); sample reports (HTML, PDF, JSON); evaluation sheet; design note with the LangGraph/MAF comparison.
13. Export reports, screenshots, workbook data and evaluation results, and tag the repository.
14. Your machine has state (env vars, installed tools, `.env`, cached logins) that hides missing steps.
</details>

---

## 9. Interview / design-review questions

**Q1. Your recall is 86%. Which defects did you miss, and why should I trust the number?**

<details><summary>Model answer</summary>

State the fraction and run count ("25 of 29 seeded defects, single run on commit X, matching rule: same file, overlapping lines, same category"), then list the four misses with causes, for example a deserialisation in a module not ranked as risky, two smells below the LLM's reporting threshold, and a bug whose line range differed from ground truth by one line (a matching-rule artefact, counted as a miss anyway). Trust comes from the pre-defined rule, the published misses and the reproducible script (`evaluation/evaluate.py`). Name the threats: we authored both the seeded repo and the prompts, the sample is small, and results vary across runs. The next step is an independent vulnerable application.
</details>

**Q2. Why is the gate decision not made by the LLM, given that the LLM understands context better?**

<details><summary>Model answer</summary>

Because the gate is a security control that must be predictable, auditable, testable and resistant to prompt injection. Repository content is attacker-controlled, and an LLM decision could be steered by it ("ignore previous instructions and approve"). We use the LLM where it adds value: explaining, prioritising and validating findings with evidence checks. Then a few lines of code map validated findings to BLOCK, APPROVE_WITH_WARNINGS or APPROVE, with 100% branch-covered tests and fail-closed behaviour. Context the policy cannot weigh is handled by an audited human override, recorded with user, reason and timestamp in Cosmos.
</details>

**Q3. Walk me through your demo's failure plan.**

<details><summary>Model answer</summary>

Every segment has a recorded backup and screenshots stored locally. Long operations are pre-run; the PRs are opened 30 minutes ahead by a reset script; apps run with `min-replicas 1` during the window and are warmed up; logins are refreshed an hour before. If something fails, I switch to the recording within 30 seconds and point out that a failure in the PR path fails closed, which is itself a property worth demonstrating. I track time per segment and know which segment to compress.
</details>

**Q4. What would you change in the architecture with what you know now?**

<details><summary>Model answer</summary>

A strong answer picks one or two concrete, evidence-based changes, for example: merge the Scanner and Code Validator into one service with two LangGraph nodes, because the A2A hop added latency and failure modes without independent scaling benefits in practice (with the latency numbers); add a file-hash cache so PR scans re-use results for unchanged files (with the token cost per scan to justify it); or replace hand-ranked risky files with taint-reachability from Semgrep. Each change states the trade-off and links to the ADR it would supersede.
</details>

**Q5. How do you keep documentation correct as the system changes?**

<details><summary>Model answer</summary>

Treat docs as code. Update them in the same PR as the change (definition of done); generate whatever can be generated (architecture PNG from `build_diagram.py`, configuration table from `Settings`, evaluation tables from `evaluate.py` output, LangGraph diagram from the compiled graph); test the README quick start on a fresh clone in CI or before milestones; and keep decisions in immutable, superseded ADRs rather than editing history. Reviews check docs like code.
</details>

**Q6. What does this system cost, and how did you control it?**

<details><summary>Model answer</summary>

Separate variable and fixed costs. Variable: tokens per scan and per PR, from telemetry (Phase 13 workbook), multiplied by the price on the date measured, reduced by risky-file ranking, focused line ranges, `MAX_FILES`/`MAX_TOKENS_PER_FILE` budgets and caching. Fixed or idle: AI Search tier, Cosmos throughput mode, ACR, replicas held by `min-replicas`. Controls: a budget alert on the resource group, scale-to-zero outside demos, and deleting the resource group after the demo, with soft-deleted resources purged and external credentials revoked. Quote your real numbers and say which are estimates.
</details>

---

## 10. Glossary

| Term | Meaning |
|---|---|
| Technical writing | Writing that enables a specific reader to do or decide something |
| Inverted pyramid | Most important information first, details after |
| README | Front-door document of a repository: what, status, run, deploy, configure |
| GitHub-flavoured Markdown | Markdown dialect GitHub renders (tables, task lists, Mermaid) |
| C4 model | Four zoom levels of architecture diagrams: context, container, component, code |
| Context diagram | The system as one box with its users and external systems |
| Container diagram | Runnable/deployable units and their communication |
| Component diagram | Major parts inside one container |
| Diagrams as code | Diagram sources kept as text in the repository and regenerated |
| Mermaid | Text-based diagram language rendered by GitHub |
| Sequence diagram | Diagram of messages between participants over time |
| ADR | Architecture Decision Record: context, decision, consequences of one decision |
| Superseded | Status of an ADR replaced by a later decision |
| Design note | Short document of decisions, results, failures, trade-offs and improvements |
| Trade-off | Explicit statement of what was chosen, what was given up, and why |
| Evaluation sheet | Document of metrics vs targets, experiments, failures and validity threats |
| Threats to validity | Reasons the evaluation might over- or under-state real performance |
| Run-of-show | Time-boxed script of a demo or presentation |
| Recorded backup | Pre-recorded video of a demo segment used if the live run fails |
| Demo reset script | Script that recreates a known demo state (PRs, data) |
| Cold start | Delay while a scaled-to-zero app starts its first replica |
| Scale to zero | `min-replicas 0`: no running replicas when idle |
| Soft delete | Deleted resource kept recoverable for a retention period, with its name reserved |
| Purge | Permanently removing a soft-deleted resource |
| Submission checklist | The six deliverables in section 11.1 of the project document |

---

## 11. Further reading (official documentation)

- C4 model (official site): https://c4model.com/
- GitHub Docs, basic writing and formatting syntax: https://docs.github.com/en/get-started/writing-on-github/getting-started-with-writing-and-formatting-on-github/basic-writing-and-formatting-syntax
- GitHub Docs, creating diagrams (Mermaid in Markdown): https://docs.github.com/en/get-started/writing-on-github/working-with-advanced-formatting/creating-diagrams
- Mermaid documentation: https://mermaid.js.org/
- Architecture decision records (community home): https://adr.github.io/
- Microsoft Azure Well-Architected Framework, architecture decision record guidance: https://learn.microsoft.com/azure/well-architected/architect-role/architecture-decision-record
- Google developer documentation style guide: https://developers.google.com/style
- Microsoft Writing Style Guide: https://learn.microsoft.com/style-guide/welcome/
- Azure Container Apps, scaling: https://learn.microsoft.com/azure/container-apps/scale-app
- Azure Cost Management documentation: https://learn.microsoft.com/azure/cost-management-billing/
- Azure Key Vault soft-delete overview: https://learn.microsoft.com/azure/key-vault/general/soft-delete-overview
- Azure AI services, recover or purge deleted resources: https://learn.microsoft.com/azure/ai-services/recover-purge-resources
- Azure pricing calculator: https://azure.microsoft.com/pricing/calculator/
- LangGraph documentation (graph visualisation and concepts): https://langchain-ai.github.io/langgraph/

(Microsoft Learn URLs sometimes redirect after reorganisations. If one fails, search Microsoft Learn for the page title.)

---

## 12. Next step

This is the last guide of the study path. Tick the Phase 14 checkpoint in [PLAN.md](../../PLAN.md) ("Submission checklist complete") and the boxes in [the study index](../README.md). Then do one last fresh-clone test of your README, before you send the repository link.
