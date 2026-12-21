#!/usr/bin/env python3
"""
Merges the CSVs of one run into a single wide CSV on the platform CSV's
timeline (one row per sampling interval, normally 1 s).

The only link between CSVs is the ISO timestamp column
(datetime.now().isoformat()), so any CSV can be merged: your inference
script's own CSV, an accelerator monitor, the power rig.

How another CSV is joined onto each platform row (time t_i, previous row t_{i-1}):
  - its rows with t_{i-1} < timestamp <= t_i are averaged (numeric columns;
    text columns keep the last value) and counted in '<name>_n'. A per-frame
    CSV (e.g. 9 frames/s) becomes a 1-s mean.
  - if none fall in that interval, the nearest row within --tolerance is used
    (for CSVs that are slower than the platform CSV).
Columns are prefixed with the CSV's name: 'inference_fps', 'inference_n'.
The run's power.csv (external power meter, if recorded) is always added, as
'power_current_mA', 'power_voltage_mV', 'power_power_mW'; you are only asked for your own CSVs.

A 'phase' column is added:
  - runs from measure.py (markers.json): warmup / measurement / after
  - older runs from run_experiment.py (workload_*_marker.txt): baseline / workload / post

Usage:
    python3 common/merge_runs.py --run raspberry_pi_5/results/<session>/run_01
        (asks for the paths of the other CSVs)
    python3 common/merge_runs.py --run <run_dir> --csvs inference=/home/pi/app/infer_run1.csv
"""

import argparse
import csv
import glob
import os
import sys
from datetime import timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from common.csvtools import find_timestamp_field, load_csv, to_float  # noqa: E402
from common.session import load_markers, phase_for, platform_csv, power_csv  # noqa: E402
from common.timefmt import parse_ts  # noqa: E402


def load_legacy_marker(path):
    if not os.path.exists(path):
        return None
    with open(path) as f:
        return parse_ts(f.read().strip())


def legacy_phase(ts, start, end):
    if start and end:
        return "baseline" if ts < start else ("post" if ts > end else "workload")
    if start:
        return "baseline" if ts < start else "after_start_marker"
    if end:
        return "before_end_marker" if ts <= end else "post"
    return "unknown"


def safe_name(text):
    out = "".join(c if c.isalnum() else "_" for c in text).strip("_")
    return out or "source"


def parse_source_arg(text):
    """'name=path' or just 'path' (name = file stem)."""
    if "=" in text and not os.path.exists(text):
        name, path = text.split("=", 1)
        return safe_name(name), os.path.abspath(os.path.expanduser(path))
    path = os.path.abspath(os.path.expanduser(text))
    return safe_name(os.path.splitext(os.path.basename(path))[0]), path


def ask_sources():
    print("Other CSVs to merge (e.g. your inference CSV). One path per line, empty line to finish:")
    sources = []
    while True:
        try:
            raw = input("> ").strip()
        except EOFError:
            break
        if not raw:
            break
        name, path = parse_source_arg(raw)
        if not os.path.isfile(path):
            print(f"  Not found: {path}")
            continue
        given = input(f"  Short name for its columns [{name}]: > ").strip()
        sources.append((safe_name(given) if given else name, path))
    return sources


def load_source(name, path):
    rows, fields, comments = load_csv(path)
    ts_field = find_timestamp_field(fields, rows)
    if ts_field is None:
        raise SystemExit(f"'{path}' has no ISO timestamp column (looked for {fields}). "
                         "Add one with datetime.now().isoformat().")
    parsed = []
    for r in rows:
        try:
            parsed.append((parse_ts(r[ts_field]), r))
        except (ValueError, TypeError, AttributeError):
            continue
    parsed.sort(key=lambda x: x[0])
    data_fields = [f for f in fields if f != ts_field]
    return {"name": name, "path": path, "rows": parsed, "fields": data_fields, "comments": comments}


def join_onto(base_times, src, tolerance_s):
    """One merged dict per base row (see module docstring)."""
    rows = src["rows"]
    times = [t for t, _ in rows]
    out = []
    j = 0
    step = (base_times[1] - base_times[0]) if len(base_times) > 1 else timedelta(seconds=1)
    for i, t in enumerate(base_times):
        lo = base_times[i - 1] if i > 0 else t - step
        while j < len(rows) and times[j] <= lo:
            j += 1
        k = j
        bucket = []
        while k < len(rows) and times[k] <= t:
            bucket.append(rows[k][1])
            k += 1
        merged = {}
        if bucket:
            for f in src["fields"]:
                nums = [to_float(r.get(f)) for r in bucket]
                nums = [v for v in nums if v is not None]
                merged[f] = round(sum(nums) / len(nums), 4) if nums else bucket[-1].get(f, "")
            merged["n"] = len(bucket)
        else:
            best = None
            for idx in (j - 1, j):
                if 0 <= idx < len(rows):
                    d = abs((times[idx] - t).total_seconds())
                    if d <= tolerance_s and (best is None or d < best[0]):
                        best = (d, rows[idx][1])
            if best:
                merged = {f: best[1].get(f, "") for f in src["fields"]}
                merged["n"] = 0
        out.append(merged)
    return out


