"""Deploy (create or update) every CodeGuardian Container App from a generated YAML spec.

Reads names from infra/.deploy.env and non-secret endpoints from .env/common.config.
Secrets are ONLY Key Vault references (resolved by the app's user-assigned identity).
Usage:  python infra/deploy.py --tag <image-tag> [--only orchestrator,scanner-agent]
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess  # noqa: S404 - fixed az argument lists only
import sys
import tempfile
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from common.config import get_settings  # noqa: E402

AZ = "az.cmd" if sys.platform == "win32" else "az"

# name -> (APP start target, ingress external?, min, max, cpu, memory, mounts /work)
APPS = {
    "repo-mcp": ("-m mcp_servers.repo_mcp.server", False, 0, 2, 0.5, "1Gi", True),
    "analysis-mcp": (None, False, 0, 2, 1.0, "2Gi", True),  # own image with the analysers
    "github-mcp": ("-m mcp_servers.github_mcp.server", False, 0, 2, 0.25, "0.5Gi", False),
    "scanner-agent": ("services.scanner_agent.main:app", False, 0, 3, 0.5, "1Gi", False),
    "validator-agent": ("services.validator_agent.main:app", False, 0, 3, 0.5, "1Gi", False),
    "report-agent": ("services.report_agent.main:app", False, 0, 3, 0.5, "1Gi", False),
    "report-validator-agent": ("services.report_validator_agent.main:app", False, 0, 3, 0.5, "1Gi", False),
    "pr-gate-agent": ("services.pr_gate_agent.main:app", False, 0, 3, 0.25, "0.5Gi", False),
    # max 1: graph checkpoints + webhook dedupe are in-memory until a durable saver is added
    "orchestrator": ("services.orchestrator.main:app", True, 1, 1, 0.5, "1Gi", False),
}
SECRET_ENV = {  # Key Vault secret name -> env var (only those present in the vault are wired)
    "aoai-api-key": "AOAI_API_KEY",
    "search-api-key": "SEARCH_API_KEY",
    "storage-connection-string": "STORAGE_CONNECTION_STRING",
    "a2a-shared-token": "A2A_SHARED_TOKEN",
    "webhook-secret": "WEBHOOK_SECRET",
    "github-private-key": "GITHUB_PRIVATE_KEY",
}


def az(*args: str) -> str:
    return subprocess.run([AZ, *args], check=True, capture_output=True, text=True).stdout.strip()  # noqa: S603


def load_deploy_env() -> dict[str, str]:
    out = {}
    for line in (ROOT / "infra" / ".deploy.env").read_text().splitlines():
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            out[k.strip()] = v.strip()
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tag", required=True)
    ap.add_argument("--only", default="")
    a = ap.parse_args()
    d, s = load_deploy_env(), get_settings()
    prefix, rg, kv_url = d["PREFIX"], d["RG"], d["KEYVAULT_URL"].rstrip("/")
    kv_name = kv_url.split("//")[1].split(".")[0]
    identity_id = d["IDENTITY_ID"]
    client_id = az("identity", "show", "--ids", identity_id, "--query", "clientId", "-o", "tsv")
    cae = json.loads(az("containerapp", "env", "show", "-g", rg, "-n", d["CAE"], "-o", "json"))
    domain, cae_id = cae["properties"]["defaultDomain"], cae["id"]
    # Telemetry goes to an OTel Collector (Phase 13); set OTEL_COLLECTOR_URL when one runs in the environment.
    otlp = os.environ.get("OTEL_COLLECTOR_URL", "")
    present = set(
        az("keyvault", "secret", "list", "--vault-name", kv_name, "--query", "[].name", "-o", "tsv").split()
    )
    registry = f"{d['ACR']}.azurecr.io"

    def fqdn(name: str) -> str:
        return f"https://{prefix}-{name}.internal.{domain}"

    base_env = {
        "AZURE_CLIENT_ID": client_id,  # DefaultAzureCredential -> user-assigned identity (Cosmos)
        "AOAI_ENDPOINT": s.aoai_endpoint, "AOAI_API_VERSION": s.aoai_api_version,
        "CHAT_DEPLOYMENT": s.chat_deployment, "EMBED_DEPLOYMENT": s.embed_deployment,
        "EMBED_DIMENSIONS": str(s.embed_dimensions),
        "SEARCH_ENDPOINT": s.search_endpoint, "SEARCH_INDEX": s.search_index,
        "SEARCH_MEMORY_INDEX": s.search_memory_index,
        "COSMOS_ENDPOINT": s.cosmos_endpoint, "COSMOS_DB": s.cosmos_db,
        "REPORT_CONTAINER": s.report_container,
        "GITHUB_APP_ID": s.github_app_id, "FEEDBACK_REVIEWERS": s.feedback_reviewers,
        "FOUNDRY_PROJECT_ENDPOINT": s.foundry_project_endpoint, "FOUNDRY_AGENT_ID": s.foundry_agent_id,
        "OTEL_EXPORTER_OTLP_ENDPOINT": otlp, "DEPLOY_ENV": "azure",
        "AGENT_TRANSPORT": "a2a", "CG_WORK_ROOT": "/work", "MCP_HOST": "0.0.0.0", "PORT": "8000",  # noqa: S104
        "LOG_LEVEL": "INFO",
        "REPO_MCP_URL": f"{fqdn('repo-mcp')}/mcp", "ANALYSIS_MCP_URL": f"{fqdn('analysis-mcp')}/mcp",
        "GITHUB_MCP_URL": f"{fqdn('github-mcp')}/mcp",
        "SCANNER_A2A_URL": fqdn("scanner-agent"), "VALIDATOR_A2A_URL": fqdn("validator-agent"),
        "REPORT_A2A_URL": fqdn("report-agent"), "REPORT_VALIDATOR_A2A_URL": fqdn("report-validator-agent"),
        "PRGATE_A2A_URL": fqdn("pr-gate-agent"),
    }  # fmt: skip
    secrets = [{"name": n, "keyVaultUrl": f"{kv_url}/secrets/{n}", "identity": identity_id}
               for n in sorted(present & (set(SECRET_ENV) | {"acr-password"}))]  # fmt: skip
    secret_env = [{"name": SECRET_ENV[n], "secretRef": n} for n in sorted(present & set(SECRET_ENV))]
    only = {x.strip() for x in a.only.split(",") if x.strip()}

    for name, (target, external, mn, mx, cpu, mem, mount) in APPS.items():
        if only and name not in only:
            continue
        full = f"{prefix}-{name}"
        image = f"{registry}/{'analysis-mcp' if name == 'analysis-mcp' else 'codeguardian'}:{a.tag}"
        env = [{"name": k, "value": v} for k, v in base_env.items() if v] + secret_env
        env.append({"name": "A2A_PUBLIC_URL", "value": fqdn(name)})
        if target:
            env.append({"name": "APP", "value": target})
        container = {
            "name": "app", "image": image, "env": env, "resources": {"cpu": cpu, "memory": mem},
            # Liveness restarts a hung process; readiness (Phase 15) keeps traffic away while Azure
            # dependencies are unreachable (/ready caches its checks for 60 s).
            "probes": [{"type": "Liveness", "httpGet": {"path": "/health", "port": 8000},
                        "initialDelaySeconds": 10, "periodSeconds": 30},
                       {"type": "Readiness", "httpGet": {"path": "/ready", "port": 8000},
                        "initialDelaySeconds": 15, "periodSeconds": 60, "timeoutSeconds": 15}],
        }  # fmt: skip
        template = {"containers": [container], "scale": {"minReplicas": mn, "maxReplicas": mx,
                    "rules": [{"name": "http", "http": {"metadata": {"concurrentRequests": "10"}}}]}}  # fmt: skip
        if mount:
            container["volumeMounts"] = [{"volumeName": "work", "mountPath": "/work"}]
            template["volumes"] = [{"name": "work", "storageName": "cgwork", "storageType": "AzureFile"}]
        spec = {
            "location": d["LOC"],
            "identity": {"type": "UserAssigned", "userAssignedIdentities": {identity_id: {}}},
            "properties": {
                "managedEnvironmentId": cae_id,
                "configuration": {
                    "activeRevisionsMode": "Single",
                    "ingress": {"external": external, "targetPort": 8000, "transport": "auto"},
                    "registries": [
                        {"server": registry, "username": d["ACR"], "passwordSecretRef": "acr-password"}
                    ],
                    "secrets": secrets,
                },
                "template": template,
            },
        }
        with tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False) as fh:
            yaml.safe_dump(spec, fh)
        exists = subprocess.run([AZ, "containerapp", "show", "-g", rg, "-n", full, "-o", "none"],  # noqa: S603
                                capture_output=True).returncode == 0  # fmt: skip
        print(
            f"{'update' if exists else 'create'} {full} ({'external' if external else 'internal'}) ...",
            flush=True,
        )
        az(
            "containerapp",
            "update" if exists else "create",
            "-g",
            rg,
            "-n",
            full,
            "--yaml",
            fh.name,
            "-o",
            "none",
        )
        Path(fh.name).unlink()

    fq = az("containerapp", "show", "-g", rg, "-n", f"{prefix}-orchestrator", "--query",
            "properties.configuration.ingress.fqdn", "-o", "tsv")  # fmt: skip
    print(f"\nOrchestrator: https://{fq}/health\nGitHub webhook URL: https://{fq}/webhooks/github")


if __name__ == "__main__":
    main()
