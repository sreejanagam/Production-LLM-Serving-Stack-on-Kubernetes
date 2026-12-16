#!/usr/bin/env bash
# One-time setup: namespaces, Helm repos, kube-prometheus-stack, engine ServiceMonitor, Grafana dashboard.
source "$(dirname "$0")/common.sh"
need kubectl; need helm

kubectl apply -f "$ROOT/k8s/00-namespace.yaml"

helm repo add vllm https://vllm-project.github.io/production-stack >/dev/null 2>&1 || true
helm repo add prometheus-community https://prometheus-community.github.io/helm-charts >/dev/null 2>&1 || true
helm repo update

helm upgrade --install "$PROM_RELEASE" prometheus-community/kube-prometheus-stack \
  -n "$MON_NS" --create-namespace \
  -f "$ROOT/monitoring/kube-prometheus-stack-values.yaml" --wait --timeout 10m

kubectl apply -f "$ROOT/monitoring/servicemonitors.yaml"

# Dashboard is loaded by Grafana's sidecar from any ConfigMap labelled grafana_dashboard=1.
kubectl -n "$MON_NS" create configmap llm-routing-dashboard \
  --from-file=llm-routing.json="$ROOT/monitoring/dashboards/llm-routing.json" \
  --dry-run=client -o yaml \
  | kubectl label --local -f - grafana_dashboard=1 -o yaml \
  | kubectl apply -f -

echo
echo "Monitoring is up. Prometheus service: $(prom_svc)   Grafana service: $(grafana_svc)"
echo "Next: scripts/deploy_engines.sh baseline   then   scripts/set_router.sh roundrobin"
