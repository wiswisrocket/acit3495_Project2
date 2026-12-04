#!/usr/bin/env bash
# Deletes the GKE cluster so it stops costing money.
# Deleting the cluster also deletes its LoadBalancers. The database disks are
# deleted with their PVCs, which go with the namespace below.
# Take your screenshots and copy your results off first: this cannot be undone.
set -euo pipefail
CLUSTER="${CLUSTER:-analytics-cluster}"
ZONE="${ZONE:-us-west1-b}"

read -r -p "Delete namespace 'analytics' and cluster '$CLUSTER' in $ZONE? Type yes: " answer
[ "$answer" = "yes" ] || { echo "Cancelled."; exit 1; }

# Removing the namespace first releases the LoadBalancer IPs and persistent disks cleanly.
kubectl delete namespace analytics --wait=true || true
gcloud container clusters delete "$CLUSTER" --zone "$ZONE" --quiet

echo "Done. Check for leftovers (should be empty):"
gcloud compute disks list --filter="name~pvc-"
gcloud compute forwarding-rules list
