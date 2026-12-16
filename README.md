# Production-LLM-Serving-Stack-on-Kubernetes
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
