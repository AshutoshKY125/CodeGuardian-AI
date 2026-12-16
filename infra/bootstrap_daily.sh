#!/usr/bin/env bash
# Daily bootstrap: recreate every Azure resource CodeGuardian needs to run locally, then
# refresh the local .env, rebuild the search indexes and run a smoke test.
#
# Why: the shared subscription deletes our resources every night. This script is idempotent;
# re-running it on a day the resources still exist only refreshes keys and indexes.
#
# Creates (in $RG, $LOC):
#   AI Services (Foundry) $AIS + project $PROJECT, deployments `chat` (gpt-4.1) and `embed`
#   (text-embedding-3-small, 1536 dims); AI Search $SEARCH; Cosmos DB (serverless) $COSMOS with
#   database codeguardian and containers findings/feedback/runs (/repo); Storage $STORAGE with
#   container `reports`. Optional: Key Vault $KV (WITH_KV=1, needed only for the Azure deploy) and a
#   budget alert (BUDGET_EMAIL).
# Not created here: ACR, Container Apps env, identity -> demo day, infra/provision_shared.sh.
#
# Usage (Git Bash, after `az login`):
#   bash infra/bootstrap_daily.sh                 # everything
#   SKIP_INGEST=1 bash infra/bootstrap_daily.sh   # resources + .env only
#   BUDGET_EMAIL=you@example.com BUDGET_AMOUNT=20 bash infra/bootstrap_daily.sh
#   WITH_KV=1 bash infra/bootstrap_daily.sh       # demo day: also a Key Vault for Container Apps
# Secrets are written to .env only (gitignored) and are never printed.
set -euo pipefail
export MSYS_NO_PATHCONV=1
HERE="$(cd "$(dirname "$0")" && pwd)"; ROOT="$(dirname "$HERE")"
HERE_W="$(cygpath -m "$HERE" 2>/dev/null || echo "$HERE")"   # Windows python needs C:/ paths under Git Bash
RG="${RG:-Azure}"; LOC="${LOC:-eastus}"
AIS="${AIS:-foundry-ashu}"; PROJECT="${PROJECT:-Azure-proj}"
SEARCH="${SEARCH:-srch-codeguard-ashu}"; SEARCH_SKU="${SEARCH_SKU:-basic}"
COSMOS="${COSMOS:-cosmos-ashu}"; STORAGE="${STORAGE:-stcodeguardashu}"; KV="${KV:-kv-cgashu-$(date +%m%d)}"   # each wipe soft-deletes the vault name for 90 days: use a fresh one
CHAT_MODEL="${CHAT_MODEL:-gpt-4.1}"; CHAT_VERSION="${CHAT_VERSION:-2025-04-14}"; CHAT_CAPACITY="${CHAT_CAPACITY:-50}"
EMBED_MODEL="${EMBED_MODEL:-text-embedding-3-small}"; EMBED_VERSION="${EMBED_VERSION:-1}"; EMBED_CAPACITY="${EMBED_CAPACITY:-50}"
PY="$ROOT/.venv/Scripts/python"; [[ -x "$PY" ]] || PY="$ROOT/.venv/bin/python"; [[ -x "$PY" ]] || PY=python
LOGDIR="$(mktemp -d)"; T0=$(date +%s)
log() { printf '\n\033[1;34m==> [%3ss] %s\033[0m\n' "$(( $(date +%s) - T0 ))" "$*"; }
q() { az "$@" -o tsv 2>/dev/null | tr -d '\r'; }   # quiet query, strips Windows CRs

az account show -o none 2>/dev/null || { echo "Run az login first"; exit 1; }
az group show -n "$RG" -o none || { echo "Resource group $RG not found"; exit 1; }

