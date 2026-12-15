#!/usr/bin/env bash
# Phase 13 - monthly budget alert on the resource group (emails at 50%, 80%, 100%).
# Usage: AMOUNT=50 EMAIL=<you@example.com> bash infra/budget.sh
set -euo pipefail
export MSYS_NO_PATHCONV=1
source "$(dirname "$0")/.deploy.env"
: "${AMOUNT:?set AMOUNT}" "${EMAIL:?set EMAIL}"
SUB=$(az account show --query id -o tsv)
START=$(date -u +%Y-%m-01)
cat > /tmp/cg-budget.json <<JSON
{"properties": {"category": "Cost", "amount": $AMOUNT, "timeGrain": "Monthly",
  "timePeriod": {"startDate": "${START}T00:00:00Z"},
  "notifications": {
    "p50":  {"enabled": true, "operator": "GreaterThan", "threshold": 50,  "contactEmails": ["$EMAIL"]},
    "p80":  {"enabled": true, "operator": "GreaterThan", "threshold": 80,  "contactEmails": ["$EMAIL"]},
    "p100": {"enabled": true, "operator": "GreaterThan", "threshold": 100, "contactEmails": ["$EMAIL"]}}}}
JSON
az rest --method put --body @/tmp/cg-budget.json \
  --url "https://management.azure.com/subscriptions/$SUB/resourceGroups/$RG/providers/Microsoft.Consumption/budgets/codeguardian-monthly?api-version=2023-05-01"
rm -f /tmp/cg-budget.json
echo "budget codeguardian-monthly set to $AMOUNT on $RG"
