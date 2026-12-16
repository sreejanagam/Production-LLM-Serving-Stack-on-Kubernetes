#!/usr/bin/env bash
# Usage: scripts/port_forward.sh start|stop
#   router     -> http://localhost:8080
#   prometheus -> http://localhost:9090
#   grafana    -> http://localhost:3000
# Port-forward goes through the API server and can distort latency at high load. For final numbers, run the
# benchmark from a pod inside the cluster and point it at http://<release>-router-service.<ns>.svc.
source "$(dirname "$0")/common.sh"
case "${1:-}" in
  start)
    start_pf router  "$NS"     "$ROUTER_SVC"   8080:80
    start_pf prom    "$MON_NS" "$(prom_svc)"   9090:9090
    start_pf grafana "$MON_NS" "$(grafana_svc)" 3000:80
    sleep 3
    echo "router http://localhost:8080 | prometheus http://localhost:9090 | grafana http://localhost:3000 (admin / password from values)"
    ;;
  stop) stop_all_pf ;;
  *) die "usage: $0 start|stop" ;;
esac
