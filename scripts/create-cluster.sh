#!/usr/bin/env bash
# Creates the GKE cluster for this project. Run in Google Cloud Shell (or anywhere with gcloud).
#   bash scripts/create-cluster.sh
# Override any setting with an environment variable, e.g.  ZONE=us-central1-a bash scripts/create-cluster.sh
set -euo pipefail

PROJECT_ID="${PROJECT_ID:-$(gcloud config get-value project 2>/dev/null)}"
CLUSTER="${CLUSTER:-analytics-cluster}"
ZONE="${ZONE:-us-west1-b}"            # Oregon: closest region to Vancouver (us-west1-a had a stockout)
NODES="${NODES:-3}"
MACHINE="${MACHINE:-e2-standard-2}"   # 2 vCPU, 8 GB per node

if [ -z "$PROJECT_ID" ]; then
  echo "No GCP project set. Run: gcloud config set project <your-project-id>" >&2
  exit 1
fi

echo "Enabling the Kubernetes Engine API in $PROJECT_ID (no-op if already on)..."
gcloud services enable container.googleapis.com --project "$PROJECT_ID"

# --enable-dataplane-v2 turns on NetworkPolicy enforcement (k8s/network-policies.yaml).
# A zonal Standard cluster: one control plane in one zone, nodes we choose.
gcloud container clusters create "$CLUSTER" \
  --project "$PROJECT_ID" \
  --zone "$ZONE" \
  --num-nodes "$NODES" \
  --machine-type "$MACHINE" \
  --disk-size 30 \
  --enable-dataplane-v2 \
  --release-channel regular

# Point kubectl at the new cluster
gcloud container clusters get-credentials "$CLUSTER" --zone "$ZONE" --project "$PROJECT_ID"

kubectl get nodes -o wide
echo
echo "Cluster ready. Next: bash scripts/deploy.sh"
