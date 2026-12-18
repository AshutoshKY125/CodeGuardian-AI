#!/usr/bin/env bash
# Deploy CodeGuardian AI (all 9 services + the ELK monitoring stack) to the Azure VM vm-cg-ashu.
# Repeatable: re-run after every commit. Run from the repository root in Git Bash:
#
#   bash deploy/vm/deploy_vm.sh
#
# What it does (nothing secret is printed):
#   1. generates the UI login password into the LOCAL .env once (VM_UI_PASSWORD; user = first FEEDBACK_REVIEWERS);
#   2. installs Docker on the VM from Ubuntu's packages (first run only);
#   3. copies the COMMITTED code (git archive HEAD) to /home/azureuser/codeguardian;
#   4. writes the VM's .env (mode 600) from the local one, with VM settings, and the GitHub App key (mode 600);
#   5. stores only a bcrypt hash of the UI password on the VM (Caddy basic auth);
#   6. builds and starts: docker compose -f docker-compose.yml -f deploy/vm/docker-compose.vm.yml up -d --build;
#   7. waits for readiness (the Kibana viewer user is created by es-setup), checks https://$VM_HOST/health.
# VM creation (once): see deploy/vm/README.md.
set -euo pipefail
export MSYS_NO_PATHCONV=1 MSYS2_ENV_CONV_EXCL="*"   # Git Bash: keep Linux paths like /home/... unchanged
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"; cd "$ROOT"
VM_HOST="${VM_HOST:-codeguardian-ashu.eastus.cloudapp.azure.com}"
VM_KEY="${VM_KEY:-$HOME/.ssh/cg_ashu_vm}"
DIR=/home/azureuser/codeguardian
SSH=(ssh -i "$VM_KEY" -o StrictHostKeyChecking=accept-new -o ConnectTimeout=20 "azureuser@$VM_HOST")
COMPOSE="sudo docker compose -f docker-compose.yml -f deploy/vm/docker-compose.vm.yml"
PY="$ROOT/.venv/Scripts/python"; [[ -x "$PY" ]] || PY="$ROOT/.venv/bin/python"; [[ -x "$PY" ]] || PY=python
log() { printf '\n\033[1;34m==> %s\033[0m\n' "$*"; }

[[ -z "$(git status --porcelain -- . ':!docs/e2e_report.*')" ]] || echo "NOTE: uncommitted changes are NOT deployed (git archive HEAD)."

log "1/7 UI login password (local .env, generated once)"
"$PY" - <<'PYEOF'
import secrets, pathlib
p = pathlib.Path(".env"); lines = p.read_text(encoding="utf-8").splitlines()
if not any(l.startswith("VM_UI_PASSWORD=") and len(l) > 16 for l in lines):
    lines = [l for l in lines if not l.startswith("VM_UI_PASSWORD=")] + ["VM_UI_PASSWORD=" + secrets.token_urlsafe(18)]
    p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("generated VM_UI_PASSWORD in .env")
else:
    print("VM_UI_PASSWORD already set")
PYEOF

log "2/7 Docker on the VM"
"${SSH[@]}" 'command -v docker >/dev/null && docker --version || { sudo apt-get update -q >/dev/null && sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -q docker.io docker-compose-v2 >/dev/null && sudo systemctl enable --now docker && docker --version; }'

log "3/7 Code (committed HEAD $(git rev-parse --short HEAD))"
"${SSH[@]}" "mkdir -p $DIR && find $DIR -mindepth 1 -maxdepth 1 ! -name .env ! -name secrets -exec rm -rf {} +"
git archive --format=tar HEAD | "${SSH[@]}" "tar -x -C $DIR"

