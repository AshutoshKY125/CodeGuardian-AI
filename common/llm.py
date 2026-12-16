"""LangChain chat model factory: AOAI_API_KEY if set, otherwise Entra ID token provider.

Every model built here carries LLMTelemetry, which emits an `llm.call` span (deployment, token
counts, status; never prompt text) and the cg.llm.tokens / latency / errors metrics (spec 7.3).
"""

from __future__ import annotations

import logging
import time
from typing import Any
from uuid import UUID

from langchain_core.callbacks import BaseCallbackHandler
from langchain_openai import AzureChatOpenAI

from common.azure_clients import COGNITIVE_SCOPE, get_credential
from common.config import Settings, get_settings


def _error_code(exc: BaseException) -> str:
    name, text = type(exc).__name__, str(exc).lower()
    if "ratelimit" in name.lower() or "429" in text:
        return "429"
    if "timeout" in name.lower() or "timed out" in text:
        return "timeout"
    if "content_filter" in text or "content management policy" in text:
        return "content_filter"
    return "other"


class LLMTelemetry(BaseCallbackHandler):
    """One span + metrics per model call. run_inline keeps the caller's trace context (async)."""

    run_inline = True

    def __init__(self, deployment: str) -> None:
        self.deployment = deployment
        self._open: dict[UUID, tuple[Any, float]] = {}

    def on_chat_model_start(self, serialized: dict, messages: list, *, run_id: UUID, **kw: Any) -> None:
        from common.telemetry import service_name, set_attrs, tracer

        sp = tracer.start_span("llm.call")
        set_attrs(sp, deployment=self.deployment, agent=service_name())
        self._open[run_id] = (sp, time.perf_counter())

    def on_llm_end(self, response: Any, *, run_id: UUID, **kw: Any) -> None:
        from common.telemetry import llm_latency_ms, llm_tokens, service_name, set_attrs

        sp, t0 = self._open.pop(run_id, (None, time.perf_counter()))
        usage = _usage(response)
        labels = {"deployment": self.deployment, "agent": service_name()}
        llm_latency_ms.record((time.perf_counter() - t0) * 1000, labels)
        llm_tokens.add(usage[0], labels | {"kind": "prompt"})
        llm_tokens.add(usage[1], labels | {"kind": "completion"})
        if sp is not None:
            set_attrs(sp, tokens_in=usage[0], tokens_out=usage[1], status="ok")
            sp.end()
        from common.logging import get_logger, log_event

        log_event(get_logger("llm"), "llm.call", deployment=self.deployment, agent=service_name(),
                  tokens_in=usage[0], tokens_out=usage[1], status="ok",
                  duration_ms=round((time.perf_counter() - t0) * 1000))  # fmt: skip

    def on_llm_error(self, error: BaseException, *, run_id: UUID, **kw: Any) -> None:
        from opentelemetry.trace import StatusCode

        from common.telemetry import llm_errors, set_attrs

        code = _error_code(error)
        llm_errors.add(1, {"code": code, "deployment": self.deployment})
        from common.logging import get_logger, log_event

        log_event(get_logger("llm"), "llm.call", logging.WARNING, deployment=self.deployment, status="error",
                  error_code={"429": "LLM_RATE_LIMIT", "timeout": "LLM_TIMEOUT",
                              "content_filter": "LLM_CONTENT_FILTER"}.get(code, "LLM_ERROR"))  # fmt: skip
        sp, _ = self._open.pop(run_id, (None, 0.0))
        if sp is not None:
            set_attrs(sp, status="error", error_code=code)
            sp.record_exception(error)
            sp.set_status(StatusCode.ERROR)
            sp.end()


def _usage(response: Any) -> tuple[int, int]:
    """(prompt, completion) tokens from a LangChain LLMResult."""
    tu = (getattr(response, "llm_output", None) or {}).get("token_usage") or {}
    if tu:
        return int(tu.get("prompt_tokens", 0)), int(tu.get("completion_tokens", 0))
    for gens in getattr(response, "generations", []) or []:
        for g in gens:
            um = getattr(getattr(g, "message", None), "usage_metadata", None) or {}
            if um:
                return int(um.get("input_tokens", 0)), int(um.get("output_tokens", 0))
    return 0, 0


def get_chat_model(s: Settings | None = None, temperature: float = 0) -> AzureChatOpenAI:
    s = s or get_settings()
    kw = dict(
        azure_endpoint=s.aoai_endpoint,
        azure_deployment=s.chat_deployment,
        api_version=s.aoai_api_version,
        temperature=temperature,
        max_retries=5,  # backoff on 429s
        timeout=120,
        callbacks=[LLMTelemetry(s.chat_deployment)],
    )
    if s.aoai_api_key:
        return AzureChatOpenAI(api_key=s.aoai_api_key.get_secret_value(), **kw)
    from azure.identity import get_bearer_token_provider

    return AzureChatOpenAI(
        azure_ad_token_provider=get_bearer_token_provider(get_credential(), COGNITIVE_SCOPE), **kw
    )
