"""Generate the CodeGuardian AI architecture diagram (3:4 portrait, 1200x1600).

Usage:  python docs/diagram/build_diagram.py
Writes docs/diagram/architecture.html; render to PNG with headless Chrome
(see render command at the bottom of this file).
"""
from pathlib import Path
from html import escape

W, H = 1200, 1600
out = []


def add(s):
    out.append(s)


def text(x, y, s, size=14, weight=400, fill="#0F172A", anchor="start", family=None, opacity=1):
    fam = f' font-family="{family}"' if family else ""
    add(f'<text x="{x}" y="{y}" font-size="{size}" font-weight="{weight}" fill="{fill}" '
        f'text-anchor="{anchor}" opacity="{opacity}"{fam}>{escape(s)}</text>')


def lines(x, y, rows, size=13, fill="#475569", lh=18, anchor="start", weight=400):
    for i, r in enumerate(rows):
        text(x, y + i * lh, r, size=size, fill=fill, anchor=anchor, weight=weight)


def card(x, y, w, h, accent, title, tag=None, body=(), tint="#FFFFFF", title_size=17):
    add(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="14" fill="{tint}" '
        f'stroke="#E2E8F0" filter="url(#shadow)"/>')
    add(f'<rect x="{x}" y="{y}" width="6" height="{h}" rx="3" fill="{accent}"/>')
    text(x + 20, y + 30, title, size=title_size, weight=700)
    yy = y + 30
    if tag:
        tw = len(tag) * 6.6 + 18
        add(f'<rect x="{x + 20}" y="{y + 42}" width="{tw}" height="22" rx="11" fill="{accent}" opacity="0.12"/>')
        text(x + 29, y + 57, tag, size=11.5, weight=600, fill=accent)
        yy = y + 64
    lines(x + 20, yy + 24, body)


