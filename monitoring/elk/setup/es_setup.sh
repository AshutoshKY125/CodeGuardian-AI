#!/bin/bash
# One-shot Elasticsearch setup (service es-setup). Idempotent; prints no secrets.
#  - password for the built-in kibana_system user (Kibana's connection to Elasticsearch)
#  - read-only Kibana user "viewer" (built-in role "viewer": dashboards, Discover, APM; no edits)
#  - 30-day retention and explicit cg.* field types for the CodeGuardian log data stream (logs@custom)
set -euo pipefail
ES=http://elasticsearch:9200
AUTH="elastic:${ELASTIC_PASSWORD}"
until curl -sf -u "$AUTH" "$ES/_cluster/health?wait_for_status=yellow&timeout=5s" >/dev/null; do echo "waiting for elasticsearch"; sleep 5; done
call() { curl -sf -u "$AUTH" -H 'Content-Type: application/json' "$@" >/dev/null && echo "ok: $2"; }
call -X POST "$ES/_security/user/kibana_system/_password" -d "{\"password\":\"${KIBANA_SYSTEM_PASSWORD}\"}"
call -X PUT "$ES/_security/user/viewer" -d "{\"password\":\"${KIBANA_VIEWER_PASSWORD}\",\"roles\":[\"viewer\"],\"full_name\":\"CodeGuardian viewer\"}"
# 30-day retention + explicit types for the fields dashboards and alert rules use (they exist before the
# first document that carries them, and a value can never change a field's type)
call -X PUT "$ES/_component_template/logs@custom" -d '{"template": {"lifecycle": {"data_retention": "30d"}, "mappings": {"properties": {"cg": {"properties": {"scan_id": {"type": "keyword", "ignore_above": 1024}, "error_code": {"type": "keyword", "ignore_above": 1024}, "exception_type": {"type": "keyword", "ignore_above": 1024}, "decision": {"type": "keyword", "ignore_above": 1024}, "status": {"type": "keyword", "ignore_above": 1024}, "mode": {"type": "keyword", "ignore_above": 1024}, "step": {"type": "keyword", "ignore_above": 1024}, "tool": {"type": "keyword", "ignore_above": 1024}, "repository": {"type": "keyword", "ignore_above": 1024}, "file_path": {"type": "keyword", "ignore_above": 1024}, "pattern": {"type": "keyword", "ignore_above": 1024}, "failed_step": {"type": "keyword", "ignore_above": 1024}, "alertname": {"type": "keyword", "ignore_above": 1024}, "severity": {"type": "keyword", "ignore_above": 1024}, "alert_service": {"type": "keyword", "ignore_above": 1024}, "summary": {"type": "keyword", "ignore_above": 1024}, "override_user": {"type": "keyword", "ignore_above": 1024}, "agent": {"type": "keyword", "ignore_above": 1024}, "deployment": {"type": "keyword", "ignore_above": 1024}, "code": {"type": "keyword", "ignore_above": 1024}, "duration_ms": {"type": "long"}, "tokens_used": {"type": "long"}, "tokens_in": {"type": "long"}, "tokens_out": {"type": "long"}, "build_count": {"type": "long"}, "findings_count": {"type": "long"}, "new_findings": {"type": "long"}, "fixed_findings": {"type": "long"}, "vulnerabilities": {"type": "long"}, "findings": {"type": "long"}, "line": {"type": "long"}, "pr_number": {"type": "long"}, "error_count": {"type": "long"}, "cost_usd": {"type": "float"}, "complete": {"type": "boolean"}, "override": {"type": "boolean"}, "exception": {"type": "text"}, "override_reason": {"type": "text"}}}}}}}'
# apply to the existing data stream now (new backing index); harmless if it does not exist yet
curl -sf -u "$AUTH" -X POST "$ES/logs-codeguardian-default/_rollover" >/dev/null && echo "ok: rollover" || true
echo "elasticsearch setup done"
