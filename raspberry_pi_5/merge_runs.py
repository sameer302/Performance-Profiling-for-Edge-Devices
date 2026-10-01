"""
Merges CSVs from one experiment run (see Edge_Device_Experiment_Guidelines.md
SS7) into a single wide CSV, joined by nearest timestamp - not exact match,
since each monitoring script samples independently (platform_monitor.py on
its own --interval clock, power_monitor.py event-driven from BLE
notifications, etc.) and isn't synchronized to fire at the same instants.

One source (--base) supplies the reference timeline; every other selected
CSV is joined onto it. A source's own columns are carried through with a
"<name>_" prefix (except its timestamp, replaced by a "<name>_time_diff_s"
column recording how far the match actually was - visible join quality,
not an assumption). A "phase" column (baseline/workload/post) is derived
from the run directory's workload_start_marker.txt / workload_end_marker.txt.

Usage:
    python3 merge_runs.py --run-dir runs/my_run
        (auto-discovers every *.csv directly inside the run directory)
    python3 merge_runs.py --run-dir runs/my_run --csvs runs/my_run/platform.csv runs/my_run/power.csv external/model_metrics.csv
        (merges exactly these CSVs, given as full paths - they don't have to
        live inside --run-dir at all, e.g. an ML workload's own CSV saved
        somewhere else entirely; --run-dir is still used for marker-file
        lookup and as the default output location)
"""

import argparse
import csv
import glob
import os
from datetime import datetime


def parse_timestamp(s):
    """Handles both the current ISO format and the older strftime format some
    pre-2026-09-12 power_monitor.py runs used (see SS4d) - kept for backward
    compatibility with existing run data rather than treated as an error."""
    try:
        return datetime.fromisoformat(s)
    except ValueError:
        return datetime.strptime(s, "%Y-%m-%d %H:%M:%S.%f")


def load_csv(path):
    """Returns (rows, fieldnames, anchor_line_or_None), skipping a leading
    '# anchor: ...' comment line if present."""
    with open(path, newline="") as f:
        pos = f.tell()
        first_line = f.readline()
        anchor = None
        if first_line.startswith("#"):
            anchor = first_line.strip()
        else:
            f.seek(pos)
        reader = csv.DictReader(f)
        return list(reader), reader.fieldnames, anchor


def find_timestamp_field(fieldnames):
    for candidate in ("timestamp", "Timestamp"):
        if candidate in fieldnames:
            return candidate
    raise ValueError(f"No recognized timestamp column in {fieldnames}")


def load_marker(path):
    if not os.path.exists(path):
        return None
    with open(path) as f:
        return parse_timestamp(f.read().strip())


def classify_phase(ts, start_marker, end_marker):
    if start_marker and end_marker:
        if ts < start_marker:
            return "baseline"
        elif ts > end_marker:
            return "post"
        else:
            return "workload"
    elif end_marker and not start_marker:
        return "before_end_marker" if ts <= end_marker else "post"
    elif start_marker and not end_marker:
        return "baseline" if ts < start_marker else "after_start_marker"
    else:
        return "unknown"


def nearest_match_all(base_ts_list, other_rows, other_ts_field, tolerance_s):
    """For each timestamp in base_ts_list (sorted), find the nearest row in
    other_rows (also sorted by its own timestamp) within tolerance_s. Two-pointer,
    O(n+m): both lists are walked forward only, never rescanned from the start."""
    other_ts = [parse_timestamp(r[other_ts_field]) for r in other_rows]
    j = 0
    results = []
    for t in base_ts_list:
        while j + 1 < len(other_ts) and abs((other_ts[j + 1] - t).total_seconds()) <= abs((other_ts[j] - t).total_seconds()):
            j += 1
        if other_ts:
            diff = abs((other_ts[j] - t).total_seconds())
            results.append((other_rows[j], diff) if diff <= tolerance_s else (None, None))
        else:
            results.append((None, None))
    return results


