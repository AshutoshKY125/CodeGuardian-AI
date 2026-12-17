"""Configuration loader (Appendix B keys). Values come from env vars or a local .env.

Authentication: every *_KEY / *_CONNECTION_STRING field is OPTIONAL and meant for
local development only. Leave it blank and the code uses Microsoft Entra ID
(DefaultAzureCredential: `az login` locally, managed identity in Azure).
In Azure, secrets come from Key Vault via Container Apps secretrefs; never commit them.
See study/00_resources_setup.md for where each value comes from.
"""

from __future__ import annotations

from functools import lru_cache
from urllib.parse import urlparse

from pydantic import SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        env_ignore_empty=True,  # blank = unset
    )

    # Azure OpenAI
    aoai_endpoint: str = ""
    aoai_api_version: str = "2024-10-21"
    chat_deployment: str = "chat"
    embed_deployment: str = "embed"
    embed_dimensions: int = 3072  # text-embedding-3-large; 1536 for -small
    aoai_api_key: SecretStr | None = None  # optional, local dev only

    # Knowledge + storage
    search_endpoint: str = ""
    search_index: str = "security-knowledge"
    search_memory_index: str = "finding-memory"
    search_api_key: SecretStr | None = None  # optional, local dev only
    cosmos_endpoint: str = ""
    cosmos_db: str = "codeguardian"
    cosmos_key: SecretStr | None = None  # optional, local dev only
    blob_account_url: str = ""
    report_container: str = "reports"
    storage_connection_string: SecretStr | None = None  # optional, local dev only
    keyvault_url: str = ""

    # GitHub
    webhook_secret: SecretStr | None = None
    github_app_id: str = ""
    github_private_key: SecretStr | None = None  # PEM contents (Key Vault in Azure)
    github_private_key_path: str = ""  # local dev: path to the downloaded .pem
    github_token: SecretStr | None = None  # local dev: fine-grained PAT for experiments

    # Observability (Phase 13): OTLP/HTTP collector endpoint; blank = telemetry off (tests, scripts)
    otel_exporter_otlp_endpoint: str = ""
    deploy_env: str = "local"

    # MCP servers
    repo_mcp_url: str = "http://localhost:8101/mcp"
    analysis_mcp_url: str = "http://localhost:8102/mcp"
    github_mcp_url: str = "http://localhost:8103/mcp"

    # A2A agents
    scanner_a2a_url: str = "http://localhost:8201"
    validator_a2a_url: str = "http://localhost:8202"
    report_a2a_url: str = "http://localhost:8203"
    report_validator_a2a_url: str = "http://localhost:8204"
    prgate_a2a_url: str = "http://localhost:8205"

    # Agent transport (Phase 9): "local" = in-process calls, "a2a" = call agent services over A2A
    agent_transport: str = "local"
    a2a_call_timeout_seconds: int = 300
    a2a_shared_token: SecretStr | None = None  # local/Compose service auth; Entra ID in Azure (Phase 12)

    # Foundry
    foundry_project_endpoint: str = ""
    foundry_agent_id: str = ""

    # Safety and cost limits
    max_files: int = 200
    max_tokens_per_file: int = 6000
    max_tokens_per_scan: int = 150_000  # Phase 18: all agents' LLM tokens for one scan; 0 = unlimited
    scan_timeout_seconds: int = 600
    max_report_rebuilds: int = 2

    # Memory / feedback (Phase 7): comma-separated users allowed to suppress findings or override blocks
    feedback_reviewers: str = ""
    demo_repo: str = ""  # owner/name pre-filled in the web UI

    log_level: str = "INFO"

    @field_validator("aoai_endpoint")
    @classmethod
    def _base_endpoint(cls, v: str) -> str:
        """Accept a pasted deployment/target URI (e.g. .../openai/v1/responses): keep scheme://host/."""
        u = urlparse(v.strip())
        return f"{u.scheme}://{u.netloc}/" if u.scheme and u.netloc else v


@lru_cache
def get_settings() -> Settings:
    return Settings()
