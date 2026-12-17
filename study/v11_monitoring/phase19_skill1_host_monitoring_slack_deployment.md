# Phase 19 (v1.1) · Skill 1: Host Monitoring, Slack Alerts and Deploying to a VM

> **Where this skill is used in CodeGuardian**
> - **Host monitoring:** `node-exporter` + Grafana.com dashboard **1860** (Node Exporter Full) + host disk/memory alerts.
> - **Notifications:** alerts are forwarded to **Slack** by `alert-sink`.
> - **Deployment:** the whole stack runs on the Azure VM `vm-cg-ashu` behind HTTPS (`deploy/vm/`).
>
> **Files involved:**
> - Host: `docker-compose.yml` (service `node-exporter`), `monitoring/prometheus/prometheus.yml` (job `node`), `monitoring/grafana/dashboards/node-exporter-full.json`, host rules in `monitoring/grafana/build_alerts.py`, runbook sections *Host disk almost full* and *Host memory pressure*.
> - Slack: `monitoring/alert_sink/sink.py` (`slack_url`, `wants_slack`, `slack_message`, `post_to_slack`, `/status`); tests in `tests/test_alerts.py`.
> - VM: `deploy/vm/deploy_vm.sh`, `deploy/vm/docker-compose.vm.yml`, `deploy/vm/Caddyfile`, `deploy/vm/README.md`.
>
> **Prerequisites:** [Phase 16 · Dashboards](phase16_skill1_grafana_dashboards.md), [Phase 17 · Alerts](phase17_skill1_alerts_slos_incidents.md).
>
> **Estimated study time:** 3 to 4 hours.

---

## 1. Why this skill exists

Phases 13–18 observe the *application*. Three operational gaps remained:
1. **Nobody watched the machine.** A full disk (Docker images, Loki logs and Tempo traces all grow) or memory exhaustion would stop everything, and no alert covered it.
2. **Alerts only reached a webhook receiver.** Nobody is notified unless they look at Grafana.
3. **The system ran only on a laptop.** GitHub could not deliver webhooks to it.

---

## 2. Level 1 · Concepts

### 2.1 Application metrics vs host metrics (USE method)
- **Application metrics** (`cg_*`) answer *is the service doing its job*: RED = Rate, Errors, Duration.
- **Host metrics** (`node_*`) answer *does the machine have room*: USE = Utilisation, Saturation, Errors of CPU, memory, disk and network.
- **node-exporter** reads `/proc` and `/sys` and exposes them for Prometheus. It runs with `pid: host` and a **read-only** view of `/` (`--path.rootfs=/host`), and publishes no port.

### 2.2 Community dashboards: import or provision?
Grafana.com dashboard **1860** is the standard host dashboard (over 150 million downloads). Two ways to use it:
- **Import in the UI.** Quick, but it lives only in Grafana's database: not reviewed, not versioned, gone with the volume.
- **Provision from a file**, as we did. It's pinned to **revision 46**, checked into git, and loaded like our own dashboards. Only the uid, title, tags and default datasource were changed.

Dashboard **14282** (cAdvisor) was *not* added. Our container metrics already come from the collector's Docker stats receiver under different names, so its queries would be empty and duplicate *Platform Health*.

### 2.3 Notification channel design
An alert is useful only if it reaches a person who can act, with enough context to start. Each Slack message carries:
- **state** (FIRING / RESOLVED), **severity**, **what** (alert name), **impact** (summary);
- **where** (service, code);
- **what to do** (Runbook button) and **where to look** (Open in Grafana button: the exact panel).

---

## 3. Level 2 · How it works in the code

### 3.1 Host alerts
```promql
# Host disk almost full: < 15 % free for 5 min (sev2). Docker's data: / on the VM, /var/lib on Docker Desktop
min by (mountpoint) (node_filesystem_avail_bytes{job="node", fstype=~"ext4|xfs", mountpoint=~"/|/var/lib"}
                   / node_filesystem_size_bytes{job="node", fstype=~"ext4|xfs", mountpoint=~"/|/var/lib"})
# Host memory pressure: < 10 % available for 10 min (sev3)
min(node_memory_MemAvailable_bytes{job="node"} / node_memory_MemTotal_bytes{job="node"})
```
Their links point at 1860's own panels (*Root FS Used*, *RAM Used*). `build_alerts.panel_id()` therefore also reads provisioned upstream dashboards, including panels nested in rows.

