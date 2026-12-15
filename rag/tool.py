"""LangChain tool wrapping retrieval so agents can ground findings and cite sources."""

from __future__ import annotations

from langchain_core.tools import tool

from rag.retrieve import retrieve


def format_passages(passages) -> str:
    blocks = []
    for i, p in enumerate(passages, 1):
        refs = ", ".join(x for x in (p.cwe_id, p.owasp_id) if x)
        blocks.append(f"[{i}] {p.title} ({refs or 'general'})\nSource: {p.citation()}\n{p.content[:1500]}")
    return "\n\n".join(blocks) or "No relevant guidance found."


@tool
def security_knowledge_search(query: str, language: str = "python", cwe_id: str | None = None) -> str:
    """Search OWASP / CWE / secure-coding / organisation-standard guidance.
    Use it to confirm the CWE or OWASP id of an issue and to find the recommended fix.
    Cite the returned 'Source:' lines in the finding explanation."""
    return format_passages(retrieve(query, language=language, k=5, cwe_id=cwe_id))
