"""Ingest knowledge documents from rag/data into the security-knowledge index.

Each source is a Markdown file with a front-matter block of metadata, for example:

    ---
    source: OWASP Cheat Sheet Series - SQL Injection Prevention
    url: https://cheatsheetseries.owasp.org/cheatsheets/SQL_Injection_Prevention_Cheat_Sheet.html
    topic: injection
    language: python          # or "any"
    owasp_id: A03:2021
    cwe_id: CWE-89
    mandatory: false
    chunking: headings        # headings | single (one chunk per file, e.g. one CWE entry)
    ---

Usage:  python -m rag.ingest [--dry-run]
Re-running is idempotent: chunk ids are deterministic and unchanged chunks are skipped.
"""

from __future__ import annotations

import argparse
import hashlib
import re
from pathlib import Path

import tiktoken

from common.azure_clients import search_client
from rag.search_index import embed_texts, ensure_indexes

DATA = Path(__file__).parent / "data"
TARGET_TOKENS, OVERLAP_TOKENS = 700, 80
_ENC = tiktoken.get_encoding("cl100k_base")
_META_KEYS = ("source", "url", "topic", "language", "owasp_id", "cwe_id", "rule_id", "mandatory")


def parse(path: Path) -> tuple[dict, str]:
    text = path.read_text(encoding="utf-8")
    meta: dict = {}
    if text.startswith("---"):
        head, _, text = text[3:].partition("\n---")
        for line in head.strip().splitlines():
            if ":" in line:
                k, v = line.split(":", 1)
                meta[k.strip()] = v.split("#", 1)[0].strip()
    meta.setdefault("source", path.stem)
    meta["mandatory"] = str(meta.get("mandatory", "false")).lower() == "true"
    return meta, text.strip()


def _split_tokens(text: str) -> list[str]:
    toks = _ENC.encode(text)
    if len(toks) <= TARGET_TOKENS:
        return [text]
    step = TARGET_TOKENS - OVERLAP_TOKENS
    return [_ENC.decode(toks[i : i + TARGET_TOKENS]) for i in range(0, len(toks), step)]


def chunk(meta: dict, body: str) -> list[tuple[str, str]]:
    """Return [(title, content)]. Heading-aware: each section keeps its heading trail as context."""
    if meta.get("chunking") == "single":
        return [(meta["source"], part) for part in _split_tokens(body)]
    sections, trail, buf = [], [], []
    for line in body.splitlines():
        m = re.match(r"^(#{1,4})\s+(.*)", line)
        if m:
            if "".join(buf).strip():
                sections.append((" > ".join(trail), "\n".join(buf)))
            level = len(m.group(1))
            trail = trail[: level - 1] + [m.group(2).strip()]
            buf = []
        else:
            buf.append(line)
    if "".join(buf).strip():
        sections.append((" > ".join(trail), "\n".join(buf)))
    out = []
    for title, content in sections:
        for part in _split_tokens(content.strip()):
            out.append((title or meta["source"], f"{title}\n\n{part}" if title else part))
    return out


def build_docs() -> list[dict]:
    docs = []
    for path in sorted(DATA.rglob("*.md")):
        meta, body = parse(path)
        for i, (title, content) in enumerate(chunk(meta, body)):
            rel = path.relative_to(DATA).as_posix()
            doc_id = hashlib.sha1(f"{rel}#{i}".encode()).hexdigest()  # noqa: S324 - id, not security
            docs.append(
                {
                    "id": doc_id,
                    "title": title,
                    "content": content,
                    "content_hash": hashlib.sha256(content.encode()).hexdigest(),
                    **{k: meta.get(k) for k in _META_KEYS},
                }
            )
    return docs


def main(dry_run: bool = False) -> None:
    docs = build_docs()
    print(f"{len(docs)} chunks from {DATA}")
    if dry_run or not docs:
        for d in docs[:5]:
            print(f"- {d['source']} | {d['title'][:60]} | {len(_ENC.encode(d['content']))} tokens")
        return
    ensure_indexes()
    sc = search_client()
    existing = {}
    for r in sc.search("*", select=["id", "content_hash"], top=100_000):
        existing[r["id"]] = r["content_hash"]
    todo = [d for d in docs if existing.get(d["id"]) != d["content_hash"]]
    stale = [{"id": i} for i in existing.keys() - {d["id"] for d in docs}]
    print(f"{len(todo)} new/changed, {len(docs) - len(todo)} unchanged, {len(stale)} stale")
    vectors = embed_texts([d["content"] for d in todo])
    for d, v in zip(todo, vectors, strict=True):
        d["content_vector"] = v
    for i in range(0, len(todo), 100):  # ~100 docs per upload keeps requests under the size limit
        sc.upload_documents(todo[i : i + 100])
    if stale:
        sc.delete_documents(stale)
    print("ingest complete")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    main(ap.parse_args().dry_run)
