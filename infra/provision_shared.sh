#!/usr/bin/env bash
# Provision CodeGuardian in a SHARED subscription where you are only Contributor on one resource group.
#
# Contributor cannot create Azure role assignments, so instead of RBAC this script uses:
#   - Key Vault in ACCESS-POLICY mode: the app identity gets secret get/list via an access policy
#   - service keys (AOAI, Search, Storage) stored ONLY in Key Vault, injected as Container Apps secret refs
#   - Cosmos DB data-plane RBAC (allowed for Contributor) -> the app identity is keyless for Cosmos
#   - ACR admin credentials for image pulls (stored as a Container Apps registry secret)
# Existing resources (AOAI/Foundry, Search, Cosmos, Storage) are reused; names come from .env.
#
# Usage (Git Bash):  PREFIX=cgashu RG=Azure LOC=eastus bash infra/provision_shared.sh
set -euo pipefail
export MSYS_NO_PATHCONV=1
HERE="$(cd "$(dirname "$0")" && pwd)"; ROOT="$(dirname "$HERE")"
PREFIX="${PREFIX:-cgashu}"; RG="${RG:-Azure}"; LOC="${LOC:-eastus}"
STORAGE="${STORAGE:?set STORAGE (existing storage account name)}"
COSMOS="${COSMOS:?set COSMOS (existing Cosmos account name)}"
ACR="acr${PREFIX}"; LAW="law-${PREFIX}"; APPI="appi-${PREFIX}"; CAE="cae-${PREFIX}"; ID="id-${PREFIX}"; KV="kv-${PREFIX}"
PY="$ROOT/.venv/Scripts/python"; [[ -x "$PY" ]] || PY=python
log() { printf '\n\033[1;34m==> %s\033[0m\n' "$*"; }

log "ACR $ACR (Basic, admin user for pulls - no role assignment possible)"
az acr show -n "$ACR" -o none 2>/dev/null || az acr create -g "$RG" -n "$ACR" -l "$LOC" --sku Basic --admin-enabled true -o none

log "Log Analytics $LAW + App Insights $APPI"
az monitor log-analytics workspace show -g "$RG" -n "$LAW" -o none 2>/dev/null || \
  az monitor log-analytics workspace create -g "$RG" -n "$LAW" -l "$LOC" -o none
LAW_RID=$(az monitor log-analytics workspace show -g "$RG" -n "$LAW" --query id -o tsv)
LAW_CID=$(az monitor log-analytics workspace show -g "$RG" -n "$LAW" --query customerId -o tsv)
LAW_KEY=$(az monitor log-analytics workspace get-shared-keys -g "$RG" -n "$LAW" --query primarySharedKey -o tsv)
az monitor app-insights component show -g "$RG" -a "$APPI" -o none 2>/dev/null || \
  az monitor app-insights component create -g "$RG" -a "$APPI" -l "$LOC" --workspace "$LAW_RID" -o none

log "Container Apps environment $CAE"
az containerapp env show -g "$RG" -n "$CAE" -o none 2>/dev/null || \
  az containerapp env create -g "$RG" -n "$CAE" -l "$LOC" --logs-workspace-id "$LAW_CID" --logs-workspace-key "$LAW_KEY" -o none

log "Managed identity $ID"
az identity show -g "$RG" -n "$ID" -o none 2>/dev/null || az identity create -g "$RG" -n "$ID" -l "$LOC" -o none
MI_PRINCIPAL=$(az identity show -g "$RG" -n "$ID" --query principalId -o tsv)

log "Key Vault $KV (access-policy mode) + access policy for $ID"
az keyvault show -n "$KV" -o none 2>/dev/null || \
  az keyvault create -g "$RG" -n "$KV" -l "$LOC" --enable-rbac-authorization false -o none
az keyvault set-policy -n "$KV" --object-id "$MI_PRINCIPAL" --secret-permissions get list -o none

log "Cosmos data-plane role for $ID (keyless Cosmos)"
az cosmosdb sql role assignment create -g "$RG" -a "$COSMOS" --scope "/" --principal-id "$MI_PRINCIPAL" \
  --role-definition-id 00000000-0000-0000-0000-000000000002 -o none 2>/dev/null || echo "(already assigned)"

log "Scan workspace file share + environment storage"
ST_KEY=$(az storage account keys list -g "$RG" -n "$STORAGE" --query "[0].value" -o tsv)
az storage share-rm create -g "$RG" --storage-account "$STORAGE" -n cgwork --quota 20 -o none 2>/dev/null || true
az containerapp env storage set -g "$RG" -n "$CAE" --storage-name cgwork --azure-file-account-name "$STORAGE" \
  --azure-file-account-key "$ST_KEY" --azure-file-share-name cgwork --access-mode ReadWrite -o none

log "Key Vault secrets (values come from .env / Azure; never printed)"
put() {  # name  -> reads the value from stdin
  local tmp; tmp=$(mktemp); cat > "$tmp"
  local winpath; winpath=$(cygpath -m "$tmp" 2>/dev/null || echo "$tmp")  # az is a Windows program under Git Bash
  if [[ -s "$tmp" ]]; then az keyvault secret set --vault-name "$KV" -n "$1" --file "$winpath" -o none; echo "  set $1"; else echo "  skip $1 (empty)"; fi
  rm -f "$tmp"
}
cd "$ROOT"
"$PY" -W ignore -c "from common.config import get_settings as g; k=g().aoai_api_key; print(k.get_secret_value() if k else '', end='')" | put aoai-api-key
"$PY" -W ignore -c "from common.config import get_settings as g; k=g().search_api_key; print(k.get_secret_value() if k else '', end='')" | put search-api-key
"$PY" -W ignore -c "from common.config import get_settings as g; k=g().a2a_shared_token; print(k.get_secret_value() if k else '', end='')" | put a2a-shared-token
"$PY" -W ignore -c "from common.config import get_settings as g; k=g().webhook_secret; print(k.get_secret_value() if k else '', end='')" | put webhook-secret
"$PY" -W ignore -c "from common.config import get_settings as g; p=g().github_private_key_path; print(open(p).read() if p else '', end='')" | put github-private-key
az storage account show-connection-string -g "$RG" -n "$STORAGE" --query connectionString -o tsv | tr -d '\r\n' | put storage-connection-string
az acr credential show -n "$ACR" --query "passwords[0].value" -o tsv | tr -d '\r\n' | put acr-password

cat > "$HERE/.deploy.env" <<EOF
# Generated by infra/provision_shared.sh - names/endpoints only, no secrets.
PREFIX=$PREFIX
RG=$RG
LOC=$LOC
ACR=$ACR
CAE=$CAE
IDENTITY_ID=$(az identity show -g "$RG" -n "$ID" --query id -o tsv)
KEYVAULT_URL=https://$KV.vault.azure.net/
APPI=$APPI
STORAGE=$STORAGE
EOF
log "done -> infra/.deploy.env written. Next: bash infra/deploy.sh"