def merge_run(run_dir, sources, base_path, tolerance_s, out_path):
    base_rows, base_fields, base_comments = load_csv(base_path)
    ts_field = find_timestamp_field(base_fields, base_rows)
    base_times = [parse_ts(r[ts_field]) for r in base_rows]
    print(f"Base: {base_path} ({len(base_rows)} rows)")

    markers = load_markers(run_dir)
    if markers:
        phase = lambda t: phase_for(t, markers)  # noqa: E731
        print("Phases from markers.json: warmup / measurement / after")
    else:
        start = load_legacy_marker(os.path.join(run_dir, "workload_start_marker.txt"))
        end = load_legacy_marker(os.path.join(run_dir, "workload_end_marker.txt"))
        phase = lambda t: legacy_phase(t, start, end)  # noqa: E731
        print(f"Phases from marker files: start={start} end={end}")

    loaded = [load_source(n, p) for n, p in sources]
    joined = {}
    for src in loaded:
        joined[src["name"]] = join_onto(base_times, src, tolerance_s)
        in_window = sum(m.get("n", 0) for m in joined[src["name"]])
        filled = sum(1 for m in joined[src["name"]] if m)
        print(f"  {src['name']}: {len(src['rows'])} rows in file, {in_window} inside this run's window, "
              f"{filled}/{len(base_rows)} platform rows filled")
        if filled == 0:
            print("    (no overlap in time - is this the CSV from this run?)")

    fields = list(base_fields) + ["phase"]
    for src in loaded:
        fields += [f"{src['name']}_{f}" for f in src["fields"]] + [f"{src['name']}_n"]

    with open(out_path, "w", newline="") as f:
        for line in base_comments:
            f.write(line.replace("# ", "# platform: ", 1) + "\n")
        for src in loaded:
            f.write(f"# {src['name']}: {src['path']}\n")
        if markers:
            f.write("# markers: " + " ".join(f"{k}={v.isoformat()}" for k, v in markers.items()) + "\n")
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        for i, r in enumerate(base_rows):
            row = dict(r)
            row["phase"] = phase(base_times[i])
            for src in loaded:
                for k, v in joined[src["name"]][i].items():
                    row[f"{src['name']}_{k}"] = v
            w.writerow(row)
    print(f"Saved: {out_path} ({len(base_rows)} rows)")
    return out_path


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--run", "--run-dir", dest="run", required=True,
                        help="Run folder (e.g. results/<session>/run_01, or an older runs/<name> folder)")
    parser.add_argument("--csvs", nargs="+", default=None,
                        help="Other CSVs to merge, as path or name=path. If omitted you are asked "
                             "(older run folders: every other *.csv in the folder)")
    parser.add_argument("--base", default=None,
                        help="Base CSV path (default: the run's platform.csv)")
    parser.add_argument("--tolerance", type=float, default=1.0,
                        help="Max seconds for the nearest-row fallback (default: 1.0)")
    parser.add_argument("--out", default=None, help="Output path (default: <run>/merged.csv)")
    args = parser.parse_args()

    run_dir = os.path.abspath(args.run)
    out_path = args.out or os.path.join(run_dir, "merged.csv")
    base = os.path.abspath(args.base) if args.base else platform_csv(run_dir)
    if not base:
        parser.error(f"No platform.csv in {run_dir}; give --base")

    if args.csvs:
        sources = [parse_source_arg(c) for c in args.csvs]
    elif os.path.exists(os.path.join(run_dir, "markers.json")):
        sources = ask_sources()
    else:
        skip = {os.path.abspath(base), os.path.abspath(out_path), os.path.abspath(power_csv(run_dir) or "")}
        sources = [parse_source_arg(p) for p in sorted(glob.glob(os.path.join(run_dir, "*.csv")))
                   if os.path.abspath(p) not in skip]
    sources = [(n, p) for n, p in sources if os.path.abspath(p) != os.path.abspath(base)]
    power = power_csv(run_dir)
    if power and os.path.abspath(power) not in {os.path.abspath(p) for _, p in sources}:
        sources.insert(0, ("power", power))       # external power meter: always merged when present
        print(f"Power meter CSV found: {os.path.relpath(power)} (columns power_*)")
    merge_run(run_dir, sources, base, args.tolerance, out_path)


if __name__ == "__main__":
    main()
