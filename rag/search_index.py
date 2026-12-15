"""Azure AI Search index definitions + embedding helpers.

Indexes:
  security-knowledge  - OWASP / CWE / secure-coding / org standards / fix patterns (RAG)
  finding-memory      - confirmed findings for similarity lookup (semantic memory, Phase 7)
Run once:  python -m rag.search_index
"""

from __future__ import annotations

import time

from azure.core.credentials import AzureKeyCredential
from azure.search.documents.indexes import SearchIndexClient
from azure.search.documents.indexes.models import (
    HnswAlgorithmConfiguration,
    SearchableField,
    SearchField,
    SearchFieldDataType,
    SearchIndex,
    SimpleField,
    VectorSearch,
    VectorSearchProfile,
)
from openai import RateLimitError

from common.azure_clients import get_credential, openai_client
from common.config import get_settings


def index_client() -> SearchIndexClient:
    s = get_settings()
    cred = AzureKeyCredential(s.search_api_key.get_secret_value()) if s.search_api_key else get_credential()
    return SearchIndexClient(endpoint=s.search_endpoint, credential=cred)


def _vector_field(dims: int) -> SearchField:
    return SearchField(
        name="content_vector",
        type=SearchFieldDataType.Collection(SearchFieldDataType.Single),
        searchable=True,
        vector_search_dimensions=dims,
        vector_search_profile_name="hnsw-profile",
    )


def _vector_search() -> VectorSearch:
    return VectorSearch(
        algorithms=[HnswAlgorithmConfiguration(name="hnsw")],
        profiles=[VectorSearchProfile(name="hnsw-profile", algorithm_configuration_name="hnsw")],
    )


def knowledge_index(name: str, dims: int) -> SearchIndex:
    f = SimpleField
    return SearchIndex(
        name=name,
        fields=[
            f(name="id", type=SearchFieldDataType.String, key=True),
            SearchableField(name="content", type=SearchFieldDataType.String, analyzer_name="en.microsoft"),
            SearchableField(name="title", type=SearchFieldDataType.String),
            _vector_field(dims),
            f(name="source", type=SearchFieldDataType.String, filterable=True),
            f(name="url", type=SearchFieldDataType.String),
            f(name="topic", type=SearchFieldDataType.String, filterable=True, facetable=True),
            f(name="language", type=SearchFieldDataType.String, filterable=True, facetable=True),
            f(name="cwe_id", type=SearchFieldDataType.String, filterable=True),
            f(name="owasp_id", type=SearchFieldDataType.String, filterable=True),
            f(name="rule_id", type=SearchFieldDataType.String, filterable=True),
            f(name="mandatory", type=SearchFieldDataType.Boolean, filterable=True),
            f(name="content_hash", type=SearchFieldDataType.String, filterable=True),
        ],
        vector_search=_vector_search(),
    )


def memory_index(name: str, dims: int) -> SearchIndex:
    f = SimpleField
    return SearchIndex(
        name=name,
        fields=[
            f(name="id", type=SearchFieldDataType.String, key=True),  # Finding.fingerprint
            SearchableField(name="content", type=SearchFieldDataType.String),
            _vector_field(dims),
            f(name="repo", type=SearchFieldDataType.String, filterable=True),
            f(name="rule_id", type=SearchFieldDataType.String, filterable=True),
            f(name="cwe_id", type=SearchFieldDataType.String, filterable=True),
            f(name="status", type=SearchFieldDataType.String, filterable=True),  # confirmed | false_positive
        ],
        vector_search=_vector_search(),
    )


def ensure_indexes() -> None:
    s = get_settings()
    ic = index_client()
    ic.create_or_update_index(knowledge_index(s.search_index, s.embed_dimensions))
    ic.create_or_update_index(memory_index(s.search_memory_index, s.embed_dimensions))


def embed_texts(texts: list[str], batch: int = 64, retries: int = 5) -> list[list[float]]:
    """Embed in batches with exponential backoff on 429."""
    s, client, out = get_settings(), openai_client(), []
    for i in range(0, len(texts), batch):
        for attempt in range(retries):
            try:
                resp = client.embeddings.create(model=s.embed_deployment, input=texts[i : i + batch])
                out += [d.embedding for d in resp.data]
                break
            except RateLimitError:
                if attempt == retries - 1:
                    raise
                time.sleep(2**attempt)
    return out


if __name__ == "__main__":
    ensure_indexes()
    print("indexes ready")
