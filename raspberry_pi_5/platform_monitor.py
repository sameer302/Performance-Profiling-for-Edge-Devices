"""
Common platform profiling script for the Raspberry Pi 5.

Parameters are added one at a time behind CLI flags - see parameters.md for each
one's full rationale/method. Excludes GPU/VPU clock (Parameter 10, no ML-framework
support on this GPU), the Hailo NPU accelerator script, and the external power rig -
those stay separate, see Edge_Device_Experiment_Guidelines.md SS4i and SS4d.

Per SS4c (profiler overhead): samples are buffered in memory and flushed to the CSV
only when the run ends, not written to disk inside the sampling loop.
"""

import argparse
import csv
import json
import os
import platform
import subprocess
import time
from datetime import datetime

import psutil


def read_os_info():
    """OS identity as a context anchor - not a check, just recorded so readings
    taken on different OS installs (e.g. this Desktop OS vs. a future OS Lite
    card) can be told apart when comparing results later."""
    try:
        os_release = platform.freedesktop_os_release()
        pretty_name = os_release.get("PRETTY_NAME", "unknown")
    except Exception:
        pretty_name = "unknown"
    return {
        "os_pretty_name": pretty_name,
        "kernel_release": os.uname().release,
        "architecture": os.uname().machine,
    }

CPU0_FREQ_PATH = "/sys/devices/system/cpu/cpu0/cpufreq/scaling_cur_freq"
THERMAL_ZONE_PATH = "/sys/class/thermal/thermal_zone0/temp"
GOVERNOR_PATH_TEMPLATE = "/sys/devices/system/cpu/cpu{}/cpufreq/scaling_governor"
TEMP_TARGET_RANGE_C = (45, 50)  # SS2b


def read_cpu_freq_mhz():
    try:
        with open(CPU0_FREQ_PATH) as f:
            return int(f.read().strip()) / 1000  # kHz -> MHz
    except Exception:
        return None


def read_soc_temp_c():
    try:
        with open(THERMAL_ZONE_PATH) as f:
            return int(f.read().strip()) / 1000  # millidegrees -> degrees
    except Exception:
        return None


def read_throttled():
    try:
        out = subprocess.check_output(["vcgencmd", "get_throttled"], text=True)
        return out.strip().split("=")[1]
    except Exception:
        return None


def read_core_voltage():
    try:
        out = subprocess.check_output(["vcgencmd", "measure_volts", "core"], text=True)
        return float(out.strip().split("=")[1].replace("V", ""))
    except Exception:
        return None


def get_process_group(pid):
    """[parent] + all recursive children for a PID; empty list if it's gone.
    Handles multi-process pipelines (e.g. separate capture/inference/sink
    processes spawned from one launcher)."""
    procs = []
    try:
        parent = psutil.Process(pid)
        procs.append(parent)
        procs.extend(parent.children(recursive=True))
    except psutil.NoSuchProcess:
        pass
    return procs


def running_thread_count(pid):
    count = 0
    try:
        for tid in os.listdir(f"/proc/{pid}/task"):
            try:
                with open(f"/proc/{pid}/task/{tid}/stat") as f:
                    if f.read().split()[2] == "R":
                        count += 1
            except (FileNotFoundError, ProcessLookupError):
                continue
    except FileNotFoundError:
        pass
    return count


def read_governors():
    governors = []
    for i in range(psutil.cpu_count()):
        try:
            with open(GOVERNOR_PATH_TEMPLATE.format(i)) as f:
                governors.append(f.read().strip())
        except Exception:
            governors.append(None)
    return governors


