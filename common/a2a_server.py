"""Generic A2A service builder (a2a-sdk 1.x; version-sensitive).

Each agent service declares its skills as {skill_id: Skill(input_model, output_model, fn)} and calls
build_a2a_app(). The skill is chosen from message metadata through an explicit table (never by an
LLM); input and output are validated JSON text parts; errors return generic text (details stay in
logs, tagged with scan_id). Inbound calls need `Authorization: Bearer <A2A_SHARED_TOKEN>` (local
and Compose); Phase 12 replaces this with Entra ID tokens. The agent card stays public.
"""

from __future__ import annotations

import hmac
import os
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from a2a.server.agent_execution import AgentExecutor, RequestContext
from a2a.server.events import EventQueue
from a2a.server.request_handlers import DefaultRequestHandler
from a2a.server.routes import add_a2a_routes_to_fastapi, create_agent_card_routes, create_jsonrpc_routes
from a2a.server.tasks import InMemoryTaskStore, TaskUpdater
from a2a.types import (
    AgentCapabilities,
    AgentCard,
    AgentInterface,
    AgentSkill,
    HTTPAuthSecurityScheme,
    Message,
    Part,
    SecurityRequirement,
    SecurityScheme,
    StringList,
    Task,
    TaskState,
    TaskStatus,
)
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from google.protobuf.json_format import MessageToDict
from pydantic import BaseModel, ValidationError

from common.config import get_settings
from common.logging import get_logger, log_event, scan_id_var, setup_logging

JSON = "application/json"
RPC_PATH = "/a2a/jsonrpc"


@dataclass(frozen=True)
class Skill:
    input_model: type[BaseModel]
    output_model: type[BaseModel]
    fn: Callable[[BaseModel], Awaitable[BaseModel]]
    description: str = ""


class InputRejected(ValueError):
    """Raise from a skill to reject a task (not retryable)."""


def build_card(name: str, description: str, skills: dict[str, Skill], version: str) -> AgentCard:
    public_url = os.environ.get("A2A_PUBLIC_URL", "http://localhost:8000").rstrip("/")
    return AgentCard(
        name=name,
        description=description,
        version=version,
        capabilities=AgentCapabilities(streaming=False, push_notifications=False),
        default_input_modes=[JSON],
        default_output_modes=[JSON],
        skills=[
            AgentSkill(
                id=sid,
                name=sid.replace("_", " "),
                tags=["codeguardian"],
                input_modes=[JSON],
                output_modes=[JSON],
                description=s.description
                or f"Input {s.input_model.__name__}, output {s.output_model.__name__} (JSON)",
            )
            for sid, s in skills.items()
        ],
        supported_interfaces=[
            AgentInterface(protocol_binding="JSONRPC", protocol_version="1.0", url=f"{public_url}{RPC_PATH}")
        ],
        security_schemes={
            "bearer": SecurityScheme(http_auth_security_scheme=HTTPAuthSecurityScheme(scheme="bearer"))
        },
        security_requirements=[SecurityRequirement(schemes={"bearer": StringList(list=[])})],
    )


def _metadata(context: RequestContext) -> dict:
    meta = dict(context.metadata or {})
    if context.message is not None:
        meta.update(MessageToDict(context.message.metadata))
    return meta


def _json_payload(message: Message) -> str:
    for part in message.parts:
        if part.HasField("text") and part.media_type in ("", JSON):
            return part.text
    raise ValueError("no JSON text part in message")


# Span names from the monitoring spec (7.5), one per agent step.
SKILL_SPAN = {"scan_files": "agent.scan", "scan_diff": "agent.scan", "validate_findings": "agent.validate",
              "build_report": "agent.report", "validate_report": "agent.validate_report",
              "decide_pr": "gate.decide", "publish_result": "gate.publish"}  # fmt: skip


def _result_attrs(result: BaseModel) -> dict:
    """Counts and outcomes only (never content) for the step span."""
    d, out = result.model_dump(mode="json"), {}
    for key in ("findings", "validated", "rejected", "suppressed", "defects", "blocking"):
        if isinstance(d.get(key), list):
            out[f"{key}_count"] = len(d[key])
    for key in ("approved", "complete", "decision", "files_scanned"):
        if isinstance(d.get(key), str | bool | int):
            out[key] = d[key]
    return out


