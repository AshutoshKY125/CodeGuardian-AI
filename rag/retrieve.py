"""Hybrid (keyword + vector) retrieval over the security-knowledge index."""

from __future__ import annotations

import re
from dataclasses import dataclass

from azure.search.documents.models import VectorizedQuery

from common.azure_clients import search_client
from rag.search_index import embed_texts

_SAFE_VALUE = re.compile(r"^[A-Za-z0-9:._ -]{1,40}$")  # allow-list values used in OData filters


@dataclass
class Passage:
    content: str
    source: str
    url: str | None
    title: str
    cwe_id: str | None
    owasp_id: str | None
    score: float

    def citation(self) -> str:
        return f"{self.source}" + (f" <{self.url}>" if self.url else "")


def _filter(language: str | None, cwe_id: str | None) -> str | None:
    parts = []
    if language:
        if not _SAFE_VALUE.match(language):
            raise ValueError("bad language filter")
        parts.append(f"(language eq '{language}' or language eq 'any')")
    if cwe_id:
        if not _SAFE_VALUE.match(cwe_id):
            raise ValueError("bad cwe filter")
        parts.append(f"cwe_id eq '{cwe_id}'")
    return " and ".join(parts) or None


def retrieve(
    query: str, language: str | None = "python", k: int = 5, cwe_id: str | None = None
) -> list[Passage]:
    from common.config import get_settings
    from common.telemetry import rag_empty, rag_latency_ms, set_attrs, span, timed

    index = get_settings().search_index
    with span("rag.retrieve", index=index, k=k, cwe=cwe_id) as sp, timed(rag_latency_ms, index=index):
        vec = embed_texts([query])[0]
        vq = VectorizedQuery(vector=vec, k_nearest_neighbors=max(k, 10), fields="content_vector")
        results = list(search_client().search(
            search_text=query,
            vector_queries=[vq],
            filter=_filter(language, cwe_id),
            select=["content", "source", "url", "title", "cwe_id", "owasp_id"],
            top=k,
        ))  # fmt: skip
        set_attrs(sp, hits=len(results))
    if not results:
        rag_empty.add(1, {"index": index})
    return [
        Passage(
            content=r["content"],
            source=r.get("source") or "",
            url=r.get("url"),
            title=r.get("title") or "",
            cwe_id=r.get("cwe_id"),
            owasp_id=r.get("owasp_id"),
            score=r["@search.score"],
        )
        for r in results
    ]