def capture_preflight_snapshot(args):
    """One-time reading of everything relevant to experiment validity at startup -
    per SS2b/SS4l (start clean, verify a known baseline before each run). Extended
    with more reported-context fields as more parameters are added to the script."""
    snapshot = {"timestamp": datetime.now().isoformat()}

    # Extra context - always captured, not a logged parameter
    snapshot.update(read_os_info())
    snapshot["cpu_count"] = psutil.cpu_count()
    snapshot["governors"] = read_governors()

    # Strict checks - always captured regardless of which --flags are set,
    # since they matter for the whole experiment's validity, not just for
    # whichever columns this particular run happens to log.
    snapshot["soc_temp_C"] = read_soc_temp_c()
    snapshot["throttled_flags_hex"] = read_throttled()
    snapshot["swap_percent"] = psutil.swap_memory().percent

    # Reported baseline snapshot - only for currently-enabled parameters.
    # Deliberately measured over a fixed 0.5s window here, NOT args.interval:
    # pre-flight is a coarse sanity check (catch an already-busy CPU/disk/network),
    # not a precise pre-measurement meant to be directly comparable to the main
    # loop's per-sample readings. Keeping it short matters because this can run
    # more than once if the user chooses to recheck after fixing something - a
    # window tied to a long --interval would make that recheck loop slow to use.
    if args.cpu:
        snapshot["cpu_percent_per_core"] = psutil.cpu_percent(percpu=True, interval=0.5)
    if args.freq:
        snapshot["cpu_freq_MHz"] = read_cpu_freq_mhz()
    if args.memory:
        snapshot["memory_percent"] = psutil.virtual_memory().percent
    if args.voltage:
        snapshot["core_voltage_V"] = read_core_voltage()
    if args.disk:
        start = psutil.disk_io_counters()
        time.sleep(0.5)
        end = psutil.disk_io_counters()
        snapshot["disk_read_bytes_per_0.5s"] = end.read_bytes - start.read_bytes
        snapshot["disk_write_bytes_per_0.5s"] = end.write_bytes - start.write_bytes
    if args.network:
        start = psutil.net_io_counters()
        time.sleep(0.5)
        end = psutil.net_io_counters()
        snapshot["net_bytes_sent_per_0.5s"] = end.bytes_sent - start.bytes_sent
        snapshot["net_bytes_recv_per_0.5s"] = end.bytes_recv - start.bytes_recv

    # CPU affinity - not a strict check (there's no universal "correct" affinity,
    # it's a per-experiment decision per SS4j), just reported if the workload is
    # already running, or a plain reminder if it isn't started yet.
    if args.pid:
        affinities = {}
        for pid in args.pid:
            try:
                affinities[pid] = psutil.Process(pid).cpu_affinity()
            except psutil.NoSuchProcess:
                affinities[pid] = None
        snapshot["workload_cpu_affinity"] = affinities
    else:
        snapshot["workload_cpu_affinity"] = (
            "No --pid given yet - remember to pin the workload process to specific "
            "cores (SS4j) once it starts."
        )

    return snapshot


def check_preflight_violations(snapshot):
    violations = []
    governors = [g for g in snapshot["governors"] if g is not None]
    if governors and any(g != "performance" for g in governors):
        violations.append(f"CPU governor is not 'performance' on all cores (found: {snapshot['governors']}) - see SS4l")
    temp = snapshot["soc_temp_C"]
    if temp is not None and not (TEMP_TARGET_RANGE_C[0] <= temp <= TEMP_TARGET_RANGE_C[1]):
        violations.append(f"SoC temperature {temp}C is outside the {TEMP_TARGET_RANGE_C[0]}-{TEMP_TARGET_RANGE_C[1]}C target range - see SS2b")
    throttled = snapshot["throttled_flags_hex"]
    if throttled not in (None, "0x0"):
        violations.append(f"Throttling flags are nonzero: {throttled} - device already under thermal/voltage stress")
    swap = snapshot["swap_percent"]
    if swap is not None and swap > 1.0:
        violations.append(f"Swap usage is {swap}%, expected ~0% at the start of a run")
    return violations


def print_preflight_snapshot(snapshot):
    print("\n=== Pre-flight baseline snapshot ===")
    for k, v in snapshot.items():
        print(f"  {k}: {v}")
    print("=====================================\n")


def run_preflight(args):
    """Interactive pre-flight: keeps showing the snapshot and any violations until
    the user either fixes them and rechecks, or explicitly chooses to proceed anyway."""
    while True:
        snapshot = capture_preflight_snapshot(args)
        print_preflight_snapshot(snapshot)
        violations = check_preflight_violations(snapshot)

        if not violations:
            print("Pre-flight checks passed - all monitored conditions within range.\n")
            snapshot["preflight_violations"] = []
            snapshot["preflight_overridden"] = False
            return snapshot

        print("Pre-flight check found issues:")
        for v in violations:
            print(f"  - {v}")
        try:
            choice = input("\n[R]echeck after fixing, or [P]roceed anyway? ").strip().lower()
        except EOFError:
            print("\nNo input available (non-interactive session) - aborting rather than guessing. "
                  "Re-run interactively, or fix the flagged issues first.")
            raise SystemExit(1)
        if choice.startswith("p"):
            snapshot["preflight_violations"] = violations
            snapshot["preflight_overridden"] = True
            print("Proceeding despite the issues above - this is recorded in the pre-flight snapshot file.\n")
            return snapshot
        # anything else (including 'r') loops back and re-captures/re-checks


