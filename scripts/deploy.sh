#!/usr/bin/env bash
# Deploys (or updates) the whole application into the "analytics" namespace.
#   cp .env.example .env    # then fill in every change_me value
#   bash scripts/deploy.sh
# Safe to re-run: everything is "apply", nothing is deleted.
set -euo pipefail
cd "$(dirname "$0")/.."

NS=analytics

if [ ! -f .env ]; then
  echo ".env not found. Run: cp .env.example .env  and fill in the values." >&2
  exit 1
fi
if grep -q "change_me" .env; then
  echo ".env still contains change_me values. Replace them first." >&2
  exit 1
fi

kubectl apply -f k8s/namespace.yaml

# Secret from .env. Rendered locally and applied, so re-running updates it in place.
kubectl -n "$NS" create secret generic app-secrets --from-env-file=.env \
  --dry-run=client -o yaml | kubectl apply -f -

# Optional: pull secret for private GHCR images.
#   GHCR_USER=<github user> GHCR_TOKEN=<PAT with read:packages> bash scripts/deploy.sh
if [ -n "${GHCR_USER:-}" ] && [ -n "${GHCR_TOKEN:-}" ]; then
  kubectl -n "$NS" create secret docker-registry ghcr-pull \
    --docker-server=ghcr.io --docker-username="$GHCR_USER" --docker-password="$GHCR_TOKEN" \
    --dry-run=client -o yaml | kubectl apply -f -
fi

kubectl apply -k k8s/

echo
echo "Waiting for the databases (first start can take a couple of minutes)..."
kubectl -n "$NS" rollout status statefulset/mysql --timeout=300s
kubectl -n "$NS" rollout status statefulset/mongo --timeout=300s
echo "Waiting for the services..."
for d in auth enter-data analytics show-results; do
  kubectl -n "$NS" rollout status deployment/"$d" --timeout=300s
done

echo
kubectl -n "$NS" get pods,svc,hpa
echo
echo "External IPs can take 1-2 minutes to appear. Watch with:"
echo "  kubectl -n $NS get svc enter-data show-results -w"
