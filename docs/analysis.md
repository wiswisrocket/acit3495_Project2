# Project 2 – Analysis and Discussion

All figures come from the main load test (`PROFILE=full`, peak 150 req/s, 2026-12-04 02:37–02:58 UTC). The files are `full.png`, `full-phases.md`, `full-cluster.csv`, `full.csv.gz` and `full-summary.json` in `loadtest/results/`. Times are minutes since the test started. The files `hpa-watch.txt`, `pods-watch.txt` and `hpa-describe-after.txt` come from a separate, shorter **calibration run** made just before the main run (it reached 6 replicas). They are cited as such below.

## 1. Did the backend scale out and scale in?

Yes. The enter-data HPA (1–8 replicas, 60% CPU target) scaled out and back in automatically, with no manual action.

**Main run (from `full-cluster.csv`, sampled every \~6 s):**

| Time | Load | enter-data CPU (% of request) | Event |
| --- | --- | --- | --- |
| 0–5.5 min | 20 req/s, then ramping | 26–29% | 1 replica (baseline) |
| 5.5 min | ≈70 req/s | 82% | HPA sets desired = 2 |
| 5.7 min |  |  | 2nd pod Ready (≈13 s after the decision) |
| 7.9 min | ≈130 req/s | 65–66% | Scaled out to 3 replicas |
| 8.5–12.5 min | 150 req/s plateau | 52–54% | Stayed at 3 (below target, so no 4th pod) |
| 14.5 min | back to 20 req/s | 37% | Scaled in 3 → 2 |
| 15.7 min | 20 req/s | 14% | Scaled in 2 → 1 |

The replicas panel of `full.png` shows the same steps 1 → 2 → 3 → 2 → 1. The desired and actual lines track each other, with a short lag on each step.

**Calibration run (higher peak):** `hpa-describe-after.txt` records HPA events "New size: 2, 3, 4, 5, 6; reason: cpu resource utilization above target" and then "New size: 3" and "New size: 1; reason: … below target". `hpa-watch.txt` shows CPU reaching 151% of the request at 2 pods before the extra pods were added. `pods-watch.txt` shows the new pods going from Pending to Running and later Terminating. So the HPA also scaled further when the load was heavier.

## 2. Did horizontal scaling improve the ability to handle more requests?

Mostly yes, but the main run was not heavy enough to prove it on its own.

**What the data shows:**

- Throughput grew from 18.6 req/s (low phase) to a 150 req/s plateau, which is 7.5× the baseline. All 82,815 requests succeeded (0% errors) and every check passed.
- Total enter-data CPU rose roughly in line with the load, from about 52m at 20 req/s to about 320m at 150 req/s. Spread over 3 pods, that is 52–54% per pod, just under the 60% target. Scaling kept each pod in its target range. Without it, one pod would have run at about 160% of its CPU request.
- The median response time stayed at about 7 ms in every phase, so typical users saw no slowdown as the load grew.

**The limit of this evidence:** about 320m of CPU is still below one pod's 500m limit. A single pod might therefore have coped with 150 req/s, only with higher latency. We did not run the `increasing` scenario with the HPA capped at 1 replica, so there is no direct before/after comparison.

**Stronger evidence from the calibration run:** at its higher peak, the 2 pods together used about 600m of CPU (151% of a 200m request each). That is more than one pod's 500m limit, so a single pod would have been CPU-throttled at that load. The HPA added pods up to 6 instead. This suggests scaling matters once the load goes beyond roughly 150–200 req/s.

## 3. How did response time, throughput and CPU change under increasing load?

**Per phase (from `full-phases.md`):**

| Phase | Avg throughput | Median | p95 | Errors | Replicas | Avg enter-data CPU | Avg MySQL CPU |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Low | 18.6 req/s | 7 ms | 10 ms | 0% | 1 | 17% | 72m |
| Increasing | 113.9 req/s | 7 ms | 19 ms | 0% | 1–3 | 53% | 207m |
| Decreasing | 36.3 req/s | 7 ms | 10 ms | 0% | 3 → 1 | 28% | 129m |

