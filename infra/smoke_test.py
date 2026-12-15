"""Phase 1 checkpoint: call the chat and embedding deployments with Entra ID (no keys).

Usage:  python infra/smoke_test.py      (reads infra/.deploy.env, then env vars)
"""

from __future__ import annotations

import os
import sys
from pathlib import Path


def load_state() -> None:
    state = Path(__file__).with_name(".deploy.env")
    if state.exists():
        for line in state.read_text().splitlines():
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip())


def main() -> int:
    load_state()
    from azure.identity import DefaultAzureCredential, get_bearer_token_provider
    from openai import AzureOpenAI

    token = get_bearer_token_provider(
        DefaultAzureCredential(), "https://cognitiveservices.azure.com/.default"
    )
    client = AzureOpenAI(
        azure_endpoint=os.environ["AOAI_ENDPOINT"],
        azure_ad_token_provider=token,
        api_version=os.environ.get("AOAI_API_VERSION", "2024-10-21"),
    )
    chat = client.chat.completions.create(
        model=os.environ.get("CHAT_DEPLOYMENT", "chat"),
        messages=[{"role": "user", "content": "Reply with exactly: CodeGuardian OK"}],
        temperature=0,
        max_tokens=10,
    )
    print("chat  :", chat.choices[0].message.content)
    emb = client.embeddings.create(model=os.environ.get("EMBED_DEPLOYMENT", "embed"), input="SQL injection")
    print("embed :", len(emb.data[0].embedding), "dimensions")
    return 0


if __name__ == "__main__":
    sys.exit(main())
