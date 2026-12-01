"""Turn a k6 CSV and a monitor.sh CSV into report charts and a per-phase table.

    pip install matplotlib            (once; Cloud Shell: pip install --user matplotlib)
    python loadtest/plot.py results/full.csv results/full-cluster.csv --out results/full

Produces:
    <out>.png        four stacked charts on one time axis:
                     throughput + errors, response time, replicas, CPU
    <out>-phases.md  table per phase (low / increasing / decreasing) for the report

Phase boundaries default to the "full" profile with default RAMP=5m and HOLD=4m.
If you changed them, or ran a single profile, pass --phases, e.g.
    --phases "low:0-210,increasing:210-750,decreasing:750-1230"
(seconds from the start of the k6 run).
"""

import argparse
import csv
import math
from collections import defaultdict
from datetime import datetime, timezone

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.ticker import MaxNLocator  # noqa: E402

BUCKET = 10  # seconds per point on the charts


def parse_phases(text):
    phases = []
    for part in text.split(","):
        name, span = part.split(":")
        start, end = span.split("-")
        phases.append((name.strip(), float(start), float(end)))
    return phases


def pct(values, p):
    if not values:
        return float("nan")
    values = sorted(values)
    k = (len(values) - 1) * p / 100
    lo, hi = math.floor(k), math.ceil(k)
    return values[lo] + (values[hi] - values[lo]) * (k - lo)


def load_k6(path):
    """Returns per-request rows: (unix_ts, duration_ms, failed, name). Setup/login is skipped.

    Each request's http_req_duration row carries expected_response=true/false, which is
    exactly what k6 counts as a failure (non-2xx/3xx status or a network error)."""
    rows = []
    with open(path, newline="") as f:
        for row in csv.DictReader(f):
            if row["metric_name"] != "http_req_duration" or row.get("group", "").startswith("::setup"):
                continue
            failed = row.get("expected_response", "true") != "true"
            rows.append((int(row["timestamp"]), float(row["metric_value"]), failed, row.get("name", "")))
    return rows