**Minute by minute (from `full.csv.gz` and `full-cluster.csv`):**

| Minute | Throughput | Median | p95 | p99 | Replicas | enter-data CPU | MySQL CPU |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 2 | 20 req/s | 7.2 ms | 9.4 ms | 15 ms | 1 | 26% | 86m |
| 5 | 72 req/s | 7.2 ms | 10.3 ms | 47 ms | 1 → 2 | 51–82% | 127–148m |
| 7 | 124 req/s | 7.0 ms | 14.7 ms | 63 ms | 2 | 47–65% | 201–219m |
| 9 | 150 req/s | 6.9 ms | 21.5 ms | 74 ms | 3 | 52–66% | 257–264m |
| 11 | 150 req/s | 6.8 ms | 34.2 ms | 133 ms | 3 | 54% | 265–277m |
| 13 | 85 req/s | 7.0 ms | 9.9 ms | 33 ms | 3 | 37–52% | 235–260m |
| 17 | 20 req/s | 7.3 ms | 9.7 ms | 15 ms | 1 | 25% | 93m |

**Observations:**

- **Throughput** followed the requested rate exactly (20 → 150 → 20 req/s). k6 never fell behind, so the system kept up with every target rate.
- **Response time:** the median did not change (6.8–7.6 ms). The tail did grow: p95 went from about 10 ms at baseline to 34 ms in the last minute of the plateau, and p99 from about 15 ms to 133 ms. The slowest request was 283 ms. The tail recovered to baseline within a minute of the load dropping.
- **CPU:** total enter-data CPU scaled almost linearly with requests, at about 2–2.6 millicores per request/s. The per-pod percentage rose with load and fell each time a pod was added (82% → 47% after the 2nd pod, 66% → 52% after the 3rd). That sawtooth is the HPA working. MySQL CPU rose about 3× on average (72m → 207m) and peaked at 277m.
- The tail latency kept rising during the plateau even though enter-data was below its CPU target (52–54%). MySQL CPU was at its highest at the same time. This points to the database, not enter-data, as the cause of the slower requests (see Q4).

## 4. What limitations or bottlenecks did we observe?

1. **The test didn't find the breaking point.** The main run used only 3 of the 8 allowed replicas and had 0 errors. We know the system handles 150 req/s comfortably, but not where it fails. A higher `PEAK_RPS`, or the calibration run's peak held for longer, would show that.
2. **MySQL is the likely next bottleneck.** It is a single-replica StatefulSet that cannot scale horizontally, and 80% of requests are `INSERT`s into it. Its CPU went from 72m to 277m, above its 250m request (but still below its 1-core limit). Tail latency peaked at the same moment. Adding enter-data pods also adds database connections (pool of 10 per pod), which puts more load on the same database.
3. **The auth HPA never activated.** auth stayed at 1 replica with at most about 8% CPU, because enter-data caches token checks for 5 s. The auth HPA is configured but untested under load. The README's cache-off experiment (`VERIFY_CACHE_MS=1`) would test it.
4. **Scaling reacts with a delay.** metrics-server updates CPU about once a minute (the flat steps in the CPU panel of `full.png`). One pod ran at 82% for about a minute before the 2nd pod was added. Each new pod then took about 13 s to become Ready, because its init container waits for MySQL and the readiness probe has to pass first. The p95 spike to about 47 ms around minute 5 matches this gap. A sudden burst would hit the existing pods before help arrives.
5. **Scale-in is deliberately slow.** The 60 s stabilization window plus the "at most −50% every 30 s" rule kept 3 pods running about 2 minutes after the load had dropped. This prevents flapping but costs extra pod time. The default 300 s window would be even slower.
6. **Test setup limits:**
   - The load came from one k6 client in Cloud Shell, so response times include the internet path to the GCP load balancer.
   - Each scenario ran once, with no repeats to show run-to-run variation.
   - The cluster has 3 e2-standard-2 nodes. Scaling to all 8 enter-data pods at full limits could eventually need more nodes, and the cluster has no node autoscaler.
