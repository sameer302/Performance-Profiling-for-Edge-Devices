#!/usr/bin/env python3
"""
Summary table for a whole session: idle baseline, every run, and mean ± SD
across the complete runs.

Only the measurement window of each run is used (warm-up removed, using
markers.json). Runs that stopped early (Ctrl+C, workload exit, power loss)
are shown with '*' and left out of mean ± SD.

Your own CSVs (e.g. inference FPS and latency) can be added: give all of them,
in any order. Each row is assigned to a run by its ISO timestamp, so one CSV
per run and one CSV appended across runs both work. For every numeric column
the table shows mean, SD and 99th percentile per run.

If the session used the external power meter, each run's power.csv (and the
baseline's) is added automatically: mean, SD and max power, mean current,
lowest supply voltage and energy over the measurement window.

Usage:
    python3 common/summarize_session.py --session raspberry_pi_5/results/<session>
    python3 common/summarize_session.py --session <dir> --csvs /home/pi/app/logs/infer_*.csv
"""

import argparse
import csv
import math
import os
import statistics
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from common.csvtools import find_timestamp_field, load_csv, numeric_columns, to_float  # noqa: E402
from common.session import (STATUS_COMPLETE, load_markers, platform_csv, power_csv,  # noqa: E402
                            read_json, run_dirs, run_status)
from common.timefmt import parse_ts  # noqa: E402


def p99(values):
    if not values:
        return None
    s = sorted(values)
    idx = max(0, math.ceil(0.99 * len(s)) - 1)
    return s[idx]


def mean(values):
    return statistics.fmean(values) if values else None


def sd(values):
    return statistics.stdev(values) if len(values) > 1 else None


def platform_stats(path, window=None):
    """{metric label: value} for the platform CSV, optionally limited to (start, end)."""
    rows, fields, _ = load_csv(path)
    if window:
        start, end = window
        rows = [r for r in rows if start <= parse_ts(r["timestamp"]) <= end]
    col = lambda name: [v for v in (to_float(r.get(name)) for r in rows) if v is not None]  # noqa: E731
    out = {}
    cores = sorted(f for f in fields if f.startswith("cpu") and f.endswith("_percent"))
    for c in cores:
        out[f"CPU {c[3:-8]} (%)"] = mean(col(c))
    for name, label in (("process_cpu_percent", "Workload CPU, all cores (%)"),
                        ("process_memory_rss_MB", "Workload RAM (MB)"),
                        ("process_num_threads", "Workload threads"),
                        ("profiler_cpu_percent", "Profiler CPU (%)"),
                        ("cpu_freq_MHz", "CPU clock (MHz)"),
                        ("memory_percent", "RAM used (%)")):
        if name in fields:
            out[label] = mean(col(name))
    if "soc_temp_C" in fields:
        temps = col("soc_temp_C")
        out["SoC temp mean (°C)"] = mean(temps)
        out["SoC temp max (°C)"] = max(temps) if temps else None
    if "throttled_flags_hex" in fields:
        flags = {r.get("throttled_flags_hex") for r in rows} - {"", None, "0x0"}
        out["Throttling"] = ",".join(sorted(flags)) if flags else "none"
    out["Samples"] = len(rows)
    return out


def power_stats(path, window=None):
    """External power meter (power.csv), optionally limited to (start, end). Energy is mean power
    x window length, so short Bluetooth gaps do not bias it."""
    rows, _, _ = load_csv(path)
    times = []
    for r in rows:
        try:
            times.append(parse_ts(r["timestamp"]))
        except (KeyError, ValueError, TypeError, AttributeError):
            times.append(None)
    if window:
        start, end = window
        rows = [r for r, t in zip(rows, times) if t is not None and start <= t <= end]
    col = lambda name: [v for v in (to_float(r.get(name)) for r in rows) if v is not None]  # noqa: E731
    power_w = [v / 1000 for v in col("power_mW")]
    volts = [v / 1000 for v in col("voltage_mV")]
    out = {"Power mean (W)": mean(power_w), "Power SD (W)": sd(power_w), "Power max (W)": max(power_w, default=None),
           "Current mean (mA)": mean(col("current_mA")), "Supply voltage min (V)": min(volts, default=None)}
    if window and power_w:
        out["Energy in window (J)"] = mean(power_w) * (window[1] - window[0]).total_seconds()
    out["Power readings"] = len(rows)
    return out


def load_user_csvs(paths):
    """All rows from all given CSVs, as (timestamp, row), plus numeric columns."""
    rows, numeric = [], []
    for path in paths:
        r, fields, _ = load_csv(path)
        ts = find_timestamp_field(fields, r)
        if ts is None:
            print(f"  Skipped {path}: no ISO timestamp column.")
            continue
        for col in numeric_columns(r, fields, exclude=(ts,)):
            if col not in numeric:
                numeric.append(col)
        for row in r:
            try:
                rows.append((parse_ts(row[ts]), row))
            except (ValueError, TypeError, AttributeError):
                continue
        print(f"  Loaded {path} ({len(r)} rows)")
    return rows, numeric


