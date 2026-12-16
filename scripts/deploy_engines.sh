#!/usr/bin/env bash
# Deploy/replace the vLLM engines. Usage: scripts/deploy_engines.sh <variant>
#   baseline              plain vLLM, prefix caching on
#   no-prefix-cache       prefix caching off (control for the prefix-caching experiment)
#   lmcache-image-control LMCache image, connector disabled (control for the LMCache experiment)
#   lmcache               LMCache image + connector (deploy the router first: engines register with it)
#   offload-vllm          1 replica, LMCache image, connector off     \ arms of the vLLM vs vLLM+LMCache experiment
#   offload-lmcache       1 replica, LMCache image + CPU KV offload   / (run_experiments.sh lmcache-offload)
# Optional: KV_BLOCKS=<n> caps the GPU KV cache at n blocks (16 tokens each) to create cache pressure.
source "$(dirname "$0")/common.sh"
need kubectl
VARIANT="${1:-}"
OVERLAY="$ROOT/k8s/engine/overlays/$VARIANT"
[ -n "$VARIANT" ] && [ -d "$OVERLAY" ] || die "usage: $0 <baseline|no-prefix-cache|lmcache-image-control|lmcache|offload-vllm|offload-lmcache>"

kubectl apply -f "$ROOT/k8s/00-namespace.yaml" >/dev/null
if [ "$VARIANT" = "lmcache" ] && ! kubectl -n "$NS" get "$ROUTER_DEPLOY" >/dev/null 2>&1; then
  echo "WARNING: router release '$ROUTER_RELEASE' not found. LMCache engines register with the router's controller;" >&2
  echo "         run scripts/set_router.sh kvaware first." >&2
fi

rendered="$(kubectl kustomize "$OVERLAY")"
if [ -n "${KV_BLOCKS:-}" ]; then
  rendered="$(printf '%s\n' "$rendered" | python3 "$ROOT/scripts/inject_kv_blocks.py")"
  echo "KV cache capped at ${KV_BLOCKS} blocks (~$((KV_BLOCKS * 16)) tokens) per replica."
fi
printf '%s\n' "$rendered" | kubectl apply -f -
kubectl -n "$NS" rollout status sts/qwen --timeout=20m
echo "Engines ready (variant: $VARIANT${KV_BLOCKS:+, KV_BLOCKS=$KV_BLOCKS})."
