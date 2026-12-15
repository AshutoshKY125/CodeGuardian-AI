// CodeGuardian AI demo UI - vanilla JS, talks to the orchestrator API on the same origin.
const $ = (s, el = document) => el.querySelector(s);
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const STEP_LABEL = { prepare_repo: "Clone", scan: "Scan", validate_findings: "Validate", build_report: "Report",
  validate_report: "Check report", decide_pr: "Gate decision", publish: "Publish" };
const SEVS = ["critical", "major", "minor", "info"];
let reviewers = [];
const pollers = {};

function toast(msg) {
  const t = $("#toast"); t.textContent = msg; t.classList.remove("hidden");
  clearTimeout(toast.h); toast.h = setTimeout(() => t.classList.add("hidden"), 3500);
}

async function api(path, opts = {}) {
  const res = await fetch(path, { ...opts, headers: { "Content-Type": "application/json", "X-User": $("#user").value.trim(), ...(opts.headers || {}) } });
  const body = res.headers.get("content-type")?.includes("json") ? await res.json() : await res.text();
  if (!res.ok) throw new Error(body?.detail ? (typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail)) : `HTTP ${res.status}`);
  return body;
}

const repo = () => $("#repo").value.trim();
function updateRole() {
  const isRev = reviewers.includes($("#user").value.trim());
  $("#role").textContent = isRev ? "reviewer" : ""; $("#role").classList.toggle("empty", !isRev);
  localStorage.setItem("cg-user", $("#user").value.trim());
}

/* ---------- shared run view ---------- */
function stepper(steps) {
  const keys = Object.keys(steps || {});
  if (!keys.length) return "";
  return `<div class="stepper">${keys.map((k, i) => {
    const st = steps[k];
    const icon = st === "done" ? "✓" : st === "failed" ? "!" : i + 1;
    return `<div class="step ${st}"><div class="dot">${icon}</div>${STEP_LABEL[k] || k}</div>`;
  }).join("")}</div>`;
}

function decisionChip(d) {
  if (!d?.decision) return "";
  const label = { block: "BLOCK", approve: "APPROVE", approve_with_warnings: "APPROVE · warnings" }[d.decision] || d.decision;
  return `<span class="decision ${d.decision}">${label}</span>`;
}

function kpis(p) {
  const c = p.counts || {}; const ch = p.change_counts || {};
  return `<div class="kpis">
    <div class="kpi"><div class="n" style="font-size:18px;padding-top:6px">${esc((p.risk || "-").toUpperCase())}</div><div class="l">Overall risk</div></div>
    ${SEVS.map((s) => `<div class="kpi ${s}"><div class="n">${c[s] ?? 0}</div><div class="l">${s}</div></div>`).join("")}
    <div class="kpi"><div class="n" style="font-size:18px;padding-top:6px">${ch.new ?? 0} / ${ch.existing ?? 0} / ${ch.fixed ?? 0}</div><div class="l">New / existing / fixed</div></div>
  </div>`;
}

async function findingsTable(scanId, mount) {
  let data;
  try { data = await api(`/api/scans/${scanId}/findings`); } catch (e) { mount.innerHTML = `<p class="muted">${esc(e.message)}</p>`; return; }
  const isRev = reviewers.includes($("#user").value.trim());
  const rows = data.findings.map((f) => `<tr>
      <td><span class="sev ${f.severity}">${f.severity}</span></td>
      <td class="mono">${esc(f.id)}</td>
      <td>${esc(f.title)}<div class="tag ${f.status === "new" ? "new" : ""}">${f.status}${f.cwe ? " · " + esc(f.cwe) : ""} · ${esc(f.category)} · conf ${f.confidence}</div></td>
      <td class="mono">${esc(f.file)}:${f.line}</td>
      <td>${isRev ? `<button class="btn small" data-fp="${f.fingerprint}" data-title="${esc(f.title)}">False positive</button>` : ""}</td>
    </tr>`).join("");
  const sup = data.suppressed.length ? `<details><summary>Suppressed by reviewers (${data.suppressed.length})</summary>
      <table>${data.suppressed.map((s) => `<tr><td>${esc(s.title)}</td><td class="mono">${esc(s.file)}</td><td>${esc(s.decision)} by ${esc(s.user)}</td></tr>`).join("")}</table></details>` : "";
  mount.innerHTML = `<table><thead><tr><th>Severity</th><th>ID</th><th>Finding</th><th>Location</th><th></th></tr></thead>
    <tbody>${rows || `<tr><td colspan="5" class="muted">No findings.</td></tr>`}</tbody></table>${sup}`;
  mount.querySelectorAll("[data-fp]").forEach((b) => b.addEventListener("click", async () => {
    const reason = prompt(`Why is this a false positive?\n\n${b.dataset.title}`, "Not exploitable: input is validated upstream");
    if (!reason) return;
    try {
      await api("/feedback", { method: "POST", body: JSON.stringify({ repo: data.repo, fingerprint: b.dataset.fp, decision: "false_positive", reason }) });
      b.textContent = "Marked ✓"; b.disabled = true; toast("Saved. It will be suppressed in the next scan.");
    } catch (e) { toast(e.message); }
  }));
}

