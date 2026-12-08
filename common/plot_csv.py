#!/usr/bin/env python3
"""
Plots chosen columns of any of this project's CSVs (normally merge_runs.py's
merged.csv) against one X column, saved as a PNG.

Default: one panel per Y column, stacked with a shared X axis, so columns with
different units never share a y-axis. --overlay puts all Y columns on one
panel instead (only sensible when they share a unit, e.g. cpu0..cpu3 %).
--shade-phases greys out the warm-up rows using the CSV's 'phase' column.

Usage:
    python3 common/plot_csv.py --csv <run>/merged.csv --x elapsed_s \\
        --y inference_fps inference_e2e_latency_ms cpu1_percent soc_temp_C --shade-phases
"""

import argparse
import os
import sys

import matplotlib
matplotlib.use("Agg")  # headless-safe: always save to a file, never need a display
import matplotlib.pyplot as plt  # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from common.csvtools import load_csv  # noqa: E402
from common.timefmt import parse_ts  # noqa: E402

COLORS = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17"]
SHADED_PHASES = {"warmup": "warm-up (excluded)", "baseline": "baseline", "post": "post", "after": "after"}


def to_plottable(values):
    try:
        return [float(v) if v not in ("", None) else None for v in values]
    except ValueError:
        pass
    try:
        return [parse_ts(v) if v not in ("", None) else None for v in values]
    except ValueError:
        return values


def phase_spans(x_vals, phases):
    """[(start_x, end_x, phase)] for consecutive runs of the same phase."""
    spans, start = [], 0
    for i in range(1, len(phases) + 1):
        if i == len(phases) or phases[i] != phases[start]:
            spans.append((x_vals[start], x_vals[i - 1], phases[start]))
            start = i
    return spans


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--csv", required=True, help="CSV to plot (e.g. merge_runs.py's merged.csv)")
    parser.add_argument("--x", required=True, help="Column for the X axis (e.g. elapsed_s)")
    parser.add_argument("--y", nargs="+", required=True, help="One or more columns to plot")
    parser.add_argument("--overlay", action="store_true", help="All Y columns on one panel (same unit only)")
    parser.add_argument("--shade-phases", action="store_true", help="Shade warm-up/baseline rows using 'phase'")
    parser.add_argument("--out", default=None, help="Output PNG (default: <csv>_plot.png)")
    parser.add_argument("--title", default=None, help="Figure title")
    args = parser.parse_args()

    rows, fields, _ = load_csv(args.csv)
    for col in [args.x] + args.y:
        if col not in fields:
            parser.error(f"Column '{col}' not in {args.csv}. Available: {fields}")
    x_vals = to_plottable([r[args.x] for r in rows])

    n = 1 if args.overlay else len(args.y)
    fig, axes = plt.subplots(n, 1, figsize=(9, 2.2 * n + 1), sharex=True, squeeze=False)
    axes = axes[:, 0]
    for i, col in enumerate(args.y):
        ax = axes[0] if args.overlay else axes[i]
        ax.plot(x_vals, to_plottable([r[col] for r in rows]), color=COLORS[i % len(COLORS)], lw=2, label=col)
        if not args.overlay:
            ax.set_title(col, loc="left", fontsize=10)
    if args.overlay and len(args.y) > 1:
        axes[0].legend(frameon=False, fontsize=8)

    if args.shade_phases and "phase" in fields:
        spans = phase_spans(x_vals, [r["phase"] for r in rows])
        for ax in axes:
            for x0, x1, ph in spans:
                if ph in SHADED_PHASES:
                    ax.axvspan(x0, x1, color="#e6e6e6", lw=0, zorder=0)
        for x0, x1, ph in spans:
            if ph in SHADED_PHASES:
                axes[0].annotate(SHADED_PHASES[ph], xy=(x0, 1.0), xycoords=("data", "axes fraction"),
                                 xytext=(2, -2), textcoords="offset points", va="top", fontsize=8, color="#666666")

    for ax in axes:
        ax.grid(True, color="#e6e6e6", lw=0.6)
        ax.spines[["top", "right"]].set_visible(False)
    axes[-1].set_xlabel(args.x)
    fig.suptitle(args.title or os.path.basename(args.csv), x=0.01, ha="left", fontsize=11)
    if x_vals and x_vals[0] is not None and not isinstance(x_vals[0], (int, float)):
        fig.autofmt_xdate()  # timestamps on the X axis: avoid overlapping labels
    fig.tight_layout()
    out = args.out or args.csv.rsplit(".", 1)[0] + "_plot.png"
    fig.savefig(out, dpi=150)
    print(f"Plot saved: {out} ({len(rows)} rows)")


if __name__ == "__main__":
    main()
