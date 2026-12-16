"""Daily smoke test: every Azure dependency answers with the keys in .env (nothing printed but status).

Usage:  python infra/smoke_daily.py      (exit code 1 if any check fails)
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from common.azure_clients import blob_service_client, cosmos_client, openai_client, search_client  # noqa: E402
from common.config import get_settings  # noqa: E402


def _chat() -> str:
    s = get_settings()
    r = openai_client().chat.completions.create(
        model=s.chat_deployment, messages=[{"role": "user", "content": "Reply with the word OK."}],
        temperature=0, max_tokens=5,
    )  # fmt: skip
    return r.choices[0].message.content.strip()


def _embed() -> str:
    s = get_settings()
    v = openai_client().embeddings.create(model=s.embed_deployment, input=["sql injection"]).data[0].embedding
    assert len(v) == s.embed_dimensions, f"{len(v)} dims, expected {s.embed_dimensions}"
    return f"{len(v)} dims"


def _search() -> str:
    return f"{search_client().get_document_count()} docs in {get_settings().search_index}"


def _cosmos() -> str:
    db = cosmos_client().get_database_client(get_settings().cosmos_db)
    names = sorted(c["id"] for c in db.list_containers())
    assert {"findings", "feedback", "runs"} <= set(names), names
    return ", ".join(names)


def _blob() -> str:
    c = blob_service_client().get_container_client(get_settings().report_container)
    assert c.exists(), "container missing"
    return f"container {c.container_name} ok"


def main() -> int:
    ok = True
    for name, fn in [
        ("chat", _chat),
        ("embed", _embed),
        ("search", _search),
        ("cosmos", _cosmos),
        ("blob", _blob),
    ]:
        try:
            print(f"  PASS  {name:7} {fn()}")
        except Exception as exc:  # report and continue so every dependency is checked
            ok = False
            print(f"  FAIL  {name:7} {type(exc).__name__}: {str(exc)[:160]}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
