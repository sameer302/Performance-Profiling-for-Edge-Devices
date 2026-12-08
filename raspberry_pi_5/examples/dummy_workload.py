#!/usr/bin/env python3
"""
Dummy workload for testing the profiler without a camera or model, and a
template for the three things measure.py needs from your own inference script:

  1. one CSV row per result with a 'timestamp' column = datetime.now().isoformat()
  2. a new CSV file per run (uses PROFILER_RUN, set by measure.py), never overwriting
  3. the CSV saved when the process receives Ctrl+C (SIGINT) - measure.py stops it that way

It burns CPU for a fixed time per "frame" and logs fps and a fake end-to-end
latency, so cycle time (1/fps) and latency can be compared like in R-TOD.

    python3 dummy_workload.py --work-ms 80 --out-dir logs
"""

import argparse
import csv
import os
import signal
import time
from datetime import datetime


def busy(ms):
    end = time.perf_counter() + ms / 1000
    x = 0
    while time.perf_counter() < end:
        x += 1
    return x


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--work-ms", type=float, default=80, help="CPU time per frame (ms)")
    p.add_argument("--queue", type=int, default=2, help="Pretend frames wait this many cycles in a buffer")
    p.add_argument("--out-dir", default="logs", help="Folder for the CSV (default: ./logs)")
    args = p.parse_args()

    # Turn both Ctrl+C (SIGINT) and SIGTERM into KeyboardInterrupt so the CSV is
    # always saved. Needed explicitly because a process started in the
    # background ('&') of a bash script ignores SIGINT unless it re-enables it.
    signal.signal(signal.SIGINT, signal.default_int_handler)
    signal.signal(signal.SIGTERM, signal.default_int_handler)

    run = os.environ.get("PROFILER_RUN", "manual")
    os.makedirs(args.out_dir, exist_ok=True)
    stamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    path = os.path.join(args.out_dir, f"dummy_run{run}_{stamp}.csv")

    rows = []  # kept in memory, written once at the end (no disk I/O in the loop)
    last = None
    try:
        while True:
            t_capture = time.monotonic()
            busy(args.work_ms)
            t_out = time.monotonic()
            cycle = (t_out - last) if last else None
            last = t_out
            latency_ms = (t_out - t_capture) * 1000 + args.queue * (cycle or 0) * 1000
            rows.append({"timestamp": datetime.now().isoformat(),
                         "fps": round(1 / cycle, 3) if cycle else "",
                         "cycle_time_ms": round(cycle * 1000, 3) if cycle else "",
                         "e2e_latency_ms": round(latency_ms, 3)})
    except KeyboardInterrupt:
        pass  # Ctrl+C / SIGINT from measure.py: fall through and save
    finally:
        with open(path, "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=["timestamp", "fps", "cycle_time_ms", "e2e_latency_ms"])
            w.writeheader()
            w.writerows(rows)
        print(f"Saved {len(rows)} rows to {path}", flush=True)


if __name__ == "__main__":
    main()
