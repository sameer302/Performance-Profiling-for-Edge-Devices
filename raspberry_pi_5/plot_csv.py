"""
Basic plotting script: reads a CSV (in particular merge_runs.py's output, but
works on any of this project's CSVs) and plots chosen columns against each
other. Deliberately minimal - one X column, one or more Y columns, saved to
a PNG. Anything more specific (phase-colored plots, multi-panel layouts,
per-source breakdowns, etc.) is a separate, customized script, not this one.
"""

import argparse
import csv
from datetime import datetime

import matplotlib
matplotlib.use("Agg")  # headless-safe: always save to a file, never need a display
import matplotlib.pyplot as plt


def parse_timestamp(s):
    """Same dual-format handling as merge_runs.py (see Edge_Device_Experiment_Guidelines.md SS4d)."""
    try:
        return datetime.fromisoformat(s)
    except ValueError:
        return datetime.strptime(s, "%Y-%m-%d %H:%M:%S.%f")


def load_csv(path):
    """Skips any number of leading '#' comment lines (merge_runs.py's output
    can have several - one per source's anchor, plus a markers line)."""
    with open(path, newline="") as f:
        pos = f.tell()
        line = f.readline()
        while line.startswith("#"):
            pos = f.tell()
            line = f.readline()
        f.seek(pos)
        reader = csv.DictReader(f)
        return list(reader), reader.fieldnames


def to_plottable(values):
    """Converts a column's raw string values to something matplotlib can plot:
    floats if possible, else timestamps, else left as strings (categorical)."""
    try:
        return [float(v) if v not in ("", None) else None for v in values]
    except ValueError:
        pass
    try:
        return [parse_timestamp(v) if v not in ("", None) else None for v in values]
    except ValueError:
        return values


def main():
    parser = argparse.ArgumentParser(description="Plot chosen columns from a CSV against each other")
    parser.add_argument("--csv", type=str, required=True, help="Path to the CSV to plot (e.g. merge_runs.py's merged.csv)")
    parser.add_argument("--x", type=str, required=True, help="Column name for the X axis")
    parser.add_argument("--y", type=str, nargs="+", required=True, help="One or more column names for the Y axis")
    parser.add_argument("--out", type=str, default=None, help="Output PNG path (default: <csv>_plot.png next to the input)")
    parser.add_argument("--title", type=str, default=None, help="Plot title (default: derived from the column names)")
    args = parser.parse_args()

    rows, fieldnames = load_csv(args.csv)

    for col in [args.x] + args.y:
        if col not in fieldnames:
            parser.error(f"Column '{col}' not found in {args.csv}. Available columns: {fieldnames}")

    x_vals = to_plottable([r[args.x] for r in rows])

    fig, ax = plt.subplots(figsize=(10, 5))
    for y_col in args.y:
        y_vals = to_plottable([r[y_col] for r in rows])
        ax.plot(x_vals, y_vals, marker=".", markersize=3, label=y_col)

    ax.set_xlabel(args.x)
    ax.set_ylabel(", ".join(args.y))
    ax.set_title(args.title or f"{', '.join(args.y)} vs {args.x}")
    if len(args.y) > 1:
        ax.legend()
    ax.grid(True, alpha=0.3)
    fig.autofmt_xdate()  # harmless no-op if x isn't datetime, fixes label overlap if it is
    fig.tight_layout()

    out_path = args.out or args.csv.rsplit(".", 1)[0] + "_plot.png"
    fig.savefig(out_path, dpi=150)
    print(f"Plot saved: {out_path} ({len(rows)} rows)")


if __name__ == "__main__":
    main()
