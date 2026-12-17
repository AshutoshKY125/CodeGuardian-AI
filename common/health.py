"""Liveness vs readiness (Phase 15).

  /health  liveness: the process is up (cheap; Docker HEALTHCHECK, Container Apps liveness probe)
  /ready   readiness: the dependencies THIS service needs answer (Azure OpenAI, Search, Cosmos,
           Blob, tools on PATH, GitHub App config). 200 when all pass, 503 otherwise.

The body names each check and, on failure, only its error code (never messages, hosts or keys):
    {"status": "not_ready", "checks": {"aoai": "ok", "search": "CONFIG_ERROR"}}
Healthy results are cached for READY_TTL_S (failures only NOT_READY_TTL_S) so probes
(blackbox exporter, every 60 s) do not hammer Azure.
"""

from __future__ import annotations

import asyncio
import os
import shutil
import tempfile
import time
from collections.abc import Callable

from common.config import get_settings
from common.errors import ErrorCode, classify

READY_TTL_S = 60.0  # cache a healthy result (spares Azure)
NOT_READY_TTL_S = 10.0  # a failure is re-checked soon: one slow call must not hold a service out for a minute
CHECK_TIMEOUT_S = 15.0  # the first AOAI check after a cold start can take >10 s (TLS, imports)
Check = Callable[[], object]


# ---------------------------------------------------------------- dependency checks (sync, run in threads)
def check_aoai() -> None:
    from common.azure_clients import openai_client

    openai_client().with_options(max_retries=0, timeout=CHECK_TIMEOUT_S).models.list()  # endpoint + key


def check_search() -> None:
    from common.azure_clients import search_client

    search_client().get_document_count()


def check_cosmos() -> None:
    from common.azure_clients import cosmos_client

    cosmos_client().get_database_client(get_settings().cosmos_db).read()


def check_blob() -> None:
    from common.azure_clients import blob_service_client

    if not blob_service_client().get_container_client(get_settings().report_container).exists():
        raise ConfigError("report container missing")


def check_github_app() -> None:
    s = get_settings()
    if not (s.github_token or (s.github_app_id and (s.github_private_key or s.github_private_key_path))):
        raise ConfigError("GitHub App not configured")
    if s.github_private_key_path and not os.path.exists(s.github_private_key_path):
        raise ConfigError("GitHub App key file missing")
    if s.github_app_id and not s.github_token:
        # Exists is not enough (found on the VM: the key was there but unreadable by the container user,
        # and /ready said ok while every clone failed). Load the key and sign an App JWT, offline.
        from common.github_auth import _app_jwt

        try:
            _app_jwt()
        except Exception as exc:
            raise ConfigError(f"GitHub App key unusable ({type(exc).__name__})") from None


def check_http(url_setting: str) -> Check:
    """A downstream service's /health answers (url_setting: a *_MCP_URL / *_A2A_URL setting name)."""

    def check() -> None:
        import httpx

        base = getattr(get_settings(), url_setting).removesuffix("/mcp").rstrip("/")
        httpx.get(f"{base}/health", timeout=CHECK_TIMEOUT_S).raise_for_status()

    return check


def check_tools(*names: str) -> Check:
    def check() -> None:
        missing = [n for n in names if shutil.which(n) is None]
        if missing:
            raise ConfigError(f"missing tools: {', '.join(missing)}")

    return check


def check_writable(path: str) -> Check:
    def check() -> None:
        with tempfile.NamedTemporaryFile(dir=path):
            pass

    return check


class ConfigError(RuntimeError):
    pass


# ---------------------------------------------------------------- runner with cache
class Readiness:
    def __init__(self, checks: dict[str, Check]) -> None:
        self.checks = checks
        self._cached: tuple[float, bool, dict[str, str]] | None = None
        self._lock = asyncio.Lock()

    async def run(self) -> tuple[bool, dict[str, str]]:
        async with self._lock:
            if self._cached:
                ttl = READY_TTL_S if self._cached[1] else NOT_READY_TTL_S
                if time.monotonic() - self._cached[0] < ttl:
                    return self._cached[1], self._cached[2]
            results = await asyncio.gather(*(self._one(fn) for fn in self.checks.values()))
            report = dict(zip(self.checks, results, strict=True))
            ok = all(v == "ok" for v in report.values())
            self._cached = (time.monotonic(), ok, report)
            return ok, report

    @staticmethod
    async def _one(fn: Check) -> str:
        try:
            await asyncio.wait_for(asyncio.to_thread(fn), CHECK_TIMEOUT_S)
            return "ok"
        except ConfigError:
            return str(ErrorCode.CONFIG_ERROR)
        except TimeoutError:
            return "TIMEOUT"
        except Exception as exc:
            return str(classify(exc))

    async def response(self):
        from starlette.responses import JSONResponse

        ok, report = await self.run()
        return JSONResponse({"status": "ready" if ok else "not_ready", "checks": report},
                            status_code=200 if ok else 503)  # fmt: skip
