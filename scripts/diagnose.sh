#!/usr/bin/env bash
# Read-only checks to run BEFORE trusting any scaling/routing result. Usage: scripts/diagnose.sh
# Answers: do the replicas share one GPU? how big is the KV cache? which metric names does this vLLM expose?
# is LMCache/kvaware registration working? what is the engine-side token latency?
source "$(dirname "$0")/common.sh"
need kubectl
set +e
hr() { printf '\n==== %s\n' "$1"; }

hr "1. Where do the pods run? (are both replicas on the same node?)"
kubectl -n "$NS" get pods -o wide

hr "2. GPU nodes and sharing mode (time-sharing => several pods per physical GPU)"
kubectl get nodes -L cloud.google.com/gke-nodepool,cloud.google.com/gke-accelerator,cloud.google.com/gke-gpu-sharing-strategy,cloud.google.com/gke-max-shared-clients-per-gpu

hr "3. Which physical GPU does each pod see? (same UUID => the pods SHARE one GPU)"
# nvidia-smi is not present in every image (it is missing in the LMCache image), so fall back to PyTorch.
for p in qwen-0 qwen-1; do
  echo "--- $p"
  kubectl -n "$NS" exec "$p" -- nvidia-smi --query-gpu=uuid,name,memory.used,memory.total --format=csv,noheader 2>/dev/null \
  || kubectl -n "$NS" exec "$p" -- python3 -c 'import torch; p=torch.cuda.get_device_properties(0); print(p.name, getattr(p, "uuid", "uuid-unavailable"), round(p.total_memory/2**30,1), "GiB")' 2>&1 | tail -2
done
echo "(Also see section 2: gke-gpu-sharing-strategy=time-sharing with max-shared-clients-per-gpu=2 and both pods on the"
echo " same single-GPU node means both replicas time-slice ONE physical GPU, even if the UUID lookup above fails.)"

hr "4. KV cache capacity reported by each engine at startup"
for p in qwen-0 qwen-1; do
  echo "--- $p"
  kubectl -n "$NS" logs "$p" 2>/dev/null | grep -E "GPU KV cache size|Maximum concurrency|Available KV cache memory|num_gpu_blocks" | head -5
done
echo "(To create cache pressure, cap the cache: KV_BLOCKS=550 scripts/deploy_engines.sh baseline  -> 550 blocks x 16 tokens)"

hr "5. Metric names this vLLM version exports (the dashboard tries both old and new names)"
kubectl get --raw "/api/v1/namespaces/$NS/pods/qwen-0:8000/proxy/metrics" 2>/dev/null \
  | grep -E "^vllm:(time_per_output|inter_token|request_time_per_output|time_to_first|prefix_cache|gpu_prefix_cache|external_prefix|kv_cache_usage|gpu_cache_usage)" \
  | cut -d'{' -f1 | sort -u

hr "6. Router: backends and LMCache controller lines (look for registration/errors)"
kubectl -n "$NS" get svc "${ROUTER_RELEASE}-router-service" -o jsonpath='{range .spec.ports[*]}{.name}{"\t"}{.port}{"\n"}{end}' 2>/dev/null
kubectl -n "$NS" logs "$ROUTER_DEPLOY" --tail=300 2>/dev/null | grep -i -E "lmcache|controller|kvaware|register|error|unhealthy" | tail -15
echo "--- engine side (LMCache pods only)"
kubectl -n "$NS" logs qwen-0 --tail=300 2>/dev/null | grep -i -E "controller|register|lmcache.*(error|fail)|connect" | tail -10

hr "7. Engine-side latency from Prometheus, last 10 min (needs: scripts/port_forward.sh start)"
PROM="${PROM_URL:-http://localhost:9090}"
q() { curl -s -G "$PROM/api/v1/query" --data-urlencode "query=$1" | python3 -c 'import sys,json
try:
    r=json.load(sys.stdin)["data"]["result"]
    for s in r: print(" ", s["metric"].get("pod","all"), round(float(s["value"][1])*1000,1), "ms")
    if not r: print("  (no data)")
except Exception as e: print("  (query failed:", e, ")")'; }
echo "TTFT p50:";  q 'histogram_quantile(0.5, sum by (le,pod) (rate(vllm:time_to_first_token_seconds_bucket{job="vllm-qwen"}[10m])))'
echo "Inter-token latency p50 (compare with client-side TPOT):"
q 'histogram_quantile(0.5, sum by (le,pod) (rate(vllm:inter_token_latency_seconds_bucket{job="vllm-qwen"}[10m]))) or histogram_quantile(0.5, sum by (le,pod) (rate(vllm:time_per_output_token_seconds_bucket{job="vllm-qwen"}[10m])))'
echo
echo "How to read this: if server-side inter-token latency is ~15 ms but the benchmark's TPOT is ~30 ms, the extra"
echo "time is in the router/port-forward path. If server-side is also ~30 ms with 2 replicas, the engines are contended"
echo "(check section 3: identical GPU UUIDs mean the replicas share one GPU)."