def merge_run(run_dir, csv_paths=None, base_name="platform", tolerance_s=1.0, out_path=None):
    """csv_paths: full paths to the CSVs to merge, located anywhere (not just
    inside run_dir - e.g. an ML workload's own CSV, saved wherever its own
    script put it). run_dir is still used for marker-file lookup and as the
    default output location. If csv_paths is omitted, falls back to every
    *.csv found directly in run_dir."""
    out_path = out_path or os.path.join(run_dir, "merged.csv")

    if not csv_paths:
        csv_paths = [p for p in glob.glob(os.path.join(run_dir, "*.csv"))
                     if os.path.abspath(p) != os.path.abspath(out_path)]

    sources = {}
    for path in csv_paths:
        name = os.path.splitext(os.path.basename(path))[0]
        rows, fieldnames, anchor = load_csv(path)
        ts_field = find_timestamp_field(fieldnames)
        sources[name] = {"rows": rows, "fieldnames": fieldnames, "ts_field": ts_field, "anchor": anchor}
        print(f"Loaded '{name}': {len(rows)} rows from {path}" + (f"  ({anchor})" if anchor else ""))

    if base_name not in sources:
        raise ValueError(f"--base '{base_name}' not found among selected CSVs: {list(sources)}")

    base = sources.pop(base_name)
    base_ts_list = [parse_timestamp(r[base["ts_field"]]) for r in base["rows"]]

    start_marker = load_marker(os.path.join(run_dir, "workload_start_marker.txt"))
    end_marker = load_marker(os.path.join(run_dir, "workload_end_marker.txt"))
    print(f"Markers: start={start_marker}  end={end_marker}")

    matches = {}
    for name, src in sources.items():
        matches[name] = nearest_match_all(base_ts_list, src["rows"], src["ts_field"], tolerance_s)
        matched_count = sum(1 for m, _ in matches[name] if m is not None)
        print(f"'{name}' matched {matched_count}/{len(base_ts_list)} base rows within {tolerance_s}s")

    fieldnames = list(base["fieldnames"]) + ["phase"]
    for name, src in sources.items():
        for f in src["fieldnames"]:
            if f != src["ts_field"]:
                fieldnames.append(f"{name}_{f}")
        fieldnames.append(f"{name}_time_diff_s")

    with open(out_path, "w", newline="") as f:
        for name, src in sources.items():
            if src["anchor"]:
                f.write(f"# {name}: {src['anchor']}\n")
        if base["anchor"]:
            f.write(f"# {base_name}: {base['anchor']}\n")
        f.write(f"# markers: start={start_marker} end={end_marker}\n")

        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for i, base_row in enumerate(base["rows"]):
            row = dict(base_row)
            row["phase"] = classify_phase(base_ts_list[i], start_marker, end_marker)
            for name, src in sources.items():
                matched_row, diff = matches[name][i]
                for field in src["fieldnames"]:
                    if field == src["ts_field"]:
                        continue
                    row[f"{name}_{field}"] = matched_row[field] if matched_row else ""
                row[f"{name}_time_diff_s"] = round(diff, 3) if diff is not None else ""
            writer.writerow(row)

    print(f"Merged CSV saved: {out_path} ({len(base['rows'])} rows)")
    return out_path


def main():
    parser = argparse.ArgumentParser(description="Merge one run's profiling-script CSVs by nearest timestamp")
    parser.add_argument("--run-dir", type=str, required=True,
                         help="Directory to look for marker files in, and to save merged.csv into by default")
    parser.add_argument("--csvs", type=str, nargs="+", default=None,
                         help="Full paths to the CSVs to merge - can live anywhere, not just inside --run-dir "
                              "(e.g. an ML workload's own CSV saved elsewhere). "
                              "Default: every *.csv found directly in --run-dir.")
    parser.add_argument("--base", type=str, default="platform", help="Name (filename stem) of the CSV to use as the reference timeline (default: platform)")
    parser.add_argument("--tolerance", type=float, default=1.0, help="Max seconds apart for a match to count (default: 1.0)")
    parser.add_argument("--out", type=str, default=None, help="Output CSV path (default: <run-dir>/merged.csv)")
    args = parser.parse_args()

    merge_run(args.run_dir, args.csvs, args.base, args.tolerance, args.out)


if __name__ == "__main__":
    main()
