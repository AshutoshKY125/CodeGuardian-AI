---
name: a2a-agent-service
description: Use when wrapping a CodeGuardian agent (scanner, validator, report, report-validator, pr-gate) as an independent FastAPI + A2A service with an agent card and Dockerfile, or when making the orchestrator call an agent over A2A.
---

# Agent as an A2A service

Each agent lives in `services/<agent>/` with `agent.py` (logic), `a2a_server.py` (A2A wrapper), `main.py`, `requirements.txt` and a `Dockerfile`.

## Agent cards (skills must match these names)
| Service | Skills |
|---|---|
| scanner-agent | `scan_files`, `scan_diff` |
| validator-agent | `validate_findings` |
| report-agent | `build_report` |
| report-validator-agent | `validate_report` |
| pr-gate-agent | `decide_pr`, `publish_result` |

The card declares the name, description, skills with input and output schemas (`list[Finding]` JSON), the endpoint and authentication (Entra ID bearer).

## Steps
1. Keep the agent logic pure. `agent.py` exposes `async def run(input) -> output` using the `Finding` models, which makes it unit-testable without A2A.
2. Wrap it with the A2A Python SDK in `a2a_server.py`: publish the agent card at the well-known path, accept tasks, and return the status plus an artifact (JSON).
3. Add `GET /health` that returns `{"status": "ok"}`.
4. Read `scan_id` from the task metadata and put it on every log line and OpenTelemetry span.
5. Validate the inbound token (audience = the service app id). Only the orchestrator identity may call it.
6. In the orchestrator, discover the card, send the task, and wait with a timeout (`SCAN_TIMEOUT_SECONDS`). Retry **once**, then route to `fail` (fail closed).

## Dockerfile pattern
`python:3.11-slim`, `PYTHONUNBUFFERED=1`, pinned `requirements.txt`, `useradd appuser` and `USER appuser`, `EXPOSE 8000`, a `HEALTHCHECK` on `/health`, `CMD uvicorn main:app --host 0.0.0.0 --port 8000`. Never include secrets.

## Verify
- Add the service to `docker-compose.yml`. A scan must travel Orchestrator → Scanner → Validator → Report → Report Validator over A2A only, with one correlation id in the traces.
- Stop the container and confirm the orchestrator times out, retries once and fails closed.

The A2A SDK and the Foundry A2A features are evolving. Check the current docs and pin versions.
