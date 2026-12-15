"""LangChain chat model factory: AOAI_API_KEY if set, otherwise Entra ID token provider."""

from __future__ import annotations

from langchain_openai import AzureChatOpenAI

from common.azure_clients import COGNITIVE_SCOPE, get_credential
from common.config import Settings, get_settings


def get_chat_model(s: Settings | None = None, temperature: float = 0) -> AzureChatOpenAI:
    s = s or get_settings()
    kw = dict(
        azure_endpoint=s.aoai_endpoint,
        azure_deployment=s.chat_deployment,
        api_version=s.aoai_api_version,
        temperature=temperature,
        max_retries=5,  # backoff on 429s
        timeout=120,
    )
    if s.aoai_api_key:
        return AzureChatOpenAI(api_key=s.aoai_api_key.get_secret_value(), **kw)
    from azure.identity import get_bearer_token_provider

    return AzureChatOpenAI(
        azure_ad_token_provider=get_bearer_token_provider(get_credential(), COGNITIVE_SCOPE), **kw
    )
