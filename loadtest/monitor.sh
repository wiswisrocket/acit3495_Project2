#!/usr/bin/env bash
# Records how the cluster reacts during a load test, one row every INTERVAL seconds.
# Start it just before k6 and stop it (Ctrl+C) a minute after k6 finishes.
#   bash loadtest/monitor.sh results/full-cluster.csv
# Columns:
#   time_utc                    ISO timestamp (k6 CSV timestamps are UTC too, so they line up)
#   enter_replicas              pods the HPA currently runs for enter-data
#   enter_desired               pods the HPA wants (jumps first, then pods catch up)
#   enter_cpu_pct               HPA's view: average CPU as % of the 200m request
#   enter_ready                 enter-data pods passing readiness (actually serving)
#   auth_replicas, auth_cpu_pct same for auth
#   enter_cpu_m, auth_cpu_m, mysql_cpu_m, mongo_cpu_m
#                               total CPU in millicores from metrics-server (kubectl top)
set -uo pipefail
OUT="${1:-results/cluster-$(date -u +%Y%m%dT%H%M%SZ).csv}"
NS="${NS:-analytics}"
INTERVAL="${INTERVAL:-5}"
mkdir -p "$(dirname "$OUT")"

echo "time_utc,enter_replicas,enter_desired,enter_cpu_pct,enter_ready,auth_replicas,auth_cpu_pct,enter_cpu_m,auth_cpu_m,mysql_cpu_m,mongo_cpu_m" > "$OUT"
echo "Writing to $OUT every ${INTERVAL}s. Ctrl+C to stop."

hpa() { # name -> "current,desired,cpu%"
  kubectl -n "$NS" get hpa "$1" -o jsonpath='{.status.currentReplicas},{.status.desiredReplicas},{.status.currentMetrics[0].resource.current.averageUtilization}' 2>/dev/null
}
top_sum() { # app label -> total millicores across its pods
  kubectl -n "$NS" top pods -l app="$1" --no-headers 2>/dev/null | awk '{gsub("m","",$2); s+=$2} END{print s+0}'
}

while true; do
  now=$(date -u +%Y-%m-%dT%H:%M:%SZ)
  e=$(hpa enter-data); a=$(hpa auth)
  ready=$(kubectl -n "$NS" get deploy enter-data -o jsonpath='{.status.readyReplicas}' 2>/dev/null)
  IFS=, read -r er ed ec <<< "$e"
  IFS=, read -r ar ad ac <<< "$a"
  row="$now,${er:-},${ed:-},${ec:-},${ready:-0},${ar:-},${ac:-},$(top_sum enter-data),$(top_sum auth),$(top_sum mysql),$(top_sum mongo)"
  echo "$row" >> "$OUT"
  echo "$row"
  sleep "$INTERVAL"
done
