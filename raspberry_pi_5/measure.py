#!/usr/bin/env python3
"""
Stage 2 - measurement runs for a session created by setup.py.

For each repetition it:
  1. waits until the SoC is at or below the start-temperature limit,
  2. starts your workload (the .py / .sh / executable recorded in session.json),
     from its own folder, with PROFILER_RUN / PROFILER_SESSION / PROFILER_RUN_DIR set,
  3. records platform metrics every interval while the workload runs:
     warm-up first (marked, kept in the CSV, excluded from statistics),
     then the measurement window,
  4. stops the workload with SIGINT (like Ctrl+C) when the time is up,
  5. writes run_XX/platform.csv, markers.json, run_meta.json, workload.log.
If the session uses the external power meter (chosen in setup.py), the power
logger runs next to each run as its own process: run_XX/power.csv, power.log.

The profiler pins only itself to the core chosen in setup.py. How your
workload uses the cores is up to your own script (see GUIDE.md).

A run ends early, and is kept and marked "stopped_early", if you press
Ctrl+C here, if the workload exits by itself, or (seen later by
summarize_session.py) if the device lost power before the run finished.

Usage:  python3 raspberry_pi_5/measure.py --session raspberry_pi_5/results/<session>
"""

import argparse
import os
import signal
import subprocess
import sys
import time

import psutil

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

from common.csvtools import PeriodicCsvWriter  # noqa: E402
from common.session import (STATUS_COMPLETE, STATUS_RUNNING, STATUS_STOPPED_EARLY,  # noqa: E402
                            read_json, run_dirs, write_json)
from common.timefmt import anchor, now_iso  # noqa: E402
from common.ui import ask_yes_no, heading, print, progress  # noqa: E402,A004
import platform_monitor as pm  # noqa: E402
import power_capture  # noqa: E402

# Ctrl+C while a workload is running only asks the loop to stop (so the run is
# closed properly and its data kept). At any other time it raises
# KeyboardInterrupt as usual (cool-down wait, questions).
_state = {"workload_running": False, "stop_requested": False}

