"""Phase 17: local alert receiver (Grafana webhook contact point).

Grafana sends every firing and resolved alert here. Each alert becomes one JSON log line
(`event: alert.received`), so deliveries are searchable in Loki next to the logs that caused them, and
`GET /alerts` lists the last 100 for the drill. Standard library only; runs in python:3.11-slim.

    POST /alerts    Grafana webhook payload
    GET  /alerts    last 100 alerts received, newest first
    GET  /health    liveness

Replace or extend it with email, Teams or Discord in monitoring/grafana/build_alerts.py when available.
"""

from __future__ import annotations

import json
import os
import sys
from collections import deque
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

RECEIVED: deque[dict] = deque(maxlen=100)
KEEP_LABELS = ("alertname", "severity", "service", "code", "component", "grafana_folder")
MAX_BODY = 1_000_000


def now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def log(level: str, event: str, **fields) -> None:
    line = {"ts": now(), "level": level, "service": "alert-sink", "event": event, "logger": "alert_sink"}
    print(json.dumps(line | {k: v for k, v in fields.items() if v not in (None, "")}), flush=True)


def summarise(alert: dict) -> dict:
    labels = alert.get("labels") or {}
    ann = alert.get("annotations") or {}
    return {
        "received": now(),
        "status": alert.get("status"),
        "starts_at": alert.get("startsAt"),
        **{k: labels.get(k) for k in KEEP_LABELS if labels.get(k)},
        "summary": (ann.get("summary") or "")[:300],
        "runbook": ann.get("runbook_url"),
    }


class Handler(BaseHTTPRequestHandler):
    def _send(self, code: int, body: object) -> None:
        data = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:  # noqa: N802 (http.server API)
        if self.path == "/health":
            self._send(200, {"status": "ok"})
        elif self.path == "/alerts":
            self._send(200, list(reversed(RECEIVED)))
        else:
            self._send(404, {"error": "not found"})

    def do_POST(self) -> None:  # noqa: N802
        if self.path != "/alerts":
            self._send(404, {"error": "not found"})
            return
        size = int(self.headers.get("Content-Length") or 0)
        if size <= 0 or size > MAX_BODY:
            self._send(400, {"error": "bad length"})
            return
        try:
            payload = json.loads(self.rfile.read(size))
        except ValueError:
            self._send(400, {"error": "invalid json"})
            return
        for alert in payload.get("alerts") or []:
            item = summarise(alert)
            RECEIVED.append(item)
            level = "WARNING" if item["status"] == "firing" else "INFO"
            # the alert's `service` label must not overwrite this log line's own service ("alert-sink")
            rename = {"service": "alert_service"}
            fields = {rename.get(k, k): v for k, v in item.items() if k != "received"}
            log(level, "alert.received", **fields)
        self._send(200, {"received": len(payload.get("alerts") or [])})

    def log_message(self, *args) -> None:  # silence the default access log (probes, Grafana)
        pass


def main() -> int:
    port = int(os.environ.get("PORT", "8080"))
    log("INFO", "alert_sink.started", port=port)
    ThreadingHTTPServer(("0.0.0.0", port), Handler).serve_forever()  # noqa: S104 (container, internal network)
    return 0


if __name__ == "__main__":
    sys.exit(main())