### 3.2 Slack forwarding
```
Grafana alerting ──webhook──► alert-sink ──(log line, /alerts, /status)
                                   └─ SLACK_WEBHOOK_URL set? ──background thread──► hooks.slack.com
```
- **Only `https://hooks.slack.com/...` is accepted**, so a typo can't send alerts to another host.
- **Background thread with retries** (429 and 5xx; 4xx is not retried). Grafana's request is answered immediately.
- **The URL is a secret.** It's read from the environment and never logged. Failures are logged with the HTTP status only (a test asserts this).
- **`SLACK_MIN_SEVERITY`** (`sev1|sev2|sev3`) filters what reaches Slack; **`RUNBOOK_BASE_URL`** makes runbook paths clickable.
- **Grafana link:** `GF_SERVER_ROOT_URL` makes Grafana's `panelURL` point at the public address (`https://…:8443` on the VM).

**Why not Grafana's own Slack contact point?** A provisioned contact point needs the URL when Grafana starts, and an empty one stops Grafana. Forwarding from alert-sink keeps Slack optional: no URL, no Slack, nothing breaks. The trade-off is one more hop. alert-sink is tiny and health-probed, and `/status` shows its delivery counts.

### 3.3 Deploying to the VM
- `deploy_vm.sh`:
  - copies the **committed** code (`git archive HEAD`);
  - writes `.env` (mode 600);
  - installs the GitHub App key for the containers' user (uid 10001, mode 400);
  - builds and starts Compose with the VM overlay;
  - restarts the containers that mount config;
  - creates the Grafana viewer and checks `/health`.
- **Caddy** obtains a Let's Encrypt certificate and requires a login (basic auth). It **overwrites `X-User`** with the authenticated user, so identity can't be spoofed, and leaves only the HMAC-protected webhook open.
- **NSG:** 22 from the admin IP only; 80, 443 and 8443 public; every service port bound to 127.0.0.1.

---

## 4. Level 3 · Lessons from the deployment

| What happened | Why | Fix |
|---|---|---|
| Two containers didn't start: `C:/Program Files/Git/home/...` in a volume | Git Bash converts `/home/...` in arguments and environment variables passed to Windows programs | `MSYS_NO_PATHCONV=1` in the script |
| Every clone failed; **`/ready` said `github_app: ok`** | The key file was mode 600 for uid 1000; the containers run as uid 10001. Docker Desktop on Windows hides permissions | Key installed for uid 10001; readiness now **signs an App JWT**, not just "file exists" |
| After a deploy, Grafana still had the old dashboards and rules; Prometheus had no `node` job | Bind mounts point at the original files. Deleting and re-extracting the folder left containers reading the deleted versions | Deploy restarts the containers that mount config |

All three were found by the **end-to-end checker run through an SSH tunnel against the VM** (`E2E_TARGET=... python -m evaluation.e2e_check`). Result: 35 passed, 1 skipped (Slack, until a webhook URL is set).

---

## 5. Level 4 · Hands-on

1. **Slack:**
   1. In Slack: *Apps → Incoming Webhooks* (or create an app → Incoming Webhooks) → choose a channel → copy the URL.
   2. Paste it into `.env` as `SLACK_WEBHOOK_URL=` (never into code or chat).
   3. Restart the receiver: `docker compose up -d alert-sink`. Its log line says `"slack": "on"`, and `curl localhost:9096/status` shows `"slack": "on"`.
2. **Live alert:** run `docker compose stop analysis-mcp`. Within about 2 minutes Slack shows **🔴 FIRING · sev1 · Service down**, with *Open in Grafana*. Then `docker compose start analysis-mcp`, and **✅ RESOLVED** follows.
3. **Host dashboard:** Grafana → *CodeGuardian · 7 Host*: CPU, RAM, root disk. On the VM, `df -h /` should match *Root FS Used*.
4. **VM:** `bash deploy/vm/deploy_vm.sh`, then open `https://codeguardian-ashu.eastus.cloudapp.azure.com`.

## 6. Self-check

1. What does node-exporter measure that `cg_*` metrics don't, and why does the disk alert matter for this stack?
2. Why provision 1860 from a file instead of importing it?
3. Why is the Slack URL restricted to `https://hooks.slack.com/`, and why is it never logged?
4. Why did the dashboards on the VM not update after a deploy?
5. What would have caught the unreadable key earlier, and what does readiness check now?

<details><summary>Answers</summary>

1. Host capacity (CPU, memory, disk, network). Images, logs and traces fill the disk, and a full disk stops Loki, Prometheus and builds.
2. It's reviewable, versioned, pinned to a revision, and survives a fresh Grafana volume.
3. To avoid sending alert data elsewhere on a typo, and because anyone with the URL can post to the channel.
4. Bind mounts kept pointing at the replaced files. The fix is to restart the containers after updating the files.
5. A readiness check that uses the key: it now signs a GitHub App JWT.
</details>