# ---------- 1. slow creates run in parallel -------------------------------------------------
create_ais() {
  # Recover yesterday's soft-deleted account (keeps the name) before trying to create a new one.
  az cognitiveservices account show -g "$RG" -n "$AIS" -o none 2>/dev/null || \
    az cognitiveservices account recover -g "$RG" -n "$AIS" -l "$LOC" -o none 2>/dev/null || \
    az cognitiveservices account create -g "$RG" -n "$AIS" -l "$LOC" --kind AIServices --sku S0 \
      --custom-domain "$AIS" --allow-project-management --yes -o none
  az cognitiveservices account project show -g "$RG" -n "$AIS" --project-name "$PROJECT" -o none 2>/dev/null || \
    az cognitiveservices account project create -g "$RG" -n "$AIS" --project-name "$PROJECT" -l "$LOC" -o none || \
    echo "WARN: project create failed (only needed for the optional Foundry agent)"
  # Reuse any existing deployment of the model (a recovered account keeps yesterday's deployments
  # and the shared subscription's quota may be exhausted); create one only if none exists.
  deploy() {  # name model version capacity
    local have; have=$(q cognitiveservices account deployment list -g "$RG" -n "$AIS" \
      --query "[?properties.model.name=='$2'].name | [0]")
    if [[ -n "$have" ]]; then echo "$have" >"$LOGDIR/deploy_$1"; return; fi
    az cognitiveservices account deployment create -g "$RG" -n "$AIS" --deployment-name "$1" \
      --model-format OpenAI --model-name "$2" --model-version "$3" --sku-name GlobalStandard --sku-capacity "$4" -o none
    echo "$1" >"$LOGDIR/deploy_$1"
  }
  deploy chat "$CHAT_MODEL" "$CHAT_VERSION" "$CHAT_CAPACITY"
  deploy embed "$EMBED_MODEL" "$EMBED_VERSION" "$EMBED_CAPACITY"
}
create_search() {
  az search service show -g "$RG" -n "$SEARCH" -o none 2>/dev/null || \
    az search service create -g "$RG" -n "$SEARCH" -l "$LOC" --sku "$SEARCH_SKU" -o none
}
create_cosmos() {
  az cosmosdb show -g "$RG" -n "$COSMOS" -o none 2>/dev/null || \
    az cosmosdb create -g "$RG" -n "$COSMOS" --locations regionName="$LOC" \
      --capabilities EnableServerless --default-consistency-level Session -o none
  az cosmosdb sql database show -g "$RG" -a "$COSMOS" -n codeguardian -o none 2>/dev/null || \
    az cosmosdb sql database create -g "$RG" -a "$COSMOS" -n codeguardian -o none
  for c in findings feedback runs; do
    az cosmosdb sql container show -g "$RG" -a "$COSMOS" -d codeguardian -n "$c" -o none 2>/dev/null || \
      az cosmosdb sql container create -g "$RG" -a "$COSMOS" -d codeguardian -n "$c" -p /repo -o none
  done
}
create_storage() {
  az storage account show -g "$RG" -n "$STORAGE" -o none 2>/dev/null || \
    az storage account create -g "$RG" -n "$STORAGE" -l "$LOC" --sku Standard_LRS --kind StorageV2 \
      --min-tls-version TLS1_2 --allow-blob-public-access false -o none
  local key; key=$(q storage account keys list -g "$RG" -n "$STORAGE" --query "[0].value")
  az storage container create --account-name "$STORAGE" --account-key "$key" -n reports -o none
}
create_kv() {
  az keyvault show -n "$KV" -o none 2>/dev/null || \
    az keyvault recover -n "$KV" -o none 2>/dev/null || \
    az keyvault create -g "$RG" -n "$KV" -l "$LOC" --enable-rbac-authorization false -o none
  az keyvault set-policy -n "$KV" --object-id "$(q ad signed-in-user show --query id)" \
    --secret-permissions get list set delete -o none
}

log "Creating resources in $RG ($LOC) in parallel (logs: $LOGDIR)"
pids=()
steps="ais search cosmos storage"; [[ -n "${WITH_KV:-}" ]] && steps="$steps kv"
for step in $steps; do
  ( "create_$step" ) >"$LOGDIR/$step.log" 2>&1 & pids+=("$!:$step")