def pill(x, y, w, h, label, fg, bg, size=12, weight=600):
    add(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{h/2}" fill="{bg}"/>')
    text(x + w / 2, y + h / 2 + size * 0.36, label, size=size, weight=weight, fill=fg, anchor="middle")


def arrow(d, color="#334155", width=2, dash=None, marker="arrow"):
    ds = f' stroke-dasharray="{dash}"' if dash else ""
    add(f'<path d="{d}" fill="none" stroke="{color}" stroke-width="{width}"{ds} '
        f'marker-end="url(#{marker})"/>')


ORANGE, BLUE, PURPLE, GREEN, AMBER, AZURE, SLATE, RED = (
    "#EA580C", "#2563EB", "#7C3AED", "#059669", "#D97706", "#0078D4", "#475569", "#DC2626")

# ---------- defs ----------
add(f'''<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}"
 font-family="Segoe UI, Inter, Helvetica, Arial, sans-serif">
<defs>
 <linearGradient id="hdr" x1="0" x2="1"><stop offset="0" stop-color="#0B1B3F"/><stop offset="1" stop-color="#1E3A8A"/></linearGradient>
 <linearGradient id="orch" x1="0" x2="1"><stop offset="0" stop-color="#FFF7ED"/><stop offset="1" stop-color="#FFEDD5"/></linearGradient>
 <filter id="shadow" x="-10%" y="-10%" width="120%" height="130%"><feDropShadow dx="0" dy="3" stdDeviation="5" flood-color="#0F172A" flood-opacity="0.08"/></filter>
 <marker id="arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z" fill="#334155"/></marker>
 <marker id="arrowB" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z" fill="{BLUE}"/></marker>
 <marker id="arrowA" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z" fill="{AMBER}"/></marker>
 <marker id="arrowR" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z" fill="{RED}"/></marker>
 <marker id="arrowZ" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z" fill="{AZURE}"/></marker>
 <pattern id="dots" width="22" height="22" patternUnits="userSpaceOnUse"><circle cx="2" cy="2" r="1" fill="#CBD5E1"/></pattern>
</defs>
<rect width="{W}" height="{H}" fill="#F4F7FB"/>
<rect width="{W}" height="{H}" fill="url(#dots)" opacity="0.55"/>
''')

# ---------- header ----------
add(f'<rect x="0" y="0" width="{W}" height="128" fill="url(#hdr)"/>')
add('<circle cx="78" cy="64" r="30" fill="#FFFFFF" opacity="0.12"/>')
add('<path d="M78 40 L98 48 L98 66 C98 79 89 88 78 92 C67 88 58 79 58 66 L58 48 Z" fill="#38BDF8"/>')
add('<path d="M69 65 L76 72 L88 58" fill="none" stroke="#0B1B3F" stroke-width="4" stroke-linecap="round" stroke-linejoin="round"/>')
text(126, 62, "CodeGuardian AI", size=36, weight=800, fill="#FFFFFF")
text(127, 94, "Agentic code review & PR security gate on Azure · observed with the ELK stack (v1.2)",
     size=16.5, fill="#BFDBFE")
for i, (lbl, w) in enumerate([("LangGraph", 96), ("MCP", 56), ("A2A", 56), ("RAG", 56), ("OTel", 56)]):
    x = 1140 - sum(ww + 8 for _, ww in [("LangGraph", 96), ("MCP", 56), ("A2A", 56), ("RAG", 56), ("OTel", 56)][i:]) + 8
    pill(x, 48, w, 28, lbl, "#E0F2FE", "#FFFFFF22", size=12.5)

# ---------- triggers ----------
card(60, 152, 500, 84, GREEN, "Pull Request opened / updated",
     body=["GitHub App · signed webhook (X-Hub-Signature-256)"], title_size=16)
pill(470, 164, 74, 22, "Flow B", GREEN, "#D1FAE5", size=11.5)
card(640, 152, 500, 84, BLUE, "Full repository scan",
     body=["Developer / scheduler · POST /scans (repo URL + branch)"], title_size=16)
pill(1050, 164, 74, 22, "Flow A", BLUE, "#DBEAFE", size=11.5)

# ---------- container apps env ----------
add('<rect x="36" y="262" width="1128" height="800" rx="22" fill="#FFFFFF" fill-opacity="0.55" '
    'stroke="#1E3A8A" stroke-width="2" stroke-dasharray="9 7"/>')
pill(350, 249, 500, 26, "AZURE CONTAINER APPS ENVIRONMENT  ·  internal ingress for agents", "#FFFFFF", "#1E3A8A", size=12, weight=700)

arrow("M310 236 L310 304", color="#334155")
arrow("M890 236 L890 304", color="#334155")
text(300, 296, "HMAC verify → check run: in_progress", size=11.5, fill=SLATE, anchor="end")
text(880, 296, "scan_id · thread per run", size=11.5, fill=SLATE, anchor="end")

# orchestrator
add(f'<rect x="72" y="308" width="1056" height="150" rx="16" fill="url(#orch)" stroke="#FDBA74" filter="url(#shadow)"/>')
add(f'<rect x="72" y="308" width="6" height="150" rx="3" fill="{ORANGE}"/>')
text(96, 342, "Orchestrator Agent", size=20, weight=800)
pill(292, 324, 270, 24, "LangGraph · checkpointer · external ingress", ORANGE, "#FED7AA", size=11.5)
text(1108, 342, "plan → act → observe → reflect", size=13, fill="#9A3412", anchor="end", weight=600)
nodes = ["prepare_repo", "scan ×N", "validate_findings", "build_report", "validate_report", "decide_pr", "publish"]
x0, cw, gap = 96, 130, 18.5
for i, n in enumerate(nodes):
    x = x0 + i * (cw + gap)
    add(f'<rect x="{x}" y="372" width="{cw}" height="34" rx="8" fill="#FFFFFF" stroke="#FDBA74"/>')
    text(x + cw / 2, 394, n, size=12.5, weight=600, fill="#7C2D12", anchor="middle", family="Cascadia Code, Consolas, monospace")
    if i < len(nodes) - 1:
        arrow(f"M{x + cw + 2} 389 L{x + cw + gap - 2} 389", color=ORANGE, width=1.6)
text(96, 436, "↺ rebuild report ≤ 2 → else fail (closed)", size=12.5, fill="#9A3412")
text(420, 436, "⏸ interrupt → human_review", size=12.5, fill="#9A3412")
text(660, 436, "⑂ fan-out scan per file group + reducer", size=12.5, fill="#9A3412")

# A2A band
pill(330, 474, 540, 28, "A2A  ·  agent cards · Entra ID tokens · correlation id = scan_id", "#FFFFFF", BLUE, size=12.5)
for cx in (197, 465, 733, 1001):
    arrow(f"M{cx} 458 L{cx} 474" if False else f"M{cx} 458 L{cx} 512", color=BLUE, width=1.6, dash="5 4", marker="arrowB")

# agents
agents = [
    (BLUE, "Repo Scanner", "LangChain + RAG", ["Static-analysis evidence", "+ LLM reasoning →", "candidate findings"]),
    (BLUE, "Code Validator", "LangChain + memory", ["Re-reads ±30–60 lines,", "rejects false positives,", "sets severity + confidence"]),
    (BLUE, "Report Generator", "templates", ["Dedupe · group · explain", "→ HTML · PDF · JSON", "report draft"]),
    (PURPLE, "Report Validator", "Foundry Agent Service", ["Python checks: paths, lines,", "counts, duplicates + LLM", "judgement on fixes"]),
]
ax = [80, 348, 616, 884]
for (acc, t, tag, body), x in zip(agents, ax):
    card(x, 514, 236, 160, acc, t, tag=tag, body=body,
         tint="#FAF5FF" if acc == PURPLE else "#FFFFFF")
for i in range(3):
    arrow(f"M{ax[i] + 238} 594 L{ax[i + 1] - 4} 594", color="#334155", width=2)
# rebuild loop 4 -> 3
arrow("M930 676 C930 712, 780 712, 780 680", color=RED, width=1.8, dash="5 4", marker="arrowR")
text(855, 726, "defects → rebuild", size=11.5, fill=RED, anchor="middle", weight=600)

# PR gate + override
arrow("M1040 676 L1040 750", color="#334155", width=2)
text(1050, 716, "PR mode", size=11.5, fill=SLATE, weight=600)
add(f'<rect x="462" y="752" width="666" height="150" rx="16" fill="#ECFDF5" stroke="#A7F3D0" filter="url(#shadow)"/>')
add(f'<rect x="462" y="752" width="6" height="150" rx="3" fill="{GREEN}"/>')
text(486, 784, "PR Gate Agent", size=19, weight=800)
pill(640, 768, 196, 24, "Microsoft Agent Framework", GREEN, "#A7F3D0", size=11.5)
text(1108, 784, "deterministic · auditable", size=12.5, fill="#065F46", anchor="end", weight=600)
text(486, 812, "The LLM supplies findings; code makes the decision.", size=13, fill="#475569")
chips = [("Critical/Major → BLOCK", RED, "#FEE2E2"), ("Minor/Smell → APPROVE ⚠", AMBER, "#FEF3C7"),
         ("Clean → APPROVE", GREEN, "#D1FAE5"), ("Error/Timeout → BLOCK", RED, "#FEE2E2")]
cx = 486
for lbl, fg, bg in chips:
    w = len(lbl) * 6.5 + 20
    pill(cx, 830, w, 28, lbl, fg, bg, size=12)
    cx += w + 6
text(486, 886, "→ check run (success/failure + annotations) · review (APPROVE / REQUEST_CHANGES)", size=12.5, fill="#065F46")

card(80, 752, 350, 150, ORANGE, "Human-in-the-loop", tag="override with audit trail",
     body=["Authorised reviewer approves a", "blocked PR with a mandatory reason;", "user + time stored in Cosmos DB"])
arrow("M462 827 L436 827", color=ORANGE, width=2)

# MCP band
text(600, 930, "▼  agents reach tools only through MCP (streamable HTTP · least privilege)  ▼",
     size=13, fill=AMBER, anchor="middle", weight=700)
mcps = [
    ("repo-mcp", ["clone_repo · list_files", "read_file(range) · search_code", "sandboxed /work, no traversal"]),
    ("analysis-mcp", ["Semgrep · Bandit · pip-audit", "Gitleaks · Ruff → Finding JSON", "+ prompt-injection scan"]),
    ("github-mcp", ["get_pr_files · get_pr_diff", "check runs · submit_review", "post_comment (write scope)"]),
    ("cost & safety guards", ["token budget per scan (all agents)", "injection → security event", "any error → fail closed"]),
]
for (t, body), x in zip(mcps, ax):
    card(x, 944, 236, 106, AMBER, t, body=body, tint="#FFFBEB", title_size=15)
for x in ax:
    pass

# ---------- Azure services ----------
text(60, 1094, "AZURE AI & DATA SERVICES", size=13, weight=800, fill=AZURE)
text(270, 1094, "accessed with a user-assigned managed identity — no keys in code", size=12.5, fill=SLATE)
svcs = [
    ("Azure OpenAI (Foundry)", "reasoning", ["gpt-4.1 · text-embedding-3-small", "Global Standard deployments", "temperature 0, structured output"]),
    ("Azure AI Search", "RAG + semantic memory", ["OWASP · CWE · secure coding", "org standards · fix patterns", "hybrid search, top-k 4–6"]),
    ("Cosmos DB", "long-term memory", ["findings · feedback · runs", "partition key = repository", "false-positive suppression"]),
    ("Blob Storage", "reports", ["HTML · PDF · JSON reports", "report link returned to", "API caller / PR comment"]),
]
for (t, tag, body), x in zip(svcs, ax):
    card(x, 1108, 236, 156, AZURE, t, tag=tag, body=body, tint="#F0F7FF")

# ---------- platform ----------
GRAF = "#017D73"  # Elastic teal
text(60, 1302, "OBSERVABILITY (v1.2 · ELK)", size=13, weight=800, fill=GRAF)
text(262, 1302, "every service → OTLP → OpenTelemetry Collector · one scan_id + trace_id joins it all",
     size=12.5, fill=SLATE)
plat = [
    ("Elasticsearch", ["logs · traces · metrics in one store", "data streams · 30-day retention"]),
    ("Logstash + Beats", ["Filebeat logs → parse · ECS · mask", "Metricbeat host · Heartbeat probes"]),
    ("Elastic APM", ["OTLP via APM Server", "one trace per scan, 9 services"]),
    ("Kibana + ElastAlert2", ["7 dashboards · Discover · APM", "15 alerts → Slack · runbook"]),
]
for (t, body), x in zip(plat, ax):
    card(x, 1314, 236, 96, GRAF, t, body=body, tint="#E6F7F5", title_size=15)
text(600, 1428, "Platform: Key Vault + managed identity · Container Registry (non-root images) · GitHub App (check run + review)",
     size=11.5, fill=SLATE, anchor="middle")

# ---------- targets ----------
add('<rect x="36" y="1436" width="1128" height="128" rx="18" fill="#0B1B3F"/>')
text(64, 1468, "MEASURED 17 DEC 2026 vs TARGET", size=12.5, weight=800, fill="#7DD3FC")
text(1136, 1468, "solid = control flow   ·   dashed blue = A2A call   ·   dashed red = retry loop",
     size=11.5, fill="#94A3B8", anchor="end")
stats = [("91.7%", "recall · vulns 100% (≥ 80%)"), ("84.6%", "precision (≥ 80%)"), ("100%", "report validity (100%)"),
         ("100%", "PR decisions correct (100%)"), ("57 s", "p95 PR gate (< 5 min)")]
sw = 1128 / 5
for i, (v, l) in enumerate(stats):
    cx = 36 + sw * i + sw / 2
    text(cx, 1516, v, size=28, weight=800, fill="#FFFFFF", anchor="middle")
    text(cx, 1542, l, size=12.5, fill="#BFDBFE", anchor="middle")
    if i:
        add(f'<line x1="{36 + sw * i}" y1="1490" x2="{36 + sw * i}" y2="1550" stroke="#1E3A8A"/>')

text(600, 1588, "Figure: CodeGuardian AI logical architecture · fail closed on any error · repository content is untrusted data",
     size=11.5, fill="#64748B", anchor="middle")
add("</svg>")

html = ("<!DOCTYPE html><html><head><meta charset='utf-8'><style>html,body{margin:0;padding:0;"
        "background:#F4F7FB}svg{display:block}</style></head><body>" + "\n".join(out) + "</body></html>")
here = Path(__file__).parent
(here / "architecture.html").write_text(html, encoding="utf-8")
print("wrote", here / "architecture.html")

# Render (Windows):
#   chrome --headless=new --disable-gpu --hide-scrollbars --force-device-scale-factor=2 \
#     --window-size=1200,1600 --screenshot=docs/architecture.png docs/diagram/architecture.html
