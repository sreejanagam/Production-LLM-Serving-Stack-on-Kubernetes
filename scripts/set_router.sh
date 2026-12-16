#!/usr/bin/env bash
# Install or switch the router. Usage: scripts/set_router.sh <roundrobin|session|prefixaware|kvaware>
source "$(dirname "$0")/common.sh"
need kubectl; need helm
LOGIC="${1:-}"
FILE="$ROOT/helm/router-$LOGIC.yaml"
[ -n "$LOGIC" ] && [ -f "$FILE" ] || die "usage: $0 <roundrobin|session|prefixaware|kvaware>"

helm repo add vllm https://vllm-project.github.io/production-stack >/dev/null 2>&1 || true
helm upgrade --install "$ROUTER_RELEASE" vllm/vllm-stack -n "$NS" --create-namespace \
  --version "$CHART_VERSION" -f "$FILE" --wait --timeout 5m
kubectl -n "$NS" rollout status "$ROUTER_DEPLOY" --timeout=5m
echo "Router now using routingLogic=$LOGIC"
