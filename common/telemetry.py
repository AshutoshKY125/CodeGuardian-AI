"""OpenTelemetry -> Application Insights (Phase 13).
No-op unless APPLICATIONINSIGHTS_CONNECTION_STRING is set.

Custom metrics (query in Log Analytics / App Insights `customMetrics`):
  codeguardian.scan.duration (s)     attrs: mode, status
  codeguardian.findings              attrs: severity, mode
  codeguardian.gate.decisions        attrs: decision
  codeguardian.validator.rejected
"""

from __future__ import annotations

from functools import cache

from common.config import get_settings
from common.logging import get_logger

log = get_logger("telemetry")
_enabled = False


def init_telemetry(service_name: str) -> bool:
    """Call once per process (service startup)."""
    global _enabled
    conn = get_settings().applicationinsights_connection_string
    if _enabled or not conn:
        return _enabled
    try:
        from azure.monitor.opentelemetry import configure_azure_monitor
        from opentelemetry.sdk.resources import Resource

        configure_azure_monitor(connection_string=conn.get_secret_value(),
                                resource=Resource.create({"service.name": service_name}))  # fmt: skip
        _enabled = True
    except Exception as exc:  # telemetry must never break the service
        log.warning("telemetry disabled: %s", exc)
    return _enabled


@cache
def _instruments():
    from opentelemetry import metrics

    m = metrics.get_meter("codeguardian")
    return {
        "duration": m.create_histogram("codeguardian.scan.duration", unit="s"),
        "findings": m.create_counter("codeguardian.findings"),
        "decisions": m.create_counter("codeguardian.gate.decisions"),
        "rejected": m.create_counter("codeguardian.validator.rejected"),
    }


def record_scan(*, mode: str, status: str, duration_s: float, severity_counts: dict | None,
                decision: str | None, rejected: int = 0) -> None:  # fmt: skip
    if not _enabled:
        return
    i = _instruments()
    i["duration"].record(duration_s, {"mode": mode, "status": status})
    for sev, n in (severity_counts or {}).items():
        if n:
            i["findings"].add(n, {"severity": sev, "mode": mode})
    if decision:
        i["decisions"].add(1, {"decision": decision})
    if rejected:
        i["rejected"].add(rejected)