class SkillExecutor(AgentExecutor):
    def __init__(self, name: str, skills: dict[str, Skill]) -> None:
        self.skills = skills
        self.log = get_logger(f"{name}.a2a")

    async def execute(self, context: RequestContext, event_queue: EventQueue) -> None:
        msg, task_id, context_id = context.message, context.task_id, context.context_id
        if msg is None or not task_id or not context_id:
            return
        await event_queue.enqueue_event(
            Task(
                id=task_id,
                context_id=context_id,
                status=TaskStatus(state=TaskState.TASK_STATE_SUBMITTED),
                history=[msg],
            )
        )
        updater = TaskUpdater(event_queue=event_queue, task_id=task_id, context_id=context_id)
        meta = _metadata(context)
        token = scan_id_var.set(str(meta.get("scan_id") or "") or None)
        # Phase 18: the orchestrator sends the scan's remaining token budget; LLM calls are checked against it
        from common.budget import TokenBudget, budget_var

        limit = meta.get("token_budget")
        budget = TokenBudget(int(limit)) if limit not in (None, "") else None
        if budget is not None and budget.limit is None:  # 0 left: nothing may be spent
            budget.limit, budget.used = 1, 1
        budget_token = budget_var.set(budget)
        try:
            skill = self.skills.get(str(meta.get("skill")))
            if skill is None:
                await updater.reject(updater.new_agent_message([Part(text="unknown or missing skill")]))
                return
            try:
                payload = skill.input_model.model_validate_json(_json_payload(msg))
            except (ValidationError, ValueError):
                self.log.warning("rejecting %s: invalid input", meta.get("skill"))  # never echo the input
                await updater.reject(updater.new_agent_message([Part(text="input failed schema validation")]))
                return
            await updater.start_work()
            from common.telemetry import record_error, service_name, set_attrs, span, step_duration_ms, timed

            skill_id = str(meta.get("skill"))
            try:
                with (span(SKILL_SPAN.get(skill_id, f"agent.{skill_id}"), scan_id=meta.get("scan_id"),
                           skill=skill_id, agent=service_name()) as sp,
                      timed(step_duration_ms, agent=service_name(), step=skill_id)):  # fmt: skip
                    t0 = time.perf_counter()
                    try:
                        result = await skill.fn(payload)
                    except Exception as exc:
                        code = record_error(exc, service_name())
                        self.log.error("agent.step.failed", exc_info=exc, extra={"ctx": {
                            "agent": service_name(), "step": skill_id, "error_code": code,
                            "duration_ms": round((time.perf_counter() - t0) * 1000)}})  # fmt: skip
                        raise
                    set_attrs(sp, **_result_attrs(result))
                    log_event(self.log, "agent.step.completed", agent=service_name(), step=skill_id,
                              duration_ms=round((time.perf_counter() - t0) * 1000), status="ok",
                              **_result_attrs(result))  # fmt: skip
            except InputRejected as exc:
                await updater.reject(updater.new_agent_message([Part(text=str(exc)[:300])]))
                return
            await updater.add_artifact(
                parts=[Part(text=result.model_dump_json(), media_type=JSON)],
                name="result",
                last_chunk=True,
                metadata={"tokens_used": budget.used if budget is not None else 0},
            )
            await updater.complete()
        except Exception as exc:
            from common.errors import classify

            # Only the code crosses the boundary (never exception text): the orchestrator reads it back.
            code = classify(exc)
            await updater.failed(
                updater.new_agent_message([Part(text=f"internal error [{code}]; see agent logs")])
            )
        finally:
            budget_var.reset(budget_token)
            scan_id_var.reset(token)

    async def cancel(self, context: RequestContext, event_queue: EventQueue) -> None:
        await TaskUpdater(
            event_queue=event_queue, task_id=context.task_id or "", context_id=context.context_id or ""
        ).cancel()


def build_a2a_app(name: str, description: str, skills: dict[str, Skill], version: str = "0.9.0",
                  ready_checks: dict | None = None) -> FastAPI:  # fmt: skip
    setup_logging(get_settings().log_level, name)
    from common.telemetry import init_telemetry

    card = build_card(name, description, skills, version)
    handler = DefaultRequestHandler(
        agent_executor=SkillExecutor(name, skills), task_store=InMemoryTaskStore(), agent_card=card
    )
    app = FastAPI(title=name, version=version)
    init_telemetry(name, app)  # traces incoming A2A calls, continuing the orchestrator's trace

    @app.middleware("http")
    async def require_token(request: Request, call_next):
        if request.url.path.startswith("/a2a"):
            expected = get_settings().a2a_shared_token
            got = request.headers.get("authorization", "").removeprefix("Bearer ").strip()
            # fail closed: no configured token means no A2A calls are accepted
            if not expected or not hmac.compare_digest(got, expected.get_secret_value()):
                return JSONResponse({"error": "unauthorized"}, status_code=401)
        return await call_next(request)

    add_a2a_routes_to_fastapi(
        app,
        agent_card_routes=create_agent_card_routes(agent_card=card),
        jsonrpc_routes=create_jsonrpc_routes(request_handler=handler, rpc_url=RPC_PATH),
    )

    @app.get("/health")
    async def health() -> dict:  # liveness
        return {"status": "ok", "agent": name}

    from common.health import Readiness

    readiness = Readiness(ready_checks or {})

    @app.get("/ready")
    async def ready():  # readiness: this agent's dependencies answer (common/health.py)
        return await readiness.response()

    return app
