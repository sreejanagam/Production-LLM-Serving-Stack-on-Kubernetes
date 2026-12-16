#!/usr/bin/env bash
# Run inference benchmarks with repeated trials,
# interleaved experiment order, and warm-up requests.
# Usage: scripts/run_experiments.sh <experiment>
#   batching           concurrency sweep on ONE replica (direct to qwen-0)            -> results/batching
#   prefix-onoff       prefix caching on vs off, shared-prefix workload, direct       -> results/prefix-onoff
#   routing-rag        roundrobin vs prefixaware vs session, many-document RAG        -> results/routing-rag
#   routing-multiturn  same routers, multi-turn chats (where session routing matters) -> results/routing-multiturn
#   lmcache            control vs LMCache+prefixaware vs LMCache+kvaware              -> results/lmcache
#   lmcache-offload    vLLM vs vLLM+LMCache (KV offload), ONE replica, direct         -> results/lmcache-offload
# Knobs (env): REPS=3 CONC=8 NUM=240 DOCS=24 DOC_WORDS=300 ZIPF=0 SESSIONS=60 TURNS=4 THINK=0.5
#              KV_BLOCKS=550 (set empty for the default full-size cache) ROUTERS_LIST="roundrobin prefixaware session"
#              BENCH=path/to/bench_qwen.py  PY=python3  OUT=results
source "$(dirname "$0")/common.sh"
need kubectl; need helm; need curl

EXP="${1:-}"
BENCH="${BENCH:-$ROOT/bench/bench_qwen.py}"
PY="${PY:-python3}"
OUT="${OUT:-$ROOT/results}"
REPS="${REPS:-3}"; CONC="${CONC:-8}"; NUM="${NUM:-240}"
DOCS="${DOCS:-24}"; DOC_WORDS="${DOC_WORDS:-300}"; ZIPF="${ZIPF:-0}"
SESSIONS="${SESSIONS:-60}"; TURNS="${TURNS:-4}"; THINK="${THINK:-0.5}"
KV="${KV_BLOCKS-550}"          # unset -> 550; set to empty -> no cap
read -r -a ROUTERS <<<"${ROUTERS_LIST:-roundrobin prefixaware session}"
PROM_URL="http://localhost:9090"
ROUTER_URL="http://localhost:8080"
CURRENT_URL="$ROUTER_URL"
CURRENT_ROUTER=""

[ -f "$BENCH" ] || die "benchmark script not found at $BENCH (copy bench_qwen.py into bench/ or set BENCH=...)"
"$PY" -c "import aiohttp" 2>/dev/null || die "python module 'aiohttp' missing: pip install aiohttp"
trap stop_all_pf EXIT

bench() { # <label> <workload> <outdir> <router-tag> <replicas> [extra bench args...]
  local label=$1 workload=$2 outdir=$3 router=$4 replicas=$5; shift 5
  "$PY" "$BENCH" --url "$CURRENT_URL" --workload "$workload" --max-tokens 128 --ignore-eos \
    --router "$router" --replicas "$replicas" --label "$label" --out "$outdir" "$@"
}

ensure_prom() { start_pf prom "$MON_NS" "$(prom_svc)" 9090:9090; wait_http "$PROM_URL/-/ready" 30 || die "Prometheus not reachable"; }

warmup() { # not recorded in results/<experiment>; no Prometheus waits; its own random cache tag
  echo "[warmup]"
  bench "warmup_$(date +%s)" rag "$OUT/warmup" "${1:-warmup}" 2 --concurrency 4 --num 8 --docs 4 >/dev/null \
    || echo "[warmup] some warmup requests failed; continuing (the recorded run will show errors if the router is really down)"
}

use_router() { # <logic>  (switches the router only if needed, re-opens the forward, warms up)
  local logic=$1
  if [ "$CURRENT_ROUTER" != "$logic" ]; then "$ROOT/scripts/set_router.sh" "$logic"; CURRENT_ROUTER=$logic; fi
  start_pf router "$NS" "$ROUTER_SVC" 8080:80
  wait_http "$ROUTER_URL/v1/models" 60 || die "router not reachable on $ROUTER_URL"
  CURRENT_URL="$ROUTER_URL"; ensure_prom; warmup "$logic"
}

use_direct() { # talk to qwen-0 without the router
  start_pf direct "$NS" pod/qwen-0 8081:8000
  wait_http "http://localhost:8081/health" 60 || die "qwen-0 not reachable"
  CURRENT_URL="http://localhost:8081"; ensure_prom; warmup direct
}

deploy() { KV_BLOCKS="$KV" "$ROOT/scripts/deploy_engines.sh" "$1"; }

wl_args() { case "$1" in
  rag)       echo "--docs $DOCS --doc-words $DOC_WORDS --zipf $ZIPF --num $NUM" ;;
  multiturn) echo "--turns $TURNS --think $THINK --users 100000 --num $SESSIONS" ;;
  *)         echo "--num $NUM" ;;