def load_cluster(path):
    rows = []
    with open(path, newline="") as f:
        for row in csv.DictReader(f):
            ts = datetime.strptime(row["time_utc"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp()

            def num(key):
                v = row.get(key, "")
                return float(v) if v not in ("", None) else float("nan")

            rows.append(
                {
                    "ts": ts,
                    "enter_replicas": num("enter_replicas"),
                    "enter_desired": num("enter_desired"),
                    "enter_cpu_pct": num("enter_cpu_pct"),
                    "enter_ready": num("enter_ready"),
                    "auth_replicas": num("auth_replicas"),
                    "auth_cpu_pct": num("auth_cpu_pct"),
                    "mysql_cpu_m": num("mysql_cpu_m"),
                }
            )
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("k6_csv")
    ap.add_argument("cluster_csv")
    ap.add_argument("--out", default="results/report")
    ap.add_argument("--phases", default="low:0-210,increasing:210-750,decreasing:750-1230")
    ap.add_argument("--target", type=float, default=60, help="HPA CPU target %% (drawn as a line)")
    args = ap.parse_args()

    reqs = load_k6(args.k6_csv)
    if not reqs:
        raise SystemExit("No requests found in the k6 CSV.")
    cluster = load_cluster(args.cluster_csv)
    t0 = min(r[0] for r in reqs)

    # --- bucket the k6 data ---
    buckets = defaultdict(lambda: {"n": 0, "fail": 0, "dur": []})
    for ts, dur, failed, _ in reqs:
        b = buckets[(ts - t0) // BUCKET]
        b["n"] += 1
        b["fail"] += failed
        b["dur"].append(dur)
    keys = sorted(buckets)
    x = [k * BUCKET / 60 for k in keys]  # minutes
    rps = [buckets[k]["n"] / BUCKET for k in keys]
    err = [100 * buckets[k]["fail"] / buckets[k]["n"] for k in keys]
    p50 = [pct(buckets[k]["dur"], 50) for k in keys]
    p95 = [pct(buckets[k]["dur"], 95) for k in keys]

    cx = [(c["ts"] - t0) / 60 for c in cluster]
    phases = parse_phases(args.phases)

    # --- charts ---
    fig, ax = plt.subplots(4, 1, figsize=(11, 12), sharex=True)
    for a in ax:
        for i, (name, s, e) in enumerate(phases):
            if i % 2 == 1:
                a.axvspan(s / 60, e / 60, color="0.93", zorder=0)
        a.grid(alpha=0.3)
    for name, s, e in phases:
        ax[0].text((s + e) / 120, 1.02, name, transform=ax[0].get_xaxis_transform(), ha="center", fontsize=9)

    ax[0].plot(x, rps, label="throughput (req/s)")
    ax0b = ax[0].twinx()
    ax0b.plot(x, err, color="tab:red", alpha=0.7, label="errors (%)")
    ax0b.set_ylabel("errors (%)", color="tab:red")
    ax0b.set_ylim(bottom=0, top=max(5, max(err) * 1.2))
    ax[0].set_ylabel("req/s")
    ax[0].legend(loc="upper left")

    ax[1].plot(x, p50, label="median")
    ax[1].plot(x, p95, label="p95")
    ax[1].set_ylabel("response time (ms)")
    ax[1].legend(loc="upper left")

    ax[2].step(cx, [c["enter_replicas"] for c in cluster], where="post", label="enter-data replicas")
    ax[2].step(cx, [c["enter_desired"] for c in cluster], where="post", linestyle="--", label="enter-data desired")
    ax[2].step(cx, [c["auth_replicas"] for c in cluster], where="post", alpha=0.7, label="auth replicas")
    ax[2].set_ylabel("pods")
    ax[2].yaxis.set_major_locator(MaxNLocator(integer=True))
    ax[2].legend(loc="upper left")

    ax[3].plot(cx, [c["enter_cpu_pct"] for c in cluster], label="enter-data CPU (% of request)")
    ax[3].plot(cx, [c["auth_cpu_pct"] for c in cluster], alpha=0.7, label="auth CPU (% of request)")
    ax[3].axhline(args.target, color="black", linestyle=":", label=f"HPA target {args.target:g}%")
    ax[3].set_ylabel("CPU %")
    ax[3].set_xlabel("minutes since test start")
    ax[3].legend(loc="upper right")

    fig.tight_layout()
    fig.savefig(f"{args.out}.png", dpi=150)

    # --- per-phase table ---
    lines = [
        "| Phase | Avg throughput (req/s) | Median (ms) | p95 (ms) | Errors | Replicas (min-max) | Avg enter-data CPU % | Avg MySQL CPU (m) |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for name, s, e in phases:
        sel = [r for r in reqs if s <= r[0] - t0 < e]
        cl = [c for c in cluster if s <= c["ts"] - t0 < e]
        if not sel:
            continue
        durs = [r[1] for r in sel]
        span = max(1, min(e, max(r[0] for r in sel) - t0 + 1) - s)
        fails = sum(r[2] for r in sel)
        reps = [c["enter_replicas"] for c in cl if not math.isnan(c["enter_replicas"])]
        cpu = [c["enter_cpu_pct"] for c in cl if not math.isnan(c["enter_cpu_pct"])]
        my = [c["mysql_cpu_m"] for c in cl if not math.isnan(c["mysql_cpu_m"])]
        lines.append(
            f"| {name} | {len(sel) / span:.1f} | {pct(durs, 50):.0f} | {pct(durs, 95):.0f} | "
            f"{100 * fails / len(sel):.2f}% ({fails}) | "
            f"{(f'{min(reps):.0f}-{max(reps):.0f}' if reps else 'n/a')} | "
            f"{(f'{sum(cpu) / len(cpu):.0f}' if cpu else 'n/a')} | "
            f"{(f'{sum(my) / len(my):.0f}' if my else 'n/a')} |"
        )
    with open(f"{args.out}-phases.md", "w") as f:
        f.write("\n".join(lines) + "\n")
    print("\n".join(lines))
    print(f"\nWrote {args.out}.png and {args.out}-phases.md")


if __name__ == "__main__":
    main()