def main():
    parser = argparse.ArgumentParser(description="Common Pi 5 platform profiling script")
    parser.add_argument("--cpu", action="store_true", help="Log per-core CPU utilization")
    parser.add_argument("--freq", action="store_true", help="Log CPU cluster clock frequency")
    parser.add_argument("--temp", action="store_true", help="Log SoC temperature")
    parser.add_argument("--throttle", action="store_true", help="Log throttling state flags")
    parser.add_argument("--memory", action="store_true", help="Log RAM utilization")
    parser.add_argument("--swap", action="store_true", help="Log swap usage")
    parser.add_argument("--voltage", action="store_true", help="Log core/SoC voltage")
    parser.add_argument("--disk", action="store_true", help="Log disk I/O (per-interval delta)")
    parser.add_argument("--network", action="store_true", help="Log network I/O (per-interval delta)")
    parser.add_argument("--process-mem", action="store_true", help="Log per-process CPU%% and RSS (requires --pid)")
    parser.add_argument("--threads", action="store_true", help="Log per-process thread counts (requires --pid)")
    parser.add_argument("--pid", type=int, nargs="+", default=None,
                         help="PID(s) of the already-running workload process(es), each tracked with its children recursively. "
                              "Used by --process-mem/--threads and by the pre-flight CPU-affinity report.")
    parser.add_argument("--interval", type=float, default=1.0, help="Sampling interval in seconds (default: 1.0)")
    parser.add_argument("--duration", type=int, default=0, help="Duration in seconds (0 = infinite)")
    parser.add_argument("--out", type=str, default="platform_metrics.csv", help="Path to output CSV file")
    args = parser.parse_args()

    if args.process_mem and not args.pid:
        parser.error("--process-mem requires --pid")
    if args.threads and not args.pid:
        parser.error("--threads requires --pid")

    csv_path = os.path.abspath(args.out)
    os.makedirs(os.path.dirname(csv_path), exist_ok=True) if os.path.dirname(csv_path) else None

    fields = ["timestamp", "elapsed_s"]
    if args.cpu:
        fields += [f"cpu{i}_percent" for i in range(psutil.cpu_count())]
    if args.freq:
        fields.append("cpu_freq_MHz")
    if args.temp:
        fields.append("soc_temp_C")
    if args.throttle:
        fields.append("throttled_flags_hex")
    if args.memory:
        fields.append("memory_percent")
    if args.swap:
        fields.append("swap_percent")
    if args.voltage:
        fields.append("core_voltage_V")
    if args.disk:
        fields += ["disk_read_bytes", "disk_write_bytes"]
    if args.network:
        fields += ["net_bytes_sent", "net_bytes_recv"]
    if args.process_mem:
        fields += ["process_cpu_percent", "process_memory_rss_MB"]
    if args.threads:
        fields += ["process_num_threads", "process_running_threads"]

    preflight_snapshot = run_preflight(args)
    preflight_path = csv_path[:-4] + "_preflight.json" if csv_path.endswith(".csv") else csv_path + "_preflight.json"
    with open(preflight_path, "w") as f:
        json.dump(preflight_snapshot, f, indent=2)
    print(f"Pre-flight snapshot saved: {preflight_path}")

    # Prime cpu_percent: its first call always returns a meaningless 0.0/garbage
    # value since it has no prior baseline to compute a delta from. (The preflight's
    # own blocking cpu_percent(interval=0.5) call above already updates psutil's
    # internal state, but we still do an explicit prime here so the first real loop
    # sample always measures a full --interval-length window, regardless of how long
    # the preflight step took or how many times it looped.)
    if args.cpu:
        psutil.cpu_percent(percpu=True)

    # Prime the disk I/O baseline the same way: first delta needs a "previous"
    # reading to subtract from, taken fresh here (not reused from the preflight's
    # own disk snapshot) so it reflects state right before the logging loop starts.
    prev_disk = psutil.disk_io_counters() if args.disk else None
    prev_net = psutil.net_io_counters() if args.network else None

    # Prime per-process cpu_percent() the same way - each Process object needs its
    # own baseline call before its numbers are meaningful, same reasoning as above.
    if args.process_mem:
        for pid in args.pid:
            for p in get_process_group(pid):
                try:
                    p.cpu_percent()
                except psutil.NoSuchProcess:
                    pass

    if args.memory:
        total_ram_mb = round(psutil.virtual_memory().total / 1e6, 1)
        print(f"Total RAM: {total_ram_mb} MB (fixed for this run - not repeated per sample, only memory_percent is logged)")
    if args.swap:
        total_swap_mb = round(psutil.swap_memory().total / 1e6, 1)
        print(f"Total swap: {total_swap_mb} MB (fixed for this run - not repeated per sample, only swap_percent is logged)")

    wall_clock_start = datetime.now().isoformat()
    mono_start = time.monotonic()
    print(f"Anchor: wall_clock_start={wall_clock_start} mono_start={mono_start:.6f}")

    rows = []  # buffered in memory per SS4c; flushed to disk only when the run ends

    try:
        start = time.monotonic()
        sample_index = 0
        while True:
            loop_start = time.monotonic()
            row = {
                "timestamp": datetime.now().isoformat(),
                "elapsed_s": round(time.monotonic() - mono_start, 3),
            }

            if args.cpu:
                for i, v in enumerate(psutil.cpu_percent(percpu=True)):
                    row[f"cpu{i}_percent"] = v
            if args.freq:
                row["cpu_freq_MHz"] = read_cpu_freq_mhz()
            if args.temp:
                row["soc_temp_C"] = read_soc_temp_c()
            if args.throttle:
                row["throttled_flags_hex"] = read_throttled()
            if args.memory:
                row["memory_percent"] = psutil.virtual_memory().percent
            if args.swap:
                row["swap_percent"] = psutil.swap_memory().percent
            if args.voltage:
                row["core_voltage_V"] = read_core_voltage()
            if args.disk:
                cur_disk = psutil.disk_io_counters()
                row["disk_read_bytes"] = cur_disk.read_bytes - prev_disk.read_bytes
                row["disk_write_bytes"] = cur_disk.write_bytes - prev_disk.write_bytes
                prev_disk = cur_disk
            if args.network:
                cur_net = psutil.net_io_counters()
                row["net_bytes_sent"] = cur_net.bytes_sent - prev_net.bytes_sent
                row["net_bytes_recv"] = cur_net.bytes_recv - prev_net.bytes_recv
                prev_net = cur_net
            if args.process_mem:
                cpu_total, rss_total = 0.0, 0
                for pid in args.pid:
                    for p in get_process_group(pid):
                        try:
                            cpu_total += p.cpu_percent()
                            rss_total += p.memory_info().rss
                        except psutil.NoSuchProcess:
                            continue
                row["process_cpu_percent"] = round(cpu_total, 2)
                row["process_memory_rss_MB"] = round(rss_total / 1e6, 1)
            if args.threads:
                total_threads, running_threads = 0, 0
                for pid in args.pid:
                    for p in get_process_group(pid):
                        try:
                            total_threads += p.num_threads()
                            running_threads += running_thread_count(p.pid)
                        except psutil.NoSuchProcess:
                            continue
                row["process_num_threads"] = total_threads
                row["process_running_threads"] = running_threads

            # all 11 common-script parameters are now implemented

            # Skip the very first sample: any delta-based metric here (cpu_percent now,
            # disk/network I/O and per-process cpu_percent later) measures its value
            # over the time since its *last* call - for sample 0 that's the priming
            # call a few microseconds earlier, not a real interval, so it reads ~0
            # regardless of actual load. From sample 1 onward the gap is a real
            # ~1 interval and the numbers are meaningful.
            if sample_index > 0:
                rows.append(row)
            sample_index += 1

            if args.duration and (time.monotonic() - start) >= args.duration:
                break

            elapsed = time.monotonic() - loop_start
            time.sleep(max(0.0, args.interval - elapsed))
    except KeyboardInterrupt:
        print("\nMeasurement stopped by user.")
    finally:
        with open(csv_path, "w", newline="") as f:
            f.write(f"# anchor: wall_clock_start={wall_clock_start} mono_start={mono_start:.6f}\n")
            writer = csv.DictWriter(f, fieldnames=fields)
            writer.writeheader()
            writer.writerows(rows)
        print(f"CSV file saved: {csv_path} ({len(rows)} samples)")


if __name__ == "__main__":
    main()
