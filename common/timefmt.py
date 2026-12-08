"""
Shared time helpers. Every CSV in this project uses the same timestamp format,
datetime.now().isoformat(), because that is the only link used to merge CSVs
from different scripts (see Edge_Device_Experiment_Guidelines.md SS4d).
"""

import time
from datetime import datetime


def now_iso():
    return datetime.now().isoformat()


def parse_ts(s):
    """ISO first; the older "%Y-%m-%d %H:%M:%S.%f" format is still accepted so
    runs recorded before 2026-09-12 can be merged."""
    s = s.strip()
    try:
        return datetime.fromisoformat(s)
    except ValueError:
        return datetime.strptime(s, "%Y-%m-%d %H:%M:%S.%f")


def anchor():
    """(wall_clock_start, mono_start, comment_line) recorded once at script start."""
    wall = now_iso()
    mono = time.monotonic()
    return wall, mono, f"# anchor: wall_clock_start={wall} mono_start={mono:.6f}"
