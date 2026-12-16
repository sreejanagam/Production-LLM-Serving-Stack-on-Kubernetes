#!/usr/bin/env bash
# Remove the serving stack. Add --all to also remove monitoring (this deletes stored metrics!).
source "$(dirname "$0")/common.sh"
need kubectl; need helm
stop_all_pf
helm -n "$NS" uninstall "$ROUTER_RELEASE" 2>/dev/null || true
kubectl delete -n "$NS" sts/qwen svc/qwen-headless --ignore-not-found
if [ "${1:-}" = "--all" ]; then
  kubectl -n "$MON_NS" delete configmap llm-routing-dashboard --ignore-not-found
  kubectl delete -f "$ROOT/monitoring/servicemonitors.yaml" --ignore-not-found
  helm -n "$MON_NS" uninstall "$PROM_RELEASE" 2>/dev/null || true
  echo "Monitoring removed. PVCs (Prometheus/Grafana data) remain until you delete them: kubectl -n $MON_NS get pvc"
fi
