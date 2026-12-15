"""One place that builds Azure SDK clients.

Rule: if a key/connection string is set in config (local dev only) use it, otherwise use
Microsoft Entra ID through DefaultAzureCredential (`az login` locally, managed identity in
Azure). Services should always get clients from here so auth is consistent everywhere.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING

from common.config import Settings, get_settings

if TYPE_CHECKING:
    from azure.cosmos import CosmosClient
    from azure.search.documents import SearchClient
    from azure.storage.blob import BlobServiceClient
    from openai import AzureOpenAI

COGNITIVE_SCOPE = "https://cognitiveservices.azure.com/.default"


@lru_cache
def get_credential():
    from azure.identity import DefaultAzureCredential

    return DefaultAzureCredential()


def _require(value: str, name: str) -> str:
    if not value:
        raise RuntimeError(f"{name} is not configured. Set it in .env (see study/00_resources_setup.md).")
    return value


def openai_client(s: Settings | None = None) -> AzureOpenAI:
    from openai import AzureOpenAI

    s = s or get_settings()
    endpoint = _require(s.aoai_endpoint, "AOAI_ENDPOINT")
    if s.aoai_api_key:
        return AzureOpenAI(
            azure_endpoint=endpoint, api_key=s.aoai_api_key.get_secret_value(), api_version=s.aoai_api_version
        )
    from azure.identity import get_bearer_token_provider

    return AzureOpenAI(
        azure_endpoint=endpoint,
        azure_ad_token_provider=get_bearer_token_provider(get_credential(), COGNITIVE_SCOPE),
        api_version=s.aoai_api_version,
    )


def search_client(index_name: str | None = None, s: Settings | None = None) -> SearchClient:
    from azure.core.credentials import AzureKeyCredential
    from azure.search.documents import SearchClient

    s = s or get_settings()
    endpoint = _require(s.search_endpoint, "SEARCH_ENDPOINT")
    cred = AzureKeyCredential(s.search_api_key.get_secret_value()) if s.search_api_key else get_credential()
    return SearchClient(endpoint=endpoint, index_name=index_name or s.search_index, credential=cred)


def cosmos_client(s: Settings | None = None) -> CosmosClient:
    from azure.cosmos import CosmosClient

    s = s or get_settings()
    endpoint = _require(s.cosmos_endpoint, "COSMOS_ENDPOINT")
    cred = s.cosmos_key.get_secret_value() if s.cosmos_key else get_credential()
    return CosmosClient(endpoint, credential=cred)


def blob_service_client(s: Settings | None = None) -> BlobServiceClient:
    from azure.storage.blob import BlobServiceClient

    s = s or get_settings()
    if s.storage_connection_string:
        value = s.storage_connection_string.get_secret_value().strip()
        if any(k in value for k in ("AccountKey=", "SharedAccessSignature=", "BlobEndpoint=")):
            return BlobServiceClient.from_connection_string(value)
        if s.blob_account_url:  # an account key pasted instead of a connection string: accept it
            return BlobServiceClient(account_url=s.blob_account_url, credential=value)
        raise RuntimeError("STORAGE_CONNECTION_STRING is neither a connection string nor an account key")
    return BlobServiceClient(
        account_url=_require(s.blob_account_url, "BLOB_ACCOUNT_URL"), credential=get_credential()
    )


def github_private_key(s: Settings | None = None) -> str:
    """PEM for the GitHub App: from GITHUB_PRIVATE_KEY (Key Vault) or GITHUB_PRIVATE_KEY_PATH (local)."""
    s = s or get_settings()
    if s.github_private_key:
        return s.github_private_key.get_secret_value()
    if s.github_private_key_path:
        return Path(s.github_private_key_path).read_text(encoding="utf-8")
    raise RuntimeError("Set GITHUB_PRIVATE_KEY_PATH (local) or GITHUB_PRIVATE_KEY (Key Vault).")