log "4/7 Secrets: .env and GitHub App key (mode 600)"
KEY_PATH="$(grep '^GITHUB_PRIVATE_KEY_PATH=' .env | cut -d= -f2- | tr -d '\r"')"
[[ -n "$KEY_PATH" && -f "$KEY_PATH" ]] || { echo "GitHub App key file not found (GITHUB_PRIVATE_KEY_PATH)"; exit 1; }
# Readable only by the containers' non-root user (uid 10001), not even by the login user afterwards.
"${SSH[@]}" "umask 077; mkdir -p $DIR/secrets; cat > /tmp/cg-key.\$\$ && sudo install -o 10001 -g 10001 -m 400 /tmp/cg-key.\$\$ $DIR/secrets/github-app.pem; rm -f /tmp/cg-key.\$\$" < "$KEY_PATH"
VM_HOST="$VM_HOST" DIR="$DIR" "$PY" - <<'PYEOF' | "${SSH[@]}" "umask 077; cat > $DIR/.env.new"
import os, pathlib
drop = ("GITHUB_PRIVATE_KEY_PATH=", "VM_UI_PASSWORD=", "PUBLIC_HOST=", "UI_USER=", "UI_PASSWORD_HASH=", "DEPLOY_ENV=",
        "KIBANA_PUBLIC_URL=", "ES_HEAP=")
env = [l.rstrip("\r") for l in pathlib.Path(".env").read_text(encoding="utf-8").splitlines() if not l.startswith(drop)]
user = next((l.split("=", 1)[1].split(",")[0].strip() for l in env if l.startswith("FEEDBACK_REVIEWERS=")), "reviewer")
env += [f"GITHUB_PRIVATE_KEY_PATH={os.environ['DIR']}/secrets/github-app.pem", f"PUBLIC_HOST={os.environ['VM_HOST']}",
        f"UI_USER={user}", "DEPLOY_ENV=azure-vm", f"KIBANA_PUBLIC_URL=https://{os.environ['VM_HOST']}:8443",
        "ES_HEAP=2g"]  # 16 GB VM: 2 GB Elasticsearch heap
print("\n".join(env))
PYEOF

log "5/7 UI login: bcrypt hash on the VM (the password itself is not stored there)"
grep '^VM_UI_PASSWORD=' .env | cut -d= -f2- | tr -d '\r\n' | "${SSH[@]}" "cd $DIR && P=\$(cat) && H=\$(sudo docker run --rm caddy:2.8.4 caddy hash-password --plaintext \"\$P\") && printf \"UI_PASSWORD_HASH='%s'\n\" \"\$H\" >> .env.new && mv .env.new .env && chmod 600 .env && echo ok"

# Elasticsearch needs vm.max_map_count >= 262144 on the host (persisted across reboots)
"${SSH[@]}" "echo 'vm.max_map_count=262144' | sudo tee /etc/sysctl.d/99-elasticsearch.conf >/dev/null && sudo sysctl -q -p /etc/sysctl.d/99-elasticsearch.conf"

log "6/7 Build and start (first build takes several minutes)"
"${SSH[@]}" "cd $DIR && $COMPOSE up -d --build --remove-orphans 2>&1 | tail -5"
# Step 3 replaced the files, but bind mounts keep pointing at the deleted originals: restart every container
# that mounts config from the repo so it reads the new files (found when dashboards/rules did not update).
"${SSH[@]}" "cd $DIR && $COMPOSE restart otel-collector logstash filebeat apm-server metricbeat heartbeat elastalert alert-sink caddy 2>&1 | tail -1"
# re-run the one-shot setups (users, mappings, dashboards) with the new files
"${SSH[@]}" "cd $DIR && $COMPOSE up -d --force-recreate es-setup kibana-setup 2>&1 | tail -1"

log "7/7 Readiness and public health"
"${SSH[@]}" "cd $DIR && for i in \$(seq 1 60); do n=0; for p in 8080 8201 8202 8203 8204 8205 8101 8102 8103; do curl -sf -m 20 http://127.0.0.1:\$p/ready >/dev/null && n=\$((n+1)); done; [ \$n = 9 ] && break; sleep 10; done; echo \"ready: \$n/9\""
for i in $(seq 1 30); do curl -sf -m 10 "https://$VM_HOST/health" >/dev/null && break; sleep 5; done
echo "https://$VM_HOST/health -> $(curl -s -m 10 -o /dev/null -w '%{http_code}' "https://$VM_HOST/health")"
echo "App:     https://$VM_HOST/   (user: first FEEDBACK_REVIEWERS, password: VM_UI_PASSWORD in your local .env)"
echo "Kibana:  https://$VM_HOST:8443/   (elastic / ELASTIC_PASSWORD, or viewer / KIBANA_VIEWER_PASSWORD)"
echo "Webhook: https://$VM_HOST/webhooks/github"
