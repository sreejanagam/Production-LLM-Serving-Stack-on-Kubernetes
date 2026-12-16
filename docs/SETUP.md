# Infrastructure Setup and Deployment

This guide describes how to deploy Qwen2.5-1.5B-Instruct using vLLM on Google Kubernetes Engine (GKE), configure request routing, and set up Prometheus and Grafana.

## 1. Prerequisites

- Google Cloud project with billing enabled
- NVIDIA L4 GPU quota and availability in the selected zone
- Google Cloud CLI, kubectl, GKE authentication plugin, Helm, Git, curl and Python 3
- Google Cloud Shell or a local terminal with the required tools

## 2. Clone the Repository

```bash
git clone https://github.com/sreejanagam/Production-LLM-Serving-Stack-on-Kubernetes.git
cd Production-LLM-Serving-Stack-on-Kubernetes
chmod +x scripts/*.sh
```

Install the benchmark and analysis dependencies:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install aiohttp -r analysis/requirements.txt
```

## 3. Configure Google Cloud

Set the project and cluster parameters. The following values are an example for a new zonal Standard cluster; replace them as needed. These provisioning commands are a suggested reproduction environment, not a record of the original cluster creation commands. Check GPU availability and current CLI support before running them. Creating resources incurs charges.

```bash
export PROJECT_ID="YOUR_GCP_PROJECT_ID"
export REGION="us-central1"
export ZONE="us-central1-c"
export CLUSTER="vllm-cluster"

gcloud config set project "$PROJECT_ID"
gcloud services enable compute.googleapis.com container.googleapis.com
```

## 4. Create a GKE Cluster

Create a Standard cluster with a CPU node pool for the router and monitoring services.

```bash
gcloud container clusters create "$CLUSTER" \
  --zone "$ZONE" \
  --machine-type e2-standard-4 \
  --num-nodes 1
```

If a suitable cluster already exists, skip cluster creation and use its name and zone instead.

Connect kubectl to the cluster:

```bash
gcloud container clusters get-credentials "$CLUSTER" --zone "$ZONE"
kubectl get nodes
```

## 5. Create the GPU Node Pool

The Kubernetes manifests require a GPU node pool named `gpu-pool`. The monitoring configuration expects a CPU node pool named `default-pool`.

The following example provisions one L4 GPU with two time-sharing allocations, allowing two vLLM replicas to share one physical GPU for the routing experiment.

```bash
gcloud container node-pools create gpu-pool \
  --cluster "$CLUSTER" \
  --zone "$ZONE" \
  --machine-type g2-standard-8 \
  --accelerator type=nvidia-l4,count=1,gpu-driver-version=default,gpu-sharing-strategy=time-sharing,max-shared-clients-per-gpu=2 \
  --num-nodes 1
```

GPU quota and zonal capacity must be available. This example uses GPU time-sharing, not two independent GPUs. If using separate GPUs, configure sufficient GPU nodes instead and document that difference when reporting benchmark results.

Check node readiness and GPU allocation:

```bash
kubectl get nodes -L cloud.google.com/gke-nodepool
kubectl get nodes -l cloud.google.com/gke-nodepool=gpu-pool \
  -o custom-columns='NAME:.metadata.name,GPU:.status.allocatable.nvidia\.com/gpu'
```

Wait until the GPU node is Ready and advertises enough GPU allocations before deploying the two-replica baseline.

## 6. Set Up Prometheus and Grafana

Before installation, configure a secure Grafana admin credential in `monitoring/kube-prometheus-stack-values.yaml` locally or use a Kubernetes Secret. Do not commit credentials.

```bash
bash scripts/setup.sh
kubectl get pods -n monitoring
```

The setup script creates the namespaces, installs the monitoring stack using Helm, applies the ServiceMonitor configuration and loads the Grafana dashboard.

## 7. Deploy vLLM

```bash
KV_BLOCKS=550 bash scripts/deploy_engines.sh baseline
```

This deploys two vLLM replicas using the baseline Kustomize overlay, with native prefix caching enabled and the GPU KV cache capped at 550 blocks per replica.

```bash
kubectl get pods -n llm-serving -o wide
kubectl get svc -n llm-serving
kubectl logs -n llm-serving qwen-0 --tail=50
```

## 8. Configure the vLLM Router

```bash
bash scripts/set_router.sh roundrobin
```

The script installs the router using the vLLM production-stack Helm chart. The routing policy can be changed using:

```bash
bash scripts/set_router.sh prefixaware
```

## 9. Access the Services

```bash
bash scripts/port_forward.sh start
```

| Service | Local URL |
| --- | --- |
| vLLM Router | http://localhost:8080 |
| Prometheus | http://localhost:9090 |
| Grafana | http://localhost:3000 |

For Cloud Shell, use Web Preview to access browser-based services on the corresponding ports.

## 10. Verify Inference

List the available models:

```bash
curl http://localhost:8080/v1/models
```

Send a streaming inference request:

```bash
curl -N http://localhost:8080/v1/chat/completions \
  -H 'Content-Type: application/json' \
  -d '{
    "model": "Qwen/Qwen2.5-1.5B-Instruct",
    "stream": true,
    "max_tokens": 100,
    "messages": [{"role": "user", "content": "Explain KV caching in LLM inference."}]
  }'
```

Check the engine and router status:

```bash
kubectl -n llm-serving get pods -o wide
kubectl -n llm-serving get svc
curl -fsS http://localhost:9090/-/ready
```

Verify pod readiness, GPU allocation, cache capacity, router connectivity and Prometheus metrics before benchmarking. Port-forwarding can affect measured latency; keep the access method consistent across comparison arms.

## 11. Monitoring

Open Grafana and select the dashboard **LLM serving: routing and KV cache**. Use the configured admin credentials. In Prometheus, check that the vLLM metrics targets are being scraped successfully.

## 12. Run the Experiments

Follow [EXPERIMENTS.md](EXPERIMENTS.md) for the experimental methodology. Run from the repository root:

```bash
# Experiment 1: only the two routing policies reported in the README
ROUTERS_LIST="roundrobin prefixaware" KV_BLOCKS=550 REPS=3 CONC=8 NUM=240 DOCS=24 bash scripts/run_experiments.sh routing-rag

# Experiment 2: single replica, direct access, no router
KV_BLOCKS=550 REPS=3 OFFLOAD_CONC=4 NUM=240 DOCS=24 bash scripts/run_experiments.sh lmcache-offload
```

The experiment driver switches engine overlays and manages port-forwarding. The first command explicitly excludes session-aware routing, which the driver otherwise tests by default.

## 13. Clean Up Resources

Stop port-forwarding and remove the inference deployment:

```bash
bash scripts/port_forward.sh stop
bash scripts/teardown.sh
```

To stop GPU node usage when the experiment is finished, resize the zonal GPU node pool to zero:

```bash
gcloud container clusters resize "$CLUSTER" \
  --node-pool gpu-pool \
  --num-nodes 0 \
  --zone "$ZONE"
```

CPU nodes, cluster management and persistent disks may continue to incur charges. To remove the entire dedicated cluster when it is no longer needed, first download any results and metrics you want to retain, then run:

```bash
gcloud container clusters delete "$CLUSTER" --zone "$ZONE"
```

Review remaining disks, networking resources and Cloud Billing after cleanup. Delete only resources dedicated to this project.
