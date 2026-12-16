# Running the Experiments

## Prerequisites

- Running GKE cluster with GPU resources
- vLLM deployment
- vLLM router
- Prometheus monitoring
- Python benchmark dependencies

## Experiment 1: Round-Robin vs. Prefix-Aware Routing

This experiment compares inference latency, throughput,
and prefix cache reuse across two routing strategies.

### Configuration

- Model: Qwen2.5-1.5B-Instruct
- Replicas: 2
- Concurrency: 8
- Requests per run: 240
- KV cache blocks per replica: 550
- Repetitions: 3

### Run the Experiment

```bash
KV_BLOCKS=550 REPS=3 bash scripts/run_experiments.sh routing-rag
```

## Experiment 2: vLLM vs. vLLM + LMCache

This experiment evaluates the impact of external KV cache
reuse on inference latency and throughput.

### Configuration

- Model: Qwen2.5-1.5B-Instruct
- Replicas: 1
- Concurrency: 4
- Requests per run: 240
- KV cache blocks: 550
- Repetitions: 3

### Run the Experiment

```bash
KV_BLOCKS=550 REPS=3 bash scripts/run_experiments.sh lmcache-offload
```

## Analyze the Results

```bash
python3 analysis/analyze.py results/
```

## Results

Benchmark measurements are stored in the `results/` directory.