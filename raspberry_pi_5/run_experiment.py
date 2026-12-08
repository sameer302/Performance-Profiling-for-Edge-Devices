"""
Orchestrator for running multiple profiling scripts together, per
Edge_Device_Experiment_Guidelines.md SS7.

Starts every monitoring script configured in --config simultaneously (baseline
phase), starts the workload after --baseline-duration, marks its start/end as
machine-readable timestamps, then lets monitoring continue for --post-duration
before everything stops. Each monitoring script still runs as its own
independent process with its own CSV (SS7a) - this script only coordinates
timing and writes the markers. It does NOT merge the resulting CSVs - once
everything has finished, look at what's in --out-dir and run merge_runs.py
separately, choosing which CSVs to merge (SS7d). Deliberately kept as two
separate steps/scripts rather than one, so a run's raw CSVs are always
inspectable before deciding what to merge.

This exists specifically to remove the marker-typo risk found when running
the same protocol by hand across terminals (see the guidelines doc's SS7
changelog entry).
"""

import argparse
import functools
import json
import os
import shlex
import subprocess
import time
from datetime import datetime

# Unbuffered by default: this script's own status prints interleave with its
# subprocesses' output on the same terminal, and without this its messages can
# appear badly out of order (confirmed during smoke testing) since stdout is
# block-buffered whenever it isn't an interactive terminal.
print = functools.partial(print, flush=True)


def load_config(path):
    with open(path) as f:
        return json.load(f)


def start_monitoring_scripts(config, out_dir, total_duration):
    processes = {}
    for name, spec in config["scripts"].items():
        out_path = os.path.join(out_dir, f"{name}.csv")
        cmd = f'{spec["cmd"]} --out {shlex.quote(out_path)} --duration {total_duration}'
        print(f"Starting '{name}': {cmd}")
        processes[name] = subprocess.Popen(shlex.split(cmd), cwd=spec.get("cwd"))
    return processes


def write_marker(out_dir, filename):
    path = os.path.join(out_dir, filename)
    ts = datetime.now().isoformat()
    with open(path, "w") as f:
        f.write(ts + "\n")
    print(f"Marker written: {path} ({ts})")


def main():
    parser = argparse.ArgumentParser(
        description="Orchestrate multiple profiling scripts for one experiment run "
                     "(see Edge_Device_Experiment_Guidelines.md SS7)"
    )
    parser.add_argument("--config", type=str, default="experiment_config.json",
                         help="JSON config listing which monitoring scripts to run")
    parser.add_argument("--out-dir", type=str, required=True,
                         help="Directory to save all scripts' CSVs and markers into")
    parser.add_argument("--baseline-duration", type=int, default=60,
                         help="Seconds of monitoring before the workload starts (default: 60)")
    parser.add_argument("--workload-duration", type=int, required=True,
                         help="Seconds the workload phase lasts")
    parser.add_argument("--post-duration", type=int, default=60,
                         help="Seconds of monitoring after the workload ends (default: 60)")
    parser.add_argument("--workload-cmd", type=str, default=None,
                         help="Optional command to launch the workload automatically. "
                              "If omitted, the orchestrator just announces start/stop "
                              "for you to run a multi-step workload manually. "
                              "Include the literal text {out_dir} anywhere in this command to have it "
                              "replaced with this run's actual output directory - e.g. "
                              "--workload-cmd \"python3 my_inference.py --out {out_dir}/workload.csv\" "
                              "so the workload's own CSV lands in the same folder as the monitoring "
                              "scripts' CSVs, ready to merge together with merge_runs.py.")
    args = parser.parse_args()

    out_dir = os.path.abspath(args.out_dir)
    os.makedirs(out_dir, exist_ok=True)
    config = load_config(args.config)
    total_duration = args.baseline_duration + args.workload_duration + args.post_duration

    print(f"=== Starting {len(config['scripts'])} monitoring script(s), total duration {total_duration}s ===")
    processes = start_monitoring_scripts(config, out_dir, total_duration)

    print(f"=== Baseline phase: {args.baseline_duration}s ===")
    time.sleep(args.baseline_duration)

    write_marker(out_dir, "workload_start_marker.txt")
    workload_proc = None
    if args.workload_cmd:
        resolved_cmd = args.workload_cmd.replace("{out_dir}", out_dir)
        print(f"=== Launching workload: {resolved_cmd} ===")
        workload_proc = subprocess.Popen(shlex.split(resolved_cmd))
    else:
        print(f"=== Start your workload now (if it saves its own CSV, point it at: {out_dir}) ===")

    print(f"=== Workload phase: {args.workload_duration}s ===")
    time.sleep(args.workload_duration)

    write_marker(out_dir, "workload_end_marker.txt")
    if workload_proc:
        print("=== Stopping workload ===")
        workload_proc.terminate()
        try:
            workload_proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            print("Workload did not stop in time, killing it")
            workload_proc.kill()
    else:
        print("=== Stop your workload now ===")

    print(f"=== Post-workload phase: {args.post_duration}s ===")
    time.sleep(args.post_duration)

    print("=== Waiting for monitoring scripts to finish ===")
    for name, proc in processes.items():
        proc.wait()
        print(f"  '{name}' finished (exit code {proc.returncode})")

    print(f"=== Run complete. CSVs in: {out_dir} ===")
    print(f"    Run ../common/merge_runs.py --run {out_dir} separately once you've decided which CSVs to merge.")


if __name__ == "__main__":
    main()
