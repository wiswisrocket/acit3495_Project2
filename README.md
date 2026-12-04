# ACIT 3495 Project 2: Kubernetes Deployment and Horizontal Scaling

The Project 1 microservices application (Data Collection and Analytics System), deployed to **Google Kubernetes Engine (GKE)**. The `enter-data` backend scales automatically with a Horizontal Pod Autoscaler (HPA), and k6 load tests measure how well that works.

Team: Luis Labao, Joshua Domino, Michael Mehram, Katrina de Guzman

## Team quick reference

The cluster is already deployed. Teammates don't run Part A; connect to the running cluster instead.

| Item | Value |
|---|---|
| GCP project ID | `project-6846aee9-75f5-4ddd-8a9` |
| Zone | `us-west1-b` |
| Cluster | `analytics-cluster` |
| Namespace | `analytics` |
| Enter Data | http://136.67.231.106 |
| Show Results | http://35.247.42.214 |
| Web and k6 login | in the team Discord chat (never commit it) |

The IPs stay the same while the cluster exists, including while it's paused. If they ever stop answering, check `kubectl -n analytics get svc`.

**Connect (each teammate, once, in your own Cloud Shell).** The project owner first adds your Google account under IAM & Admin → IAM → Grant access, with the role **Kubernetes Engine Developer**. Then:
```bash
gcloud config set project project-6846aee9-75f5-4ddd-8a9
gcloud container clusters get-credentials analytics-cluster --zone us-west1-b
kubectl -n analytics get pods,hpa      # lists the pods = you're in
```

