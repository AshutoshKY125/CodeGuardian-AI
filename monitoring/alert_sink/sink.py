"""Alert receiver (Phase 17; ELK since v1.2).

ElastAlert2 (Grafana alerting in the v1.1 stack) sends every alert here. Each alert becomes one JSON log
line (`event: alert.received`), so deliveries are searchable in Kibana next to the logs that caused them, and
`GET /alerts` lists the last 100 for the drill. Standard library only; runs in python:3.11-slim.

    POST /alerts    Grafana webhook payload
    GET  /alerts    last 100 alerts received, newest first
    GET  /health    liveness
    GET  /status    Slack on/off and delivery counts (no URL)

Slack (optional): with SLACK_WEBHOOK_URL (a Slack Incoming Webhook, https://hooks.slack.com/...) every alert
is also posted to Slack, firing and resolved, with buttons to the Grafana panel and the runbook. Without it
nothing changes. SLACK_MIN_SEVERITY (sev1|sev2|sev3, default sev3 = all) filters what reaches Slack;
RUNBOOK_BASE_URL (e.g. a GitHub blob URL of the repo) turns runbook paths into links. The URL is a secret:
it is only read from the environment and never logged.
"""

from __future__ import annotations

import json
import os
import sys
import threading
import time
import urllib.error
import urllib.request
from collections import deque
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

RECEIVED: deque[dict] = deque(maxlen=100)
KEEP_LABELS = ("alertname", "severity", "service", "code", "component", "grafana_folder")
MAX_BODY = 1_000_000
SEV_RANK = {"sev1": 1, "sev2": 2, "sev3": 3}
SLACK_STATS = {"sent": 0, "failed": 0}
SLACK_PREFIX = "https://hooks.slack.com/"  # nothing else is accepted: a typo must not send alerts elsewhere


def now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def log(level: str, event: str, **fields) -> None:
    line = {"ts": now(), "level": level, "service": "alert-sink", "event": event, "logger": "alert_sink"}
    print(json.dumps(line | {k: v for k, v in fields.items() if v not in (None, "")}), flush=True)


def from_elastalert(payload: dict) -> dict:
    """ElastAlert2 posts one flat alert ({alertname, severity, summary, runbook_url, dashboard, service,
    code}); turn it into the same shape as a Grafana alert so the rest of the code handles both."""
    kibana = os.environ.get("KIBANA_PUBLIC_URL", "").strip().rstrip("/")
    board = str(payload.get("dashboard") or "")
    clean = {k: v for k, v in payload.items() if v not in (None, "", "None")}  # unresolved template fields
    return {
        "status": clean.get("status", "firing"),
        "startsAt": now(),
        "labels": {
            k: clean[k] for k in ("alertname", "severity", "service", "code", "component") if k in clean
        },  # fmt: skip
        "annotations": {"summary": clean.get("summary", ""), "runbook_url": clean.get("runbook_url")},
        "panelURL": f"{kibana}/app/dashboards#/view/{board}" if kibana and board else None,
    }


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
        "panel_url": alert.get("panelURL") or alert.get("dashboardURL") or None,
    }


# ------------------------------------------------------------------ Slack
def slack_url() -> str | None:
    url = os.environ.get("SLACK_WEBHOOK_URL", "").strip()
    return url if url.startswith(SLACK_PREFIX) else None


def wants_slack(item: dict) -> bool:
    limit = SEV_RANK.get(os.environ.get("SLACK_MIN_SEVERITY", "sev3").strip().lower(), 3)
    return SEV_RANK.get(str(item.get("severity", "sev3")), 3) <= limit