esac; }

run_cell() { # <arm> <workload> <rep> <router-tag> <out-subdir> <replicas> <concurrency>
  local arm=$1 w=$2 rep=$3 tag=$4 sub=$5 repl=$6 conc=$7 WL
  read -r -a WL <<<"$(wl_args "$w")"
  # Some benchmark versions exit non-zero when ANY request failed. Do not abort a multi-hour experiment for that:
  # the JSON is still written and analysis/analyze.py reports the error count for the arm.
  bench "${arm}__${w}__rep${rep}" "$w" "$OUT/$sub" "$tag" "$repl" --concurrency "$conc" "${WL[@]}" --prom "$PROM_URL" \
    || echo "WARNING: ${arm}__${w}__rep${rep} exited non-zero (failed requests?); continuing. Check 'errors' in the report."
  sleep 10
}

exp_routing() { # <workload>
  local w=$1 n=${#ROUTERS[@]} rep k r
  deploy baseline
  for rep in $(seq 1 "$REPS"); do
    for ((k = 0; k < n; k++)); do
      r=${ROUTERS[$(((k + rep - 1) % n))]}          # rotate the order each repetition
      use_router "$r"
      run_cell "$r" "$w" "$rep" "$r" "routing-$w" 2 "$CONC"
    done
  done
}

exp_batching() {
  local rep c
  KV="" deploy baseline
  for rep in $(seq 1 "$REPS"); do
    for c in 1 2 4 8 16; do
      use_direct
      NUM=120 run_cell "c${c}" unique "$rep" direct batching 1 "$c"
    done
  done
}

exp_prefix_onoff() {
  local arms=("cache-on:baseline" "cache-off:no-prefix-cache") rep k arm variant
  for rep in $(seq 1 "$REPS"); do
    for ((k = 0; k < 2; k++)); do
      IFS=: read -r arm variant <<<"${arms[$(((k + rep - 1) % 2))]}"
      KV="" deploy "$variant"; use_direct
      NUM=120 run_cell "$arm" shared "$rep" direct prefix-onoff 1 4
    done
  done
}

exp_lmcache() {
  local arms=("control-prefixaware:prefixaware:lmcache-image-control" "lmcache-prefixaware:prefixaware:lmcache" "lmcache-kvaware:kvaware:lmcache")
  local n=${#arms[@]} rep k arm router variant prev_variant=""
  for rep in $(seq 1 "$REPS"); do
    for ((k = 0; k < n; k++)); do
      IFS=: read -r arm router variant <<<"${arms[$(((k + rep - 1) % n))]}"
      "$ROOT/scripts/set_router.sh" "$router"; CURRENT_ROUTER=$router    # router first: LMCache engines register with it
      deploy "$variant"
      # Changing the variant already restarts the engines (fresh caches, fresh registration with the new router).
      # Only force an extra restart when the variant did not change (or on the first arm), which saves ~6 min per arm.
      if [ -z "$prev_variant" ] || [ "$variant" = "$prev_variant" ]; then
        kubectl -n "$NS" rollout restart sts/qwen; kubectl -n "$NS" rollout status sts/qwen --timeout=20m
      fi
      prev_variant=$variant
      use_router "$router"
      run_cell "$arm" rag "$rep" "$router" lmcache 2 "$CONC"
    done
  done
}

exp_lmcache_offload() { # vLLM vs vLLM + LMCache CPU offload; single replica, no router, KV cache capped
  local arms=("vllm:offload-vllm" "vllm-lmcache:offload-lmcache") rep k arm variant prev_variant=""
  for rep in $(seq 1 "$REPS"); do
    for ((k = 0; k < 2; k++)); do
      IFS=: read -r arm variant <<<"${arms[$(((k + rep - 1) % 2))]}"
      deploy "$variant"
      # A variant change already restarts the pod (empty GPU and CPU caches); force a restart when the variant repeats.
      if [ -z "$prev_variant" ] || [ "$variant" = "$prev_variant" ]; then
        kubectl -n "$NS" rollout restart sts/qwen; kubectl -n "$NS" rollout status sts/qwen --timeout=20m
      fi
      prev_variant=$variant
      use_direct
      run_cell "$arm" rag "$rep" direct lmcache-offload 1 "${OFFLOAD_CONC:-4}"
    done
  done
}

case "$EXP" in
  batching)          exp_batching ;;
  prefix-onoff)      exp_prefix_onoff ;;
  routing-rag)       exp_routing rag ;;
  routing-multiturn) exp_routing multiturn ;;
  lmcache)           exp_lmcache ;;
  lmcache-offload)   exp_lmcache_offload ;;
  *) die "usage: $0 <batching|prefix-onoff|routing-rag|routing-multiturn|lmcache|lmcache-offload>" ;;
esac
echo "Done. Results in $OUT. Analyze with: python3 analysis/analyze.py $OUT"
