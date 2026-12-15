#!/usr/bin/env bash
# Phase 12 - build the images in ACR (no local Docker needed) and deploy all Container Apps.
# Prereq: infra/provision_shared.sh (or provision.sh) has written infra/.deploy.env.
# Usage (Git Bash):  bash infra/deploy.sh            SKIP_BUILD=1 TAG=<tag> bash infra/deploy.sh
set -euo pipefail
export MSYS_NO_PATHCONV=1
HERE="$(cd "$(dirname "$0")" && pwd)"; ROOT="$(dirname "$HERE")"
source "$HERE/.deploy.env"
TAG="${TAG:-$(git -C "$ROOT" rev-parse --short HEAD 2>/dev/null || date +%Y%m%d%H%M)}"
PY="$ROOT/.venv/Scripts/python"; [[ -x "$PY" ]] || PY=python
W=$(cygpath -m "$ROOT" 2>/dev/null || echo "$ROOT")  # Windows-form path for az under Git Bash

if [[ "${SKIP_BUILD:-0}" != "1" ]]; then
  # One image for all Python services (APP selects the entrypoint at runtime) + the analysers image.
  echo "==> az acr build codeguardian:$TAG";  az acr build -r "$ACR" -t "codeguardian:$TAG" -f "$W/Dockerfile" "$W" -o none
  echo "==> az acr build analysis-mcp:$TAG";  az acr build -r "$ACR" -t "analysis-mcp:$TAG" -f "$W/mcp_servers/analysis_mcp/Dockerfile" "$W" -o none
fi
"$PY" "$W/infra/deploy.py" --tag "$TAG" ${ONLY:+--only "$ONLY"}