function renderRun(mount, p, { onDone } = {}) {
  const errors = (p.errors || []).length ? `<div class="error">${esc(p.errors.join(" · "))}</div>` : "";
  const reason = p.decision?.reason ? `<span class="muted">${esc(p.decision.reason)}</span>` : "";
  const title = p.mode === "pr" ? `Pull request #${p.pr_number}` : "Full repository scan";
  const statusText = { running: "Running…", completed: "Completed", failed: "Failed (fail closed)", awaiting_review: "Blocked · awaiting reviewer" }[p.status] || p.status;
  mount.innerHTML = `<div class="card">
      <div class="result-head"><h2 style="margin:0">${title}</h2>${decisionChip(p.decision)}${reason}</div>
      ${stepper(p.steps)}
      <div class="run-meta"><span>${esc(statusText)}</span><span class="mono">${esc(p.scan_id)}</span></div>
      ${errors}
    </div>
    <div class="results"></div>`;
  if (p.report_ready && p.status !== "running") {
    const res = $(".results", mount);
    res.innerHTML = `<div class="card">${kpis(p)}
        <div style="display:flex;gap:8px;margin-top:14px">
          <a class="btn" href="/api/scans/${p.scan_id}/report" target="_blank" rel="noopener">Open full report ↗</a>
          ${p.mode === "pr" ? `<a class="btn" href="https://github.com/${esc(p.repo)}/pull/${p.pr_number}/checks" target="_blank" rel="noopener">View on GitHub ↗</a>` : ""}
        </div></div>
      ${p.status === "awaiting_review" ? overrideBox(p) : ""}
      <div class="card"><div class="card-head"><h2>Findings</h2></div><div class="ftable"></div></div>`;
    findingsTable(p.scan_id, $(".ftable", res));
    const ob = $(".override button", res);
    if (ob) ob.addEventListener("click", () => doOverride(p.scan_id, $(".override textarea", res).value, mount, onDone));
  }
}

function overrideBox(p) {
  const isRev = reviewers.includes($("#user").value.trim());
  return `<div class="card override"><strong>Reviewer override</strong>
    <span class="muted">${isRev ? "Approving records your name, the reason and the time in the audit log." : "Only reviewers can override a block."}</span>
    ${isRev ? `<textarea placeholder="Reason (at least 10 characters)">Risk accepted for the demo: code path is behind an internal-only feature flag</textarea>
    <div><button class="btn primary">Approve with override</button></div>` : ""}</div>`;
}

async function doOverride(scanId, reason, mount, onDone) {
  try {
    await api(`/scans/${scanId}/override`, { method: "POST", body: JSON.stringify({ approve: true, reason }) });
    toast("Override recorded and published to GitHub");
    watch(scanId, mount, onDone);
  } catch (e) { toast(e.message); }
}

function watch(scanId, mount, onDone) {
  clearInterval(pollers[mount.id]);
  const tick = async () => {
    try {
      const p = await api(`/api/scans/${scanId}/progress`);
      renderRun(mount, p, { onDone });
      if (p.status !== "running") { clearInterval(pollers[mount.id]); onDone?.(p); }
    } catch (e) { clearInterval(pollers[mount.id]); mount.innerHTML = `<div class="card error">${esc(e.message)}</div>`; }
  };
  tick(); pollers[mount.id] = setInterval(tick, 2000);
}

/* ---------- tabs ---------- */
async function runScan() {
  if (!repo()) return toast("Enter a repository (owner/name)");
  const btn = $("#run-scan"); btn.disabled = true;
  try {
    const r = await api("/scans", { method: "POST", body: JSON.stringify({ repo: repo(), repo_url: `https://github.com/${repo()}.git`, ref: $("#ref").value.trim() || "main", mode: "full" }) });
    watch(r.scan_id, $("#scan-view"), () => (btn.disabled = false));
  } catch (e) { toast(e.message); btn.disabled = false; }
}

