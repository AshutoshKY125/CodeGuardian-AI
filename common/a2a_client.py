"""A2A client for CodeGuardian agents: timeout -> retry once -> fail closed (a2a-sdk 1.x; version-sensitive).

There is no code path that returns "empty findings" on failure: callers get AgentCallError and the
graph routes to `fail` (BLOCK).
"""

from __future__ import annotations

import asyncio
import random
import time
import uuid
from typing import TypeVar

import httpx
from a2a.client import A2ACardResolver, A2AClientError, ClientConfig, create_client
from a2a.types import Message, Part, Role, SendMessageRequest, Task, TaskState
from google.protobuf.json_format import MessageToDict
from pydantic import BaseModel, ValidationError

from common.budget import current as current_budget
from common.config import get_settings
from common.errors import ErrorCode, code_in_text, is_retryable
from common.logging import get_logger

log = get_logger("a2a.client")
JSON = "application/json"
OutT = TypeVar("OutT", bound=BaseModel)


class AgentCallError(RuntimeError):
    """A failed agent call. `code` is the taxonomy code (spec 7.9): the remote agent's root cause when
    it reported one ("[CODE]" in the failed task's status), otherwise the transport-level cause."""

    def __init__(self, agent: str, skill: str, reason: str, retryable: bool,
                 code: ErrorCode = ErrorCode.A2A_UNREACHABLE) -> None:  # fmt: skip
        super().__init__(f"[{code}] {agent}.{skill} failed: {reason}")
        self.agent, self.skill, self.reason, self.retryable, self.code = agent, skill, reason, retryable, code


def backoff_seconds(attempt: int, base: float = 1.0, cap: float = 20.0) -> float:
    """Exponential backoff with full jitter: attempt 1 -> up to 1 s, 2 -> 2 s, 3 -> 4 s ... (capped)."""
    return random.uniform(0, min(cap, base * 2 ** (attempt - 1)))  # noqa: S311 - jitter, not crypto


class _Bearer(httpx.Auth):
    def __init__(self, token: str) -> None:
        self.token = token

    def auth_flow(self, request):
        request.headers["Authorization"] = f"Bearer {self.token}"
        yield request


class A2AAgentClient:
    def __init__(self, name: str, base_url: str, *, call_timeout_s: float, max_attempts: int = 2) -> None:
        tok = get_settings().a2a_shared_token
        self.name, self.base_url = name, base_url.rstrip("/")
        self.call_timeout_s, self.max_attempts = call_timeout_s, max_attempts  # 2 attempts = one retry
        self._http = httpx.AsyncClient(
            auth=_Bearer(tok.get_secret_value()) if tok else None,
            timeout=httpx.Timeout(connect=5.0, read=call_timeout_s, write=30.0, pool=5.0),
        )
        self._client = None

    async def _get_client(self):
        if self._client is None:
            card = await A2ACardResolver(self._http, self.base_url).get_agent_card()
            self._client = await create_client(
                card, client_config=ClientConfig(streaming=False, httpx_client=self._http)
            )
        return self._client

    async def call(
        self,
        skill: str,
        payload: BaseModel,
        output_model: type[OutT],
        *,
        scan_id: str,
        deadline: float | None = None,
    ) -> OutT:
        """deadline: epoch seconds (the graph's global scan deadline)."""
        last: AgentCallError | None = None
        for attempt in range(1, self.max_attempts + 1):
            budget = (
                self.call_timeout_s if deadline is None else min(self.call_timeout_s, deadline - time.time())
            )
            if budget <= 1:
                raise AgentCallError(self.name, skill, "global scan deadline reached", retryable=False,
                                     code=ErrorCode.SCAN_TIMEOUT)  # fmt: skip
            tokens = current_budget()
            if tokens is not None and tokens.exhausted:  # Phase 18: per-scan token budget spent
                why = f"token budget of {tokens.limit} spent"
                raise AgentCallError(self.name, skill, why, retryable=False, code=ErrorCode.BUDGET_EXCEEDED)
            started = time.monotonic()
            try:
                async with asyncio.timeout(budget):
                    result = await self._call_once(skill, payload, output_model, scan_id)
                log.info(
                    "a2a %s.%s ok attempt=%d %.1fs", self.name, skill, attempt, time.monotonic() - started
                )
                return result
            except AgentCallError as exc:
                last = exc
            except TimeoutError:
                last = AgentCallError(self.name, skill, f"timeout after {budget:.0f}s", retryable=True)
            except httpx.HTTPStatusError as exc:
                status = exc.response.status_code
                code = ErrorCode.A2A_AUTH if status in (401, 403) else ErrorCode.A2A_UNREACHABLE
                last = AgentCallError(self.name, skill, f"http {status}", retryable=status in (502, 503, 504),
                                      code=code)  # fmt: skip
            except (httpx.TransportError, A2AClientError) as exc:
                last = AgentCallError(self.name, skill, f"transport: {type(exc).__name__}", retryable=True)
            self._client = None  # re-resolve the card next time
            log.warning("a2a %s.%s attempt=%d failed: %s", self.name, skill, attempt, last.reason)
            if not last.retryable or attempt == self.max_attempts:
                break
            from common.telemetry import retries_total

            retries_total.add(1, {"component": self.name, "error_code": str(last.code)})
            await asyncio.sleep(backoff_seconds(attempt))
        assert last is not None
        raise last

    async def _call_once(
        self, skill: str, payload: BaseModel, output_model: type[OutT], scan_id: str
    ) -> OutT:
        client = await self._get_client()
        message = Message(
            role=Role.ROLE_USER,
            message_id=str(uuid.uuid4()),
            context_id=scan_id,
            parts=[Part(text=payload.model_dump_json(), media_type=JSON)],
            metadata={"skill": skill, "scan_id": scan_id}
            | ({"token_budget": b.remaining} if (b := current_budget()) is not None and b.limit else {}),
        )
        task: Task | None = None
        async for event in client.send_message(SendMessageRequest(message=message)):
            if event.HasField("task"):
                task = event.task
            elif event.HasField("message"):
                raise AgentCallError(self.name, skill, "agent replied with a message, expected a task", False)
        if task is None:
            raise AgentCallError(self.name, skill, "no task in response", retryable=True)
        state = task.status.state
        if state == TaskState.TASK_STATE_REJECTED:
            raise AgentCallError(self.name, skill, "rejected by agent", retryable=False,
                                 code=ErrorCode.INTERNAL_ERROR)  # fmt: skip
        if state != TaskState.TASK_STATE_COMPLETED:
            text = " ".join(p.text for p in task.status.message.parts if p.HasField("text"))
            code = code_in_text(text) or ErrorCode.INTERNAL_ERROR
            raise AgentCallError(self.name, skill, f"task ended in {TaskState.Name(state)}",
                                 retryable=is_retryable(code), code=code)  # fmt: skip
        for artifact in task.artifacts:
            if (b := current_budget()) is not None and artifact.HasField("metadata"):
                b.charge(int(MessageToDict(artifact.metadata).get("tokens_used") or 0))
            for part in artifact.parts:
                if part.HasField("text") and part.media_type == JSON:
                    try:
                        return output_model.model_validate_json(part.text)
                    except ValidationError:
                        raise AgentCallError(
                            self.name, skill, "artifact failed schema validation", False
                        ) from None
        raise AgentCallError(self.name, skill, "no JSON artifact", retryable=False)

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.close()
        await self._http.aclose()
