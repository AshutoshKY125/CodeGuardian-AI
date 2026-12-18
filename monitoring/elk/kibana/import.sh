#!/bin/bash
# One-shot (service kibana-setup): import data views and dashboards into Kibana. Idempotent (overwrite).
set -euo pipefail
KB=http://kibana:5601
until curl -sf -u "elastic:${ELASTIC_PASSWORD}" "$KB/api/status" | grep -q '"level":"available"'; do echo "waiting for kibana"; sleep 5; done
for f in /kibana/*.ndjson; do
  [ -e "$f" ] || continue
  out=$(curl -s -u "elastic:${ELASTIC_PASSWORD}" -H 'kbn-xsrf: true' -X POST "$KB/api/saved_objects/_import?overwrite=true" --form file=@"$f")
  echo "$out" | grep -q '"success":true' && echo "imported $(basename "$f")" || { echo "import failed for $(basename "$f"): ${out:0:500}"; exit 1; }
done
# default data view for Discover
curl -sf -u "elastic:${ELASTIC_PASSWORD}" -H 'kbn-xsrf: true' -H 'Content-Type: application/json' -X POST "$KB/api/data_views/default" -d '{"data_view_id":"cg-logs","force":true}' >/dev/null && echo "default data view set" || true
echo "kibana setup done"