async function loadPRs() {
  const list = $("#pr-list");
  if (!repo()) { list.innerHTML = ""; return; }
  list.innerHTML = `<div class="card muted">Loading open pull requests…</div>`;
  try {
    const prs = await api(`/api/prs?repo=${encodeURIComponent(repo())}`);
    list.innerHTML = prs.length ? prs.map((p) => `<div class="card pr">
        <span class="num">#${p.number}</span>
        <div class="meta"><div class="t">${esc(p.title)}</div><div class="s"><span class="mono">${esc(p.head_ref)}</span> · ${esc(p.author)} · ${esc(p.head_sha.slice(0, 7))}</div></div>
        <a class="btn small" href="https://github.com/${esc(repo())}/pull/${p.number}" target="_blank" rel="noopener">Open ↗</a>
        <button class="btn primary small" data-pr="${p.number}">Run security gate</button></div>`).join("")
      : `<div class="card muted">No open pull requests.</div>`;
    list.querySelectorAll("[data-pr]").forEach((b) => b.addEventListener("click", async () => {
      b.disabled = true;
      try {
        const r = await api("/api/prs/scan", { method: "POST", body: JSON.stringify({ repo: repo(), pr_number: Number(b.dataset.pr) }) });
        toast(`Gate started for PR #${b.dataset.pr}: check run is now "in progress" on GitHub`);
        watch(r.scan_id, $("#pr-view"), () => (b.disabled = false));
      } catch (e) { toast(e.message); b.disabled = false; }
    }));
  } catch (e) { list.innerHTML = `<div class="card error">${esc(e.message)}</div>`; }
}

async function loadHistory() {
  const box = $("#history");
  if (!repo()) return;
  try {
    const runs = await api(`/api/runs?repo=${encodeURIComponent(repo())}`);
    box.innerHTML = runs.length ? `<table><thead><tr><th>When</th><th>Type</th><th>Status</th><th>Decision</th><th>Findings</th><th>Override</th></tr></thead><tbody>
      ${runs.map((r) => { const c = r.counts || {}; return `<tr class="clickable" data-id="${r.scan_id}">
        <td>${esc((r.saved_at || "").replace("T", " ").slice(0, 16))}</td>
        <td>${r.mode === "pr" ? `PR #${r.pr_number ?? "?"}` : "Full scan"}</td>
        <td>${esc(r.status)}</td><td>${decisionChip(r.decision) || '<span class="muted">-</span>'}</td>
        <td>${SEVS.map((s) => c[s] ? `<span class="sev ${s}">${c[s]}</span>` : "").join(" ") || '<span class="muted">-</span>'}</td>
        <td>${r.override ? esc(r.override.user) : ""}</td></tr>`; }).join("")}</tbody></table>`
      : `<p class="muted">No runs yet for this repository.</p>`;
    box.querySelectorAll("tr[data-id]").forEach((tr) => tr.addEventListener("click", () => {
      switchTab("scan"); watch(tr.dataset.id, $("#scan-view"));
    }));
  } catch (e) { box.innerHTML = `<div class="error">${esc(e.message)}</div>`; }
}

function switchTab(name) {
  document.querySelectorAll(".tab").forEach((t) => t.classList.toggle("active", t.dataset.tab === name));
  document.querySelectorAll(".tab-panel").forEach((p) => p.classList.toggle("hidden", p.id !== `tab-${name}`));
  if (name === "prs") loadPRs();
  if (name === "history") loadHistory();
}

async function init() {
  const cfg = await fetch("/api/config").then((r) => r.json()).catch(() => ({}));
  reviewers = cfg.reviewers || [];
  $("#user").value = localStorage.getItem("cg-user") || reviewers[0] || "demo-user";
  $("#repo").value = localStorage.getItem("cg-repo") || cfg.default_repo || "";
  updateRole();
  $("#user").addEventListener("change", updateRole);
  $("#repo").addEventListener("change", () => localStorage.setItem("cg-repo", repo()));
  document.querySelectorAll(".tab").forEach((t) => t.addEventListener("click", () => switchTab(t.dataset.tab)));
  $("#run-scan").addEventListener("click", runScan);
  $("#refresh-prs").addEventListener("click", loadPRs);
  $("#refresh-history").addEventListener("click", loadHistory);
}
init();
