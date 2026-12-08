"""
Shared CSV helpers: reading this project's CSVs (and the user's own CSVs),
finding the timestamp column, and writing CSVs safely during a run.
"""

import csv
import os
import time

from common.timefmt import parse_ts

TIMESTAMP_CANDIDATES = ("timestamp", "Timestamp", "time", "iso_time", "datetime", "ts")


def load_csv(path):
    """Returns (rows, fieldnames, comment_lines). Leading '#' lines are kept
    separately (anchor lines, marker notes)."""
    comments = []
    with open(path, newline="") as f:
        pos = f.tell()
        line = f.readline()
        while line.startswith("#"):
            comments.append(line.rstrip("\n"))
            pos = f.tell()
            line = f.readline()
        f.seek(pos)
        reader = csv.DictReader(f)
        rows = [r for r in reader if r and not str(next(iter(r.values()), "")).startswith("#")]
        return rows, reader.fieldnames or [], comments


def find_timestamp_field(fieldnames, rows=None):
    """Known names first; otherwise the first column whose first value parses
    as an ISO timestamp. Returns None if nothing fits."""
    for name in TIMESTAMP_CANDIDATES:
        if name in fieldnames:
            return name
    if rows:
        for name in fieldnames:
            try:
                parse_ts(rows[0][name])
                return name
            except (ValueError, TypeError, AttributeError):
                continue
    return None


def to_float(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def numeric_columns(rows, fieldnames, exclude=()):
    """Columns where every non-empty value parses as a number."""
    cols = []
    for name in fieldnames:
        if name in exclude:
            continue
        values = [r.get(name) for r in rows if r.get(name) not in (None, "")]
        if values and all(to_float(v) is not None for v in values):
            cols.append(name)
    return cols


def partial_path(final_path):
    stem, ext = os.path.splitext(final_path)
    return f"{stem}.partial{ext or '.csv'}"


class PeriodicCsvWriter:
    """Keeps rows in memory and appends them to '<name>.partial.csv' every
    flush_every_s seconds, then renames it to the final name on close().

    One small write every 30 s keeps the per-sample loop free of disk I/O
    (guideline SS4c) while still leaving data on disk if the device loses
    power mid-run. A run that never reaches close() keeps its .partial.csv."""

    def __init__(self, final_path, fieldnames, header_comments=(), flush_every_s=30.0):
        self.final_path = os.path.abspath(final_path)
        self.partial = partial_path(self.final_path)
        self.fieldnames = list(fieldnames)
        self.flush_every_s = flush_every_s
        self.pending = []
        self.count = 0
        self.last_flush = time.monotonic()
        os.makedirs(os.path.dirname(self.final_path), exist_ok=True)
        with open(self.partial, "w", newline="") as f:
            for line in header_comments:
                f.write(line + "\n")
            csv.DictWriter(f, fieldnames=self.fieldnames, extrasaction="ignore").writeheader()

    def add(self, row):
        self.pending.append(row)
        self.count += 1

    def maybe_flush(self):
        if time.monotonic() - self.last_flush >= self.flush_every_s:
            self.flush()

    def flush(self):
        if self.pending:
            with open(self.partial, "a", newline="") as f:
                csv.DictWriter(f, fieldnames=self.fieldnames, extrasaction="ignore").writerows(self.pending)
            self.pending = []
        self.last_flush = time.monotonic()

    def close(self):
        self.flush()
        os.replace(self.partial, self.final_path)
        return self.final_path