**Rules**
- One cluster for the whole team. Only the project owner runs `create-cluster.sh`, `deploy.sh` and `teardown.sh`.
- The nodes are paused between work sessions to save money (see [Cost and cleanup](#cost-and-cleanup)). Post in the group chat before starting or stopping them, so nobody is mid-test.
- Only one load test runs at a time. Two at once double the traffic and spoil both sets of numbers.
- Every run's files go in `loadtest/results/` and get pushed to the repo.

## Architecture

```mermaid
flowchart TB
  user([Browser / k6]) -->|HTTP :80| lb1[GCP Load Balancer<br/>enter-data]
  user -->|HTTP :80| lb2[GCP Load Balancer<br/>show-results]

  subgraph gke[GKE cluster: 3 x e2-standard-2, namespace analytics]
    ed[enter-data<br/>Deployment, 1-8 pods]
    sr[show-results<br/>Deployment, 1 pod]
    hpa1{{HPA enter-data<br/>CPU 60%}} -. scales .-> ed
    hpa2{{HPA auth<br/>CPU 70%}} -. scales .-> auth
    ms[(metrics-server)] -. CPU usage .-> hpa1
    ms -. CPU usage .-> hpa2
    ed -->|/verify| auth[auth<br/>Deployment, 1-4 pods]
    sr -->|/verify| auth
    ed -->|INSERT| mysql[(MySQL 8.4<br/>StatefulSet + 5Gi PD)]
    auth --> mysql
    an[analytics<br/>Deployment, 1 pod] -->|every 30 s| mysql
    an --> mongo[(MongoDB 7<br/>StatefulSet + 2Gi PD)]
    sr --> mongo
  end
  lb1 --> ed
  lb2 --> sr
```

| Component | Kubernetes objects | Reached from | Scaling |
|---|---|---|---|
| enter-data (Node.js) | Deployment, LoadBalancer Service | Internet | HPA 1-8, CPU 60% |
| show-results (Node.js) | Deployment, LoadBalancer Service | Internet | fixed 1 |
| auth (Node.js) | Deployment, ClusterIP Service | enter-data, show-results | HPA 1-4, CPU 70% |
| analytics (Python) | Deployment (Recreate) | nothing (batch worker) | fixed 1: more replicas would repeat the same job |
| MySQL 8.4 | StatefulSet, headless Service, PVC 5Gi | auth, enter-data, analytics | fixed 1 (stateful) |
| MongoDB 7 | StatefulSet, headless Service, PVC 2Gi | analytics, show-results | fixed 1 (stateful) |

How Project 1 maps to Kubernetes:

| Docker Compose (Project 1) | Kubernetes (Project 2) |
|---|---|
| `services:` with `build:` | Deployments using images CI pushes to GHCR |
| `ports: 8081:3000` | `type: LoadBalancer` Service (public IP from GCP) |
| service names as hostnames | ClusterIP / headless Services + cluster DNS |
| internal `backend` network | NetworkPolicies (`k8s/network-policies.yaml`) |
| named volumes | PersistentVolumeClaims on GCP persistent disks |
| `.env` | Secret `app-secrets` (from `.env`) + ConfigMap `app-config` |
| `healthcheck:` | readiness, liveness and startup probes |
| `depends_on: service_healthy` | init containers that wait for the database port |
| `deploy.resources.limits` | `resources.requests` and `limits` |
| `cap_drop`, `read_only`, non-root | `securityContext` (drop ALL, readOnlyRootFilesystem, runAsNonRoot) |

## Repository layout

```
services/            application code (unchanged from Project 1)
k8s/                 Kubernetes manifests, applied with  kubectl apply -k k8s/
  db/                database init scripts (also used by docker-compose.yml)
  hpa.yaml           the autoscalers
scripts/             create-cluster.sh, deploy.sh, teardown.sh
loadtest/
  k6/load.js         the three load scenarios
  monitor.sh         logs replicas and CPU to CSV during a test
  plot.py            turns the CSVs into charts and a per-phase table
  results/           put test outputs here (commit them: they are the evidence)
.github/workflows/   CI: tests, manifest validation, image build and push to GHCR
docker-compose.yml   still works for running locally
```

---

## Part A: Deploy to GKE

Everything below runs in **Google Cloud Shell** (console.cloud.google.com, then the `>_` button). It already has `gcloud`, `kubectl` and `git`, so nothing needs installing on Windows.

**Step 1: Make the container images pullable.** CI builds the four images on every push to `main` and pushes them to `ghcr.io/wiswisrocket/acit3495-p2-<service>`. Because this repo is private, those packages start private. Pick one option:
- **Easiest:** on GitHub, open the profile, then **Packages**. For each `acit3495-p2-*` package, go to Package settings → Change visibility → **Public**.
- **Or keep them private:** create a GitHub personal access token (classic) with `read:packages` scope. In Step 5, run the deploy script as `GHCR_USER=<github user> GHCR_TOKEN=<token> bash scripts/deploy.sh`.

**Step 2: Pick the project and clone.**
```bash
gcloud config set project <your-project-id>
git clone https://github.com/wiswisrocket/acit3495_project2.git
cd acit3495_project2
```
(Private repo: when git asks for a password, use a personal access token.)

**Step 3: Create the cluster** (about 5-8 minutes).
```bash
bash scripts/create-cluster.sh
```
This creates a 3-node zonal cluster in `us-west1-b` (Oregon) with Dataplane V2, which enforces the NetworkPolicies. It also points `kubectl` at the cluster. If GCP reports a stockout (`GCE_STOCKOUT`, not enough resources in the zone), delete the failed cluster and retry elsewhere, e.g. `ZONE=us-west1-c bash scripts/create-cluster.sh`. Use that same `ZONE=` with `teardown.sh` and the resize commands later.

**Step 4: Fill in the secrets.**
```bash
cp .env.example .env
nano .env      # replace every change_me; letters and digits only
```
`SEED_USERNAME` / `SEED_PASSWORD` is the login for the web pages and for k6. `.env` is git-ignored, so never commit it.

**Step 5: Deploy.**
```bash
bash scripts/deploy.sh
```
The script creates the namespace and the `app-secrets` Secret, applies `k8s/` with kustomize, and waits until every pod is ready. The first MySQL start takes 1-2 minutes.

**Step 6: Get the public IPs.**
```bash
kubectl -n analytics get svc enter-data show-results -w
```
Wait until `EXTERNAL-IP` changes from `<pending>` to an address, then press Ctrl+C. Open `http://<enter-data IP>` and `http://<show-results IP>`. Use **http**, not https. Log in, enter some values, and about 30 s later the stats appear on Show Results (analytics runs every 30 s).

**Step 7: Check that microservice communication works.** Each of these is good demo material:
```bash
kubectl -n analytics get pods -o wide                # every pod Running and READY 1/1
kubectl -n analytics get pvc                         # both Bound
kubectl -n analytics get networkpolicy
kubectl -n analytics logs deploy/analytics --tail=5  # "cycle ok: N measurements"
kubectl -n analytics logs deploy/enter-data --tail=5 # "measurement stored"
kubectl top pods -n analytics                        # metrics-server works (the HPA needs it)
```

## Part B: HPA

The autoscalers are in `k8s/hpa.yaml` and are applied with everything else.

| | enter-data | auth |
|---|---|---|
| min / max replicas | 1 / 8 | 1 / 4 |
| metric | CPU, 60% of the 200m request | CPU, 70% of the 100m request |
| scale-out | immediately; at most double, or +2 pods, every 15 s | defaults |
| scale-in | after 60 s of lower load; at most -50% every 30 s | after 60 s |

The HPA calculates `desired = ceil(current × currentCPU% / target%)`, using pod CPU as a percentage of its **request**. The Deployments for enter-data and auth leave out `spec.replicas`, so re-applying the manifests never overrides the HPA. The default scale-down wait is 300 s; it's shortened to 60 s so scale-in fits in the demo.

Watch it live (in a second Cloud Shell tab):
```bash
kubectl -n analytics get hpa -w
kubectl -n analytics get pods -l app=enter-data -w
```

## Part C: Load testing

**Install k6 in Cloud Shell** (once):
```bash
curl -sSL https://github.com/grafana/k6/releases/download/v1.4.2/k6-v1.4.2-linux-amd64.tar.gz | tar xz
sudo mv k6-v1.4.2-linux-amd64/k6 /usr/local/bin/ && k6 version
pip install --user matplotlib      # for plot.py
```
(Or on Windows: `winget install k6 --source winget`. The commands are the same with PowerShell variable syntax.)

**Set the target** (every new terminal tab):
```bash
export BASE_URL=http://<enter-data EXTERNAL-IP>
export K6_USER=<SEED_USERNAME> K6_PASS=<SEED_PASSWORD>
mkdir -p loadtest/results
```

**The scenarios** in `loadtest/k6/load.js`. Load is set as requests per second, 80% `POST /api/data` and 20% `GET /api/data/recent`:

| PROFILE | What happens | Expected |
|---|---|---|
| `low` | 20 req/s for 4.5 min | baseline, 1 replica |
| `increasing` | 20 req/s, then ramps to `PEAK_RPS` over 5 min, holds 4 min | scale-out |
| `decreasing` | climbs to peak and holds 4 min, drops to 20 req/s, holds 6 min | scale-in |
| `full` | low, then increasing, then decreasing back to back (~20.5 min) | the whole story in one run, best for the charts |

**Step 1: Calibrate once.** Run a short ramp and watch `kubectl get hpa -w`:
```bash
k6 run -e BASE_URL=$BASE_URL -e USERNAME=$K6_USER -e PASSWORD=$K6_PASS \
  -e PROFILE=increasing -e RAMP=2m -e HOLD=1m -e PEAK_RPS=300 loadtest/k6/load.js
```
If enter-data never goes above about 60% CPU at the peak, raise `PEAK_RPS` (400, 600 and so on). If it hits 8 replicas with lots of errors, lower it. Use the same `PEAK_RPS` for every real run.

**Step 2: Run each scenario with recording.** Tab 1 starts the cluster recorder:
```bash
bash loadtest/monitor.sh loadtest/results/full-cluster.csv
```
Tab 2 runs k6 with a CSV and an HTML dashboard report:
```bash
K6_WEB_DASHBOARD=true K6_WEB_DASHBOARD_EXPORT=loadtest/results/full-report.html \
k6 run -e BASE_URL=$BASE_URL -e USERNAME=$K6_USER -e PASSWORD=$K6_PASS \
  -e PROFILE=full -e PEAK_RPS=<calibrated> \
  --out csv=loadtest/results/full.csv --summary-export=loadtest/results/full-summary.json \
  loadtest/k6/load.js
```
Let the monitor run about a minute past the end of k6 so the last scale-in is recorded, then press Ctrl+C. Repeat with `PROFILE=low`, `increasing` and `decreasing` if you want separate runs per scenario. Change the file names to match.

**Step 3: Make the charts.**
```bash
python3 loadtest/plot.py loadtest/results/full.csv loadtest/results/full-cluster.csv --out loadtest/results/full
```
This gives `full.png` (throughput and errors, response time, replicas and CPU on one time axis) and `full-phases.md` (one table row per phase). For a single-profile run, pass `--phases` (see the top of `plot.py`).

**Step 4: Optional experiments for the analysis questions.**
- *Did scaling help? (Q5)* Repeat `increasing` with autoscaling capped at 1 pod, then compare the two runs:
  ```bash
  kubectl -n analytics patch hpa enter-data -p '{"spec":{"maxReplicas":1}}'
  # ... run k6 + monitor with names like increasing-noscale ...
  kubectl apply -k k8s/     # restores max 8
  ```
- *Where's the next bottleneck? (Q7)* Watch `mysql_cpu_m` in the cluster CSV. Or turn off enter-data's 5 s token cache so every request goes through auth, then see whether auth scales:
  ```bash
  kubectl -n analytics patch configmap app-config -p '{"data":{"VERIFY_CACHE_MS":"1"}}'
  kubectl -n analytics rollout restart deploy/enter-data
  # ... run the test ... then set it back to "5000" and restart again
  ```

### Evidence checklist (screenshots and outputs for the report)

- [ ] `kubectl get nodes` and the GKE cluster page in the GCP console (public cloud)
- [ ] `kubectl -n analytics get all,pvc,hpa,networkpolicy`
- [ ] Both web apps working in a browser on their external IPs, with Show Results showing stats
- [ ] `kubectl describe hpa enter-data` (min/max, target, events like "New size: 4; reason: cpu resource utilization above target")
- [ ] `kubectl get hpa -w` and `get pods -w` during scale-out **and** during scale-in
- [ ] k6 end-of-test summary for each scenario, plus the HTML dashboard report
- [ ] `full.png` and `full-phases.md`
- [ ] Optional: the no-scaling comparison and the cache-off experiment

## Demo (recorded, about 13 min)

Each person records their own segment on their own time, during a shared recording window when the cluster is running. One editor stitches the four clips into one video.

| # | Segment | Presenter | Time | Needs the cluster |
|---|---|---|---|---|
| 1 | Deployment on GKE: GCP cluster page, architecture, `kubectl -n analytics get all,pvc,hpa,networkpolicy`, probes and limits in `k8s/enter-data.yaml` | Person 1 | 3 min | Yes |
| 2 | App works and services communicate: both apps in the browser, the request chain, logs, the network policy check | Person 2 | 3 min | Yes |
| 3 | HPA config, then live scale-out and scale-in: k6 and the watch in two Cloud Shell tabs side by side | Person 3, alone | 5 min | Yes |
| 4 | Load testing and results: how `load.js` works, then the charts, the phase table and the four analysis questions | Person 4 | 2 min | No |

**Segment 2, network policy check** (enter-data may reach MySQL, show-results may not):
```bash
CHECK="const s=require('net').connect(3306,'mysql');s.setTimeout(3000);s.on('connect',()=>{console.log('mysql: reachable');process.exit(0)});s.on('timeout',()=>{console.log('mysql: blocked');process.exit(1)});s.on('error',e=>{console.log('mysql: '+e.code);process.exit(1)})"
kubectl -n analytics exec deploy/enter-data -- node -e "$CHECK"     # mysql: reachable
kubectl -n analytics exec deploy/show-results -- node -e "$CHECK"   # mysql: blocked
```

**Segment 3, the two tabs.** First check `kubectl -n analytics get hpa` shows enter-data at 1 replica with low CPU. Then:
```bash
# tab 1: refreshes every 5 s with a clock in the header, so trimmed waits still read as real
watch -n 5 'kubectl -n analytics get hpa; echo; kubectl -n analytics get pods -l app=enter-data'

# tab 2: a shortened ramp
k6 run -e BASE_URL=$BASE_URL -e USERNAME=$K6_USER -e PASSWORD=$K6_PASS \
  -e PROFILE=increasing -e RAMP=2m -e HOLD=2m -e PEAK_RPS=<calibrated> loadtest/k6/load.js
```
When k6 ends, the 60 s window passes and replicas halve every 30 s back to 1, about 2-3 minutes. Keep a recorded run from Part C as a backup.

**Recording rules**
- Post "recording now" and "done" in the group chat. While someone records, nobody else runs a load test or changes the cluster.
- Screen plus camera, 1080p, large font in Cloud Shell and the browser, notifications off. `.env` and passwords never on screen.
- Open with "I'm ___, and I'll cover ___". Keep to the segment time. Name the clip `seg<N>-<name>.mp4`.
- Editor: clips in order 1 to 4, trim the scale-in waiting but keep the watch clock visible on both sides of each cut, and have a teammate watch the final MP4 end to end before submitting.

## Cost and cleanup

The cluster costs money for every hour it exists (3 VMs, 2 load balancers, 2 disks). The three nodes are most of it, at about $0.20 an hour, or roughly $5 a day if left on. Check current pricing on the GCP console and set a billing budget alert.

**Pause between sessions** (project owner). Scaling the nodes to 0 stops the VM charges. The IPs and the database data are kept:
```bash
# pause
gcloud container clusters resize analytics-cluster --node-pool default-pool --num-nodes 0 --zone us-west1-b
# resume, then wait until every pod is Running and READY
gcloud container clusters resize analytics-cluster --node-pool default-pool --num-nodes 3 --zone us-west1-b
kubectl -n analytics get pods -w
```

**Delete everything** when the demo is recorded and the results are pushed:
```bash
bash scripts/teardown.sh
```
The script deletes the namespace (releasing the load balancers and disks) and then the cluster. Afterwards it lists any leftover disks or forwarding rules; both lists should be empty.

## Running locally (optional)

`docker compose up -d --build` still works exactly as in Project 1. Copy `.env.example` to `.env` first. The original Node load script is kept at `loadtest/simple-load-test.js`.
