<h1 align="center">
  Production LLM Serving Stack on Kubernetes
</h1>

<p align="center">
  <strong>
    High-throughput LLM serving, prefix-aware routing,
    and KV cache optimization on GKE.
  </strong>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Python-3.x-3776AB?logo=python&logoColor=white" alt="Python">
  <img src="https://img.shields.io/badge/vLLM-Inference-6854C4" alt="vLLM">
  <img src="https://img.shields.io/badge/Kubernetes-GKE-326CE5?logo=kubernetes&logoColor=white" alt="Kubernetes">
  <img src="https://img.shields.io/badge/NVIDIA-L4-76B900?logo=nvidia&logoColor=white" alt="NVIDIA">
  <img src="https://img.shields.io/badge/LMCache-KV_Cache-168879" alt="LMCache">
  <img src="https://img.shields.io/badge/Prometheus-Monitoring-E6522C?logo=prometheus&logoColor=white" alt="Prometheus">
</p>

<p align="center">
  <a href="#system-architecture">Architecture</a> ·
  <a href="#experiments-and-results">Benchmark Results</a> ·
  <a href="docs/SETUP.md">Setup Guide</a> ·
  <a href="docs/EXPERIMENTS.md">Experiments</a>
</p>

A Kubernetes-based LLM serving project that investigates how request routing, prefix reuse, and external KV caching affect inference latency and throughput under concurrent workloads. The system uses vLLM on Google Kubernetes Engine (GKE) and evaluates routing and caching strategies through controlled performance benchmarks.

Serving a Large Language Model efficiently to multiple users simultaneously is a significant engineering challenge.<br>
As the number of concurrent requests increases, how can we maintain low inference latency, high throughput, and efficient utilization of available GPU resources?<br>
One approach to improving inference efficiency is KV caching, which allows the model to reuse previously computed key-value representations instead of repeating computations for shared prompt prefixes. However, in a multi-replica inference system, the choice of request routing strategy can influence cache reuse and overall serving performance.<br>
In this project, we deploy an LLM on Google Kubernetes Engine (GKE) using vLLM and evaluate how different request routing strategies and external KV cache reuse affect inference latency, throughput, and cache efficiency under concurrent workloads. We compare round-robin and prefix-aware routing strategies and investigate the impact of integrating LMCache with vLLM.

## Tech Stack

- Python
- vLLM
- Google Cloud Platform (GCP)
- Google Kubernetes Engine (GKE)
- NVIDIA L4 GPU
- Hugging Face
- LMCache
- Prometheus
- OpenAI-compatible API

## Experiments and Results

### Experiment 1: Round-Robin vs. Prefix-Aware Routing

![Round-Robin vs Prefix-Aware Routing](assets/routing-comparison.png)

**Observations:**

Prefix-aware routing consistently achieved lower P95 TTFT
across all three benchmark runs compared to round-robin routing.

The prefix cache hit rate increased from 56.04% to 79.22%,
while P95 TTFT decreased by 18.33%, with nearly unchanged
output throughput.

These results highlight the importance of cache locality
in reducing redundant prefill computation and improving
inference responsiveness.

### Experiment 2: vLLM vs. vLLM + LMCache

![LMCache Integration Results](assets/lmcache-comparison.png)

**Observations:**

LMCache successfully enabled external KV cache reuse,
achieving a 39% external cache hit rate.

However, P95 TTFT increased and output throughput decreased
slightly under the tested workload. This demonstrates that
external KV cache reuse does not always translate into
improved inference performance.

## System Architecture

The system has GPU-enabled vLLM inference replicas deployed on Google Kubernetes Engine (GKE), with a centralized vLLM router responsible for distributing incoming requests in the multi-replica routing experiment.

- **Inference Engine:** vLLM serves the model using continuous batching, PagedAttention, and native prefix caching.
- **Routing Layer:** The vLLM production-stack router distributes requests across inference replicas.
- **KV Cache Management:** LMCache enables external KV cache storage and retrieval through CPU offloading.
- **Infrastructure:** Kubernetes manages inference deployments, services, and GPU resource allocation.
- **Observability:** Prometheus collects inference metrics, which can be visualized using Grafana.
- **Benchmarking:** Python-based benchmark scripts generate concurrent workloads and record performance metrics.

### Experiment 1 — Request Routing Architecture

![Request Routing Architecture](assets/routing-architecture.png)

It has two vLLM replicas behind a router to evaluate round-robin and prefix-aware routing strategies under concurrent workloads.

### Experiment 2 — External KV Cache Reuse Architecture

![External KV Cache Architecture](assets/lmcache-architecture.png)

It has a single vLLM replica integrated with LMCache to evaluate external KV cache reuse through CPU offloading and its impact on inference performance.

## How Request Routing Works

When multiple vLLM replicas serve the same model, the routing
strategy determines which replica processes each incoming request.

### Round-Robin Routing

Distributes incoming requests sequentially across available
inference replicas without considering cached prompt prefixes.

### Prefix-Aware Routing

Routes requests to replicas likely to contain the KV cache
associated with matching prompt prefixes, reducing redundant
prefill computations.

### KV Cache Management with LMCache

LMCache enables external storage and retrieval of previously
computed KV cache blocks, allowing inference requests to reuse
cached computations beyond the local GPU KV cache.

## Experimental Configuration

| Parameter | Experiment 1 | Experiment 2 |
|---|---|---|
| Model | Qwen2.5-1.5B-Instruct | Qwen2.5-1.5B-Instruct |
| GPU | NVIDIA L4 | NVIDIA L4 |
| Inference Engine | vLLM | vLLM |
| Replicas | 2 | 1 |
| Workload | Synthetic RAG | Synthetic RAG |
| Concurrency | 8 | 4 |
| Requests per Run | 240 | 240 |
| Repetitions | 3 | 3 |


## Evaluation Metrics

- **Time to First Token (TTFT):** Time taken to receive the first generated token after submitting a request.
- **Time Per Output Token (TPOT):** Average time taken to generate each subsequent output token.
- **End-to-End Latency:** Total time required to complete an inference request.
- **Output Throughput:** Number of output tokens generated per second.
- **Request Throughput:** Number of successfully completed requests per second.
- **Prefix Cache Hit Rate:** Percentage of queried prefix tokens successfully reused from the native vLLM prefix cache.
- **External KV Cache Hit Rate:** Percentage of queried tokens successfully retrieved from the external KV cache through LMCache.

## References

- [vLLM](https://github.com/vllm-project/vllm)
- [vLLM Documentation](https://docs.vllm.ai/)
- [vLLM Production Stack](https://github.com/vllm-project/production-stack)
- [LMCache](https://github.com/LMCache/LMCache)
- [LMCache Documentation](https://docs.lmcache.ai/)
- [PagedAttention Research Paper](https://arxiv.org/abs/2309.06180)
- [Google Kubernetes Engine (GKE)](https://cloud.google.com/kubernetes-engine/docs)
- [Kubernetes Documentation](https://kubernetes.io/docs/)
- [Prometheus](https://prometheus.io/docs/)
- [Grafana](https://grafana.com/docs/)