def user_stats(rows, numeric, window):
    start, end = window
    inside = [r for t, r in rows if start <= t <= end]
    out = {}
    for col in numeric:
        vals = [v for v in (to_float(r.get(col)) for r in inside) if v is not None]
        out[f"{col} mean"] = mean(vals)
        out[f"{col} SD"] = sd(vals)
        out[f"{col} p99"] = p99(vals)
    out["Your CSV rows"] = len(inside)
    return out


def fmt(v):
    if v is None:
        return "-"
    if isinstance(v, str):
        return v
    if isinstance(v, int) or float(v).is_integer() and abs(v) >= 100:
        return f"{v:.0f}"
    return f"{v:.2f}" if abs(v) < 100 else f"{v:.1f}"


def ask_paths():
    print("Your own CSVs for this session (e.g. inference logs), one path per line, empty line to finish:")
    paths = []
    while True:
        try:
            raw = input("> ").strip()
        except EOFError:
            break
        if not raw:
            break
        p = os.path.abspath(os.path.expanduser(raw))
        if os.path.isfile(p):
            paths.append(p)
        else:
            print(f"  Not found: {p}")
    return paths


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--session", required=True, help="Session folder created by setup.py")
    parser.add_argument("--csvs", nargs="*", default=None,
                        help="Your own CSVs (any order). If omitted you are asked; give none to skip.")
    parser.add_argument("--out", default=None, help="Output CSV (default: <session>/session_summary.csv)")
    args = parser.parse_args()

    session_dir = os.path.abspath(args.session)
    session = read_json(os.path.join(session_dir, "session.json"))
    if not session:
        parser.error(f"No session.json in {session_dir}")
    runs = run_dirs(session_dir)
    if not runs:
        parser.error("This session has no runs yet. Run measure.py first.")

    paths = args.csvs if args.csvs is not None else ask_paths()
    user_rows, numeric = load_user_csvs(paths) if paths else ([], [])

    columns = []   # (header, {label: value}, status)
    base = platform_csv(os.path.join(session_dir, "baseline"))
    if base:
        stats = platform_stats(base)
        base_power = power_csv(os.path.join(session_dir, "baseline"))
        if base_power:
            stats.update(power_stats(base_power))
        columns.append(("idle", stats, "baseline"))
    for run in runs:
        name = os.path.basename(run)
        status, reason = run_status(run)
        markers = load_markers(run)
        path = platform_csv(run)
        if not path or "measurement_start" not in markers:
            columns.append((name + "*", {}, status))
            continue
        end = markers.get("measurement_end") or parse_ts(load_csv(path)[0][-1]["timestamp"])
        window = (markers["measurement_start"], end)
        stats = platform_stats(path, window)
        if power_csv(run):
            stats.update(power_stats(power_csv(run), window))
        if user_rows:
            stats.update(user_stats(user_rows, numeric, window))
        columns.append((name + ("" if status == STATUS_COMPLETE else "*"), stats, status))

    labels = []
    for _, stats, _ in columns:
        for k in stats:
            if k not in labels:
                labels.append(k)
    user_labels = [l for l in labels if any(l.startswith(c + " ") for c in numeric)]
    counts = [l for l in ("Samples", "Power readings", "Your CSV rows") if l in labels]
    order = user_labels + [l for l in labels if l not in user_labels and l not in counts] + counts

    complete = [stats for h, stats, st in columns if st == STATUS_COMPLETE]
    header = ["metric"] + [h for h, _, _ in columns] + [f"mean ± SD ({len(complete)} complete)"]
    table = []
    for label in order:
        row = [label] + [fmt(stats.get(label)) for _, stats, _ in columns]
        vals = [s.get(label) for s in complete if isinstance(s.get(label), (int, float))]
        if vals:
            m, d = mean(vals), sd(vals)
            row.append(f"{fmt(m)} ± {fmt(d)}" if d is not None else fmt(m))
        else:
            row.append("-")
        table.append(row)

    widths = [max(len(str(r[i])) for r in [header] + table) for i in range(len(header))]
    print("\nMeasurement window only (warm-up removed).")
    print("  ".join(h.ljust(w) if i == 0 else h.rjust(w) for i, (h, w) in enumerate(zip(header, widths))))
    for r in table:
        print("  ".join(str(c).ljust(w) if i == 0 else str(c).rjust(w) for i, (c, w) in enumerate(zip(r, widths))))
    for run in runs:
        status, reason = run_status(run)
        if status != STATUS_COMPLETE:
            print(f"* {os.path.basename(run)}: stopped early ({reason}); shown, not in mean ± SD")

    out = args.out or os.path.join(session_dir, "session_summary.csv")
    with open(out, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(table)
    print(f"Saved: {out}")


if __name__ == "__main__":
    main()
