"""
Shared session helpers: the folder layout written by <device>/setup.py and
<device>/measure.py, and read by merge_runs.py and summarize_session.py.

<session>/
    session.json            answers and check results from setup.py
    baseline/platform.csv   idle baseline (setup.py)
    baseline/power.csv      external power meter during the baseline (only if the session uses it)
    run_01/
        platform.csv        (platform.partial.csv if the run never finished, e.g. power loss)
        power.csv, power.log  external power meter (only if the session uses it)
        markers.json        run_start, measurement_start, measurement_end (ISO timestamps)
        run_meta.json       status, reason, exit code, temperatures, core affinity
        workload.log        stdout/stderr of the workload
    run_02/ ...
"""

import glob
import json
import os

from common.timefmt import parse_ts

STATUS_COMPLETE = "complete"
STATUS_STOPPED_EARLY = "stopped_early"
STATUS_RUNNING = "running"  # only left on disk if the run was interrupted (e.g. power cut)


def read_json(path, default=None):
    if not os.path.exists(path):
        return default
    with open(path) as f:
        return json.load(f)


def write_json(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(data, f, indent=2)
    os.replace(tmp, path)


def run_dirs(session_dir):
    return sorted(d for d in glob.glob(os.path.join(session_dir, "run_*")) if os.path.isdir(d))


def _csv_or_partial(folder, stem):
    for name in (f"{stem}.csv", f"{stem}.partial.csv"):
        p = os.path.join(folder, name)
        if os.path.exists(p):
            return p
    return None


def platform_csv(run_or_baseline_dir):
    """platform.csv, or the .partial.csv left behind by an interrupted run."""
    return _csv_or_partial(run_or_baseline_dir, "platform")


def power_csv(run_or_baseline_dir):
    """power.csv from the external power meter (or its .partial.csv), None if not recorded."""
    return _csv_or_partial(run_or_baseline_dir, "power")


def load_markers(run_dir):
    raw = read_json(os.path.join(run_dir, "markers.json"), {}) or {}
    return {k: parse_ts(v) for k, v in raw.items() if v}


def run_status(run_dir):
    """(status, reason). A run whose meta still says 'running' was cut off
    without finishing (e.g. power loss) and is reported as stopped early."""
    meta = read_json(os.path.join(run_dir, "run_meta.json"), {}) or {}
    status = meta.get("status", STATUS_RUNNING)
    if status == STATUS_RUNNING:
        return STATUS_STOPPED_EARLY, "interrupted (run never finished, e.g. power loss)"
    return status, meta.get("reason", "")


def phase_for(ts, markers):
    start = markers.get("measurement_start")
    end = markers.get("measurement_end")
    if start is None or ts < start:
        return "warmup"
    if end is None or ts <= end:
        return "measurement"
    return "after"
