#!/usr/bin/env bash
# Shared settings and helpers. Sourced by the other scripts.
set -euo pipefail

export NS="${NS:-llm-serving}"
export MON_NS="${MON_NS:-monitoring}"
# Keep this name: the LMCache engine overlay points at "vllm-router-router-service".
export ROUTER_RELEASE="${ROUTER_RELEASE:-vllm-router}"
export PROM_RELEASE="${PROM_RELEASE:-kube-prom-stack}"
export CHART_VERSION="${CHART_VERSION:-0.1.14}"   # production-stack Helm chart version this repo was written against

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
export ROOT
ROUTER_SVC="svc/${ROUTER_RELEASE}-router-service"
ROUTER_DEPLOY="deploy/${ROUTER_RELEASE}-deployment-router"
PF_DIR="${PF_DIR:-/tmp/llm-serving-pf}"

die() { echo "ERROR: $*" >&2; exit 1; }
need() { command -v "$1" >/dev/null 2>&1 || die "'$1' not found in PATH"; }

# Name of the Prometheus Service created by kube-prometheus-stack (differs by release name; discovered, not assumed).
prom_svc() {
  local s
  s="$(kubectl -n "$MON_NS" get svc -l app=kube-prometheus-stack-prometheus -o name 2>/dev/null | head -1 || true)"
  echo "${s:-svc/${PROM_RELEASE}-kube-prome-prometheus}"
}
grafana_svc() { echo "svc/${PROM_RELEASE}-grafana"; }

# start_pf <name> <namespace> <target> <local:remote>   (re-creating a forward replaces the old one)
start_pf() {
  mkdir -p "$PF_DIR"; stop_pf "$1"
  kubectl -n "$2" port-forward "$3" "$4" >"$PF_DIR/$1.log" 2>&1 &
  echo $! >"$PF_DIR/$1.pid"
}
stop_pf() {
  if [ -f "$PF_DIR/$1.pid" ]; then kill "$(cat "$PF_DIR/$1.pid")" 2>/dev/null || true; rm -f "$PF_DIR/$1.pid"; fi
}
stop_all_pf() { for f in "$PF_DIR"/*.pid; do [ -e "$f" ] && stop_pf "$(basename "$f" .pid)"; done; return 0; }

# wait_http <url> <tries>   (1 try per 2 s)
wait_http() {
  local i
  for i in $(seq 1 "${2:-30}"); do
    curl -sf -m 3 "$1" >/dev/null 2>&1 && return 0
    sleep 2
  done
  return 1
}