def slack_message(item: dict) -> dict:
    """Block Kit message: what, how bad, where to look, what to do."""
    firing = item.get("status") == "firing"
    icon = {"sev1": "🔴", "sev2": "🟠", "sev3": "🟡"}.get(str(item.get("severity")), "⚪") if firing else "✅"
    state = "FIRING" if firing else "RESOLVED"
    title = f"{icon} {state} · {item.get('severity', '')} · {item.get('alertname', 'alert')}"
    where = " · ".join(f"*{k}:* {item[k]}" for k in ("service", "code", "component") if item.get(k))
    text = item.get("summary") or ""
    blocks: list[dict] = [
        {"type": "header", "text": {"type": "plain_text", "text": title[:150], "emoji": True}},
        {
            "type": "section",
            "text": {"type": "mrkdwn", "text": (text + (f"\n{where}" if where else ""))[:2900] or " "},
        },
    ]
    buttons = []
    if item.get("panel_url"):
        buttons.append({"type": "button", "text": {"type": "plain_text", "text": "Open dashboard"},
                        "url": item["panel_url"]})  # fmt: skip
    runbook = item.get("runbook") or ""
    base = os.environ.get("RUNBOOK_BASE_URL", "").strip().rstrip("/")
    if runbook and base.startswith("https://"):
        buttons.append(
            {"type": "button", "text": {"type": "plain_text", "text": "Runbook"}, "url": f"{base}/{runbook}"}
        )
    elif runbook:
        blocks.append({"type": "context", "elements": [{"type": "mrkdwn", "text": f"Runbook: `{runbook}`"}]})
    if buttons:
        blocks.append({"type": "actions", "elements": buttons})
    blocks.append(
        {
            "type": "context",
            "elements": [
                {"type": "mrkdwn", "text": f"CodeGuardian AI · started {item.get('starts_at', '')}"}
            ],
        }
    )
    return {"text": f"{title}: {text}"[:300], "blocks": blocks}


def post_to_slack(item: dict, url: str, attempts: int = 3) -> bool:
    body = json.dumps(slack_message(item)).encode()
    for attempt in range(1, attempts + 1):
        try:
            req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"})  # noqa: S310
            with urllib.request.urlopen(req, timeout=10) as r:  # noqa: S310 (only https://hooks.slack.com/)
                SLACK_STATS["sent"] += 1
                log(
                    "INFO",
                    "alert.slack_sent",
                    alertname=item.get("alertname"),
                    status=item.get("status"),
                    http_status=r.status,
                )
                return True
        except urllib.error.HTTPError as exc:  # 4xx (except 429) will not get better: do not retry
            code = exc.code
            if code != 429 and code < 500:
                break
        except OSError:
            code = None
        time.sleep(2**attempt)
    # never log the URL: it is the secret
    SLACK_STATS["failed"] += 1
    log(
        "ERROR",
        "alert.slack_failed",
        alertname=item.get("alertname"),
        status=item.get("status"),
        http_status=code,
    )
    return False


def forward(items: list[dict]) -> None:
    url = slack_url()
    if not url:
        return
    for item in items:
        if wants_slack(item):
            threading.Thread(target=post_to_slack, args=(item, url), daemon=True).start()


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
        elif self.path == "/status":
            status = {"slack": "on" if slack_url() else "off", **SLACK_STATS, "received": len(RECEIVED)}
            self._send(200, status)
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
        alerts = payload.get("alerts") or ([from_elastalert(payload)] if payload.get("alertname") else [])
        items = []
        for alert in alerts:
            item = summarise(alert)
            items.append(item)
            RECEIVED.append(item)
            level = "WARNING" if item["status"] == "firing" else "INFO"
            # the alert's `service` label must not overwrite this log line's own service ("alert-sink")
            rename = {"service": "alert_service"}
            fields = {rename.get(k, k): v for k, v in item.items() if k != "received"}
            log(level, "alert.received", **fields)
        forward(items)  # Slack in the background: Grafana's request is never held up
        self._send(200, {"received": len(alerts)})

    def log_message(self, *args) -> None:  # silence the default access log (probes, Grafana)
        pass


def main() -> int:
    port = int(os.environ.get("PORT", "8080"))
    configured = os.environ.get("SLACK_WEBHOOK_URL", "").strip()
    slack = "on" if slack_url() else ("ignored: not a https://hooks.slack.com/ URL" if configured else "off")
    log("INFO", "alert_sink.started", port=port, slack=slack)
    ThreadingHTTPServer(("0.0.0.0", port), Handler).serve_forever()  # noqa: S104 (container, internal network)
    return 0


if __name__ == "__main__":
    sys.exit(main())