# Cores this process could use before pinning itself. A child process inherits
# its parent's core set, so the workload is started with this full set again:
# its pinning is left entirely to the user's own script.
_ORIGINAL_CORES = set(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else None


def _restore_cores():
    if _ORIGINAL_CORES:
        os.sched_setaffinity(0, _ORIGINAL_CORES)


def _on_sigint(signum, frame):
    if _state["workload_running"]:
        _state["stop_requested"] = True
    else:
        raise KeyboardInterrupt


def build_command(w):
    if w["type"] == "python":
        return [w["interpreter"], w["path"]] + w["args"]
    if w["type"] == "bash":
        return ["bash", w["path"]] + w["args"]
    return [w["path"]] + w["args"]


def affinity_snapshot(root_pid):
    """Allowed cores of the workload and every process it started."""
    out = []
    try:
        root = psutil.Process(root_pid)
        for p in [root] + root.children(recursive=True):
            try:
                out.append({"pid": p.pid, "name": p.name(), "cores": p.cpu_affinity()})
            except psutil.Error:
                continue
    except psutil.Error:
        pass
    return out


def stop_workload(proc, grace_s):
    """SIGINT to the workload's whole process group, then SIGTERM, then SIGKILL."""
    if proc.poll() is not None:
        return proc.returncode, "already exited"
    for sig, wait_s, label in ((signal.SIGINT, grace_s, "SIGINT"), (signal.SIGTERM, 5, "SIGTERM"),
                               (signal.SIGKILL, 5, "SIGKILL")):
        try:
            os.killpg(proc.pid, sig)
        except ProcessLookupError:
            break
        try:
            proc.wait(timeout=wait_s)
            return proc.returncode, label
        except subprocess.TimeoutExpired:
            print(f"  Workload did not exit within {wait_s} s of {label}.")
    return proc.poll(), "SIGKILL"


def tail(path, n=10):
    try:
        with open(path, errors="replace") as f:
            return f.readlines()[-n:]
    except OSError:
        return []


def run_once(i, n_runs, session, session_dir):
    m = session["measurement"]
    w = session["workload"]
    run_dir = os.path.join(session_dir, f"run_{i:02d}")
    os.makedirs(run_dir)
    rel = os.path.relpath(run_dir, os.path.dirname(HERE))

    heading(f"=== Run {i} of {n_runs} ===")
    while True:
        try:
            start_temp, waited = pm.wait_for_start_temperature(m["temp_limit_c"])
            break
        except KeyboardInterrupt:
            print("")
            if ask_yes_no("  Stop the whole session?", False):
                os.rmdir(run_dir)
                return None
    _state["stop_requested"] = False

    cmd = build_command(w)
    env = dict(os.environ, PROFILER_RUN=str(i), PROFILER_SESSION=session_dir, PROFILER_RUN_DIR=run_dir)
    meta = {"run": i, "status": STATUS_RUNNING, "command": cmd, "cwd": w["cwd"],
            "planned": {"warmup_s": m["warmup_s"], "measure_s": m["measure_s"]},
            "start_temp_c": start_temp, "cooldown_wait_s": round(waited, 1),
            "profiler_core": session["profiler_core"], "profiler_affinity": sorted(os.sched_getaffinity(0)),
            "started": now_iso()}
    write_json(os.path.join(run_dir, "run_meta.json"), meta)

    use_power = bool(session.get("components", {}).get("power_meter"))
    power_proc, power_status = None, None
    if use_power:
        print("  Connecting to the power meter...", end=" ")
        power_proc, power_status = power_capture.start(run_dir)
        print({"connected": "connected ✓", "searching": "not found yet - still searching during the run",
               "failed": f"failed - this run has no power data (see {rel}/power.log)"}[power_status])

    metrics = m["metrics"]
    log_path = os.path.join(run_dir, "workload.log")
    log = open(log_path, "w")
    markers = {"run_start": now_iso()}
    proc = subprocess.Popen(cmd, cwd=w["cwd"], env=env, stdout=log, stderr=subprocess.STDOUT,
                            stdin=subprocess.DEVNULL, start_new_session=True, preexec_fn=_restore_cores)
    _state["workload_running"] = True
    print(f"  Started workload (PID {proc.pid}). Its output → {rel}/workload.log")
    write_json(os.path.join(run_dir, "markers.json"), markers)

    sampler = pm.PlatformSampler(metrics, pids=[proc.pid], track_self=True)
    wall, mono, anchor_line = anchor()
    writer = PeriodicCsvWriter(os.path.join(run_dir, "platform.csv"), sampler.fields(), [anchor_line],
                               m["flush_every_s"])
    sampler.prime()

    interval, warmup, measure = m["interval_s"], m["warmup_s"], m["measure_s"]
    total = warmup + measure
    start = time.monotonic()
    k = 0
    reason = None
    in_measurement = warmup == 0
    if in_measurement:
        markers["measurement_start"] = now_iso()
        write_json(os.path.join(run_dir, "markers.json"), markers)
        meta["workload_affinity_at_start"] = affinity_snapshot(proc.pid)
    while True:
        k += 1
        time.sleep(max(0.0, start + k * interval - time.monotonic()))
        row = sampler.sample(mono)
        elapsed = time.monotonic() - start
        writer.add(row)
        writer.maybe_flush()

        if not in_measurement and elapsed >= warmup:
            in_measurement = True
            markers["measurement_start"] = now_iso()
            write_json(os.path.join(run_dir, "markers.json"), markers)
            meta["workload_affinity_at_start"] = affinity_snapshot(proc.pid)
            progress("Warm-up", warmup, warmup, "→ measurement_start")
        if in_measurement:
            progress("Measuring", elapsed - warmup, measure)
        else:
            progress("Warm-up", elapsed, warmup)

        if elapsed >= total:
            reason = "completed"
        elif proc.poll() is not None:
            reason = f"workload exited by itself (code {proc.returncode})"
        elif _state["stop_requested"]:
            reason = "stopped with Ctrl+C"
        if reason:
            break

    markers["measurement_end"] = now_iso()
    write_json(os.path.join(run_dir, "markers.json"), markers)
    measured_s = max(0.0, min(elapsed, total) - warmup)
    if reason != "completed":
        print(f"\n  ✗ {reason} after {elapsed:.0f} s ({measured_s:.0f} s of measurement).")
    meta["workload_affinity_at_end"] = affinity_snapshot(proc.pid)

    if reason == "completed" or reason.startswith("stopped"):
        print("  Stopping workload with SIGINT (Ctrl+C)...", end=" ")
    exit_code, how = stop_workload(proc, m["stop_grace_s"])
    log.close()
    if how != "already exited":
        print(f"exited (code {exit_code}, via {how})")
    path = writer.close()
    if use_power:
        meta["power"] = power_capture.summary(run_dir, power_status, power_capture.stop(power_proc))
        if meta["power"]["readings"]:
            print(f"  Power: {meta['power']['readings']} readings → {rel}/power.csv"
                  + (f" ({meta['power']['disconnects']} disconnects)" if meta["power"]["disconnects"] else ""))
        else:
            print(f"  Power: no readings in this run ({meta['power']['status']}; see {rel}/power.log)")

    complete = reason == "completed"
    meta.update({"status": STATUS_COMPLETE if complete else STATUS_STOPPED_EARLY, "reason": reason,
                 "exit_code": exit_code, "stopped_via": how, "measured_s": round(measured_s, 1),
                 "samples": writer.count, "end_temp_c": pm.read_soc_temp_c(), "ended": now_iso()})
    write_json(os.path.join(run_dir, "run_meta.json"), meta)
    _state["workload_running"] = False
    print(f"  Run {i} {'COMPLETE' if complete else 'STOPPED EARLY'}  "
          f"({writer.count} samples → {os.path.relpath(path, os.path.dirname(HERE))})")

    if proc.returncode not in (0, None, -signal.SIGINT) and elapsed < 5:
        print("  The workload ended almost immediately. Last lines of workload.log:")
        for line in tail(log_path):
            print("    " + line.rstrip())
    return meta


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--session", required=True, help="Session folder created by setup.py")
    args = parser.parse_args()

    session_dir = os.path.abspath(args.session)
    session = read_json(os.path.join(session_dir, "session.json"))
    if not session:
        parser.error(f"No session.json in {session_dir}. Run setup.py first.")
    if run_dirs(session_dir):
        print(f"This session already has runs ({len(run_dirs(session_dir))}). Results are never overwritten:")
        print("run setup.py again to start a new session.")
        sys.exit(1)

    core = session["profiler_core"]
    try:
        os.sched_setaffinity(0, {core})
        print(f"Profiler pinned to core {core} ✓")
    except (AttributeError, OSError) as e:
        print(f"Could not pin the profiler to core {core}: {e}")

    signal.signal(signal.SIGINT, _on_sigint)
    n_runs = session["measurement"]["repetitions"]
    results = []
    for i in range(1, n_runs + 1):
        meta = run_once(i, n_runs, session, session_dir)
        if meta is None:
            break
        results.append(meta)
        if meta["reason"] == "stopped with Ctrl+C" and i < n_runs:
            if not ask_yes_no(f"  Continue with run {i + 1}?", True):
                break

    complete = sum(1 for r in results if r["status"] == STATUS_COMPLETE)
    early = len(results) - complete
    rel = os.path.relpath(session_dir, os.path.dirname(HERE))
    print(f"\n=== Session done: {complete} complete, {early} stopped early, "
          f"{n_runs - len(results)} not started ===")
    print("Next:")
    print(f"  python3 common/summarize_session.py --session {rel}")
    print(f"  python3 common/merge_runs.py --run {rel}/run_01")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nSession stopped.")
