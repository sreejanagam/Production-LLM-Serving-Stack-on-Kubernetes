# Benchmark script goes here

Copy your benchmark script into this folder as `bench_qwen.py` (it is intentionally not part of this package).
Use the **raw-prompt `/v1/completions` version (`kvaware.py`)** for every arm of every routing/LMCache experiment, so that all
arms use the same endpoint and prompt format.
`scripts/run_experiments.sh` calls it as `bench/bench_qwen.py` (override with `BENCH=/path/to/script`).

The runner relies on these properties of the script, which your current version already has:
`--concurrency/--rate`, `--workload {unique,shared,rag,multiturn}`, `--docs/--doc-words/--zipf`, `--turns/--think/--users`,
`--prom/--prom-job`, `--router/--replicas/--label/--out`, per-run unique cache tag, per-pod Prometheus deltas.

Two small changes are recommended (the runner already avoids the first by giving every run a unique label):
1. Name the JSON file `<label>_<timestamp>.json` so re-using a label never overwrites raw data.
2. Add the per-pod request split to the CSV row, e.g.
   `row['req_split'] = json.dumps({p: r['completed_requests'] for p, r in per.items()})`