done
failed=0
for p in "${pids[@]}"; do
  if wait "${p%%:*}"; then echo "  ok    ${p#*:}"; else echo "  FAIL  ${p#*:}"; sed 's/^/        /' "$LOGDIR/${p#*:}.log" | tail -8; failed=1; fi
done
[[ $failed -eq 0 ]] || { echo "Fix the failures above and re-run (the script is idempotent)."; exit 1; }

# ---------- 2. refresh .env (values never printed) ------------------------------------------
log "Writing endpoints and keys to .env"
CGSET_AOAI_ENDPOINT="https://$AIS.services.ai.azure.com/" \
CGSET_AOAI_API_KEY="$(q cognitiveservices account keys list -g "$RG" -n "$AIS" --query key1)" \
CGSET_CHAT_DEPLOYMENT="$(cat "$LOGDIR/deploy_chat")" CGSET_EMBED_DEPLOYMENT="$(cat "$LOGDIR/deploy_embed")" CGSET_EMBED_DIMENSIONS=1536 \
CGSET_FOUNDRY_PROJECT_ENDPOINT="https://$AIS.services.ai.azure.com/api/projects/$PROJECT" \
CGSET_SEARCH_ENDPOINT="https://$SEARCH.search.windows.net" \
CGSET_SEARCH_API_KEY="$(q search admin-key show -g "$RG" --service-name "$SEARCH" --query primaryKey)" \
CGSET_COSMOS_ENDPOINT="https://$COSMOS.documents.azure.com:443/" CGSET_COSMOS_DB=codeguardian \
CGSET_COSMOS_KEY="$(q cosmosdb keys list -g "$RG" -n "$COSMOS" --query primaryMasterKey)" \
CGSET_BLOB_ACCOUNT_URL="https://$STORAGE.blob.core.windows.net" CGSET_REPORT_CONTAINER=reports \
CGSET_STORAGE_CONNECTION_STRING="$(q storage account show-connection-string -g "$RG" -n "$STORAGE" --query connectionString)" \
${WITH_KV:+CGSET_KEYVAULT_URL="https://$KV.vault.azure.net/"} \
  "$PY" "$HERE_W/set_env.py"

# ---------- 3. optional budget alert ---------------------------------------------------------
if [[ -n "${BUDGET_EMAIL:-}" ]]; then
  log "Budget alert (${BUDGET_AMOUNT:-20}/month)"
  SUB=$(q account show --query id); START=$(date -u +%Y-%m-01)
  body="$LOGDIR/budget.json"
  cat >"$body" <<JSON
{"properties":{"category":"Cost","amount":${BUDGET_AMOUNT:-20},"timeGrain":"Monthly",
 "timePeriod":{"startDate":"${START}T00:00:00Z"},
 "notifications":{"p80":{"enabled":true,"operator":"GreaterThan","threshold":80,"contactEmails":["$BUDGET_EMAIL"]},
                  "p100":{"enabled":true,"operator":"GreaterThan","threshold":100,"contactEmails":["$BUDGET_EMAIL"]}}}}
JSON
  az rest --method put --body "@$(cygpath -m "$body" 2>/dev/null || echo "$body")" -o none \
    --url "https://management.azure.com/subscriptions/$SUB/resourceGroups/$RG/providers/Microsoft.Consumption/budgets/codeguardian-daily?api-version=2023-05-01" \
    || echo "WARN: budget not created"
fi

# ---------- 4. search indexes + RAG ingest ----------------------------------------------------
cd "$ROOT"
if [[ -z "${SKIP_INGEST:-}" ]]; then
  log "Creating search indexes and ingesting rag/data"
  "$PY" -W ignore -m rag.ingest
fi

# ---------- 5. smoke test (keys from .env) ----------------------------------------------------
log "Smoke test"
"$PY" -W ignore "$HERE_W/smoke_daily.py"
rm -rf "$LOGDIR"
log "Bootstrap complete. Restart the stack so containers read the new .env:  docker compose up -d --force-recreate"
