"""
Common platform profiling script for the Raspberry Pi 5.

Parameters are added one at a time behind CLI flags - see parameters.md for each
one's full rationale/method. Excludes GPU/VPU clock (Parameter 10, no ML-framework
support on this GPU), the Hailo NPU accelerator script, and the external power rig -
those stay separate, see Edge_Device_Experiment_Guidelines.md SS4i and SS4d.

Per SS4c (profiler overhead): samples are kept in memory and written to disk in
small batches (every --flush-every seconds, default 30) into '<out>.partial.csv',
renamed to '<out>' when the run ends. Nothing is written inside the per-sample loop,
and a power cut mid-run still leaves the samples up to the last batch on disk.

The sampling itself lives in PlatformSampler, which measure.py also uses.
"""

import argparse
import json
import os
import platform
import subprocess
import sys
import time
from datetime import datetime

import psutil

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from common.csvtools import PeriodicCsvWriter  # noqa: E402
from common.timefmt import anchor, now_iso  # noqa: E402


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
TEMP_START_LIMIT_C = 50  # SS2b: start each run at or below this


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
    if temp is not None and temp > TEMP_START_LIMIT_C:
        violations.append(f"SoC temperature {temp}C is above the {TEMP_START_LIMIT_C}C start limit - wait for it to cool, see SS2b")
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




def wait_for_start_temperature(limit_c, poll_s=5.0, label="Start temperature"):
    """Blocks until the SoC is at or below limit_c (guideline SS2b, upper limit only).
    Returns (temperature_C or None, seconds_waited). KeyboardInterrupt is passed on
    to the caller, which decides whether to stop."""
    temp = read_soc_temp_c()
    if temp is None:
        print(f"  {label}: SoC temperature not readable on this system - not waiting.")
        return None, 0.0
    if temp <= limit_c:
        print(f"  {label}: {temp:.1f} °C <= {limit_c} °C ✓")
        return temp, 0.0
    print(f"  {label}: {temp:.1f} °C is above the {limit_c} °C limit. Waiting for it to cool (Ctrl+C to stop)...")
    started = time.monotonic()
    readings = [f"{temp:.1f}"]
    while temp is not None and temp > limit_c:
        time.sleep(poll_s)
        temp = read_soc_temp_c()
        readings.append(f"{temp:.1f}")
        print(f"\r    {' -> '.join(readings[-6:])} °C", end="", flush=True)
    waited = time.monotonic() - started
    print(f"  ✓ ({waited:.0f} s)")
    return temp, waited


class PlatformSampler:
    """One sample of the platform parameters per call to sample().

    metrics: subset of METRICS. pids: workload PIDs whose process trees are
    tracked for process_mem/threads. track_self adds the profiler's own CPU%
    (profiler_cpu_percent) so its share of its core can be reported.

    psutil's cpu_percent() is delta-based: each Process object needs its own
    earlier call before it returns a real value. Process objects are therefore
    cached by PID across samples (creating new ones every sample would always
    read 0.0)."""

    METRICS = ("cpu", "freq", "temp", "throttle", "memory", "swap", "voltage",
               "disk", "network", "process_mem", "threads")

    def __init__(self, metrics, pids=None, track_self=False):
        unknown = set(metrics) - set(self.METRICS)
        if unknown:
            raise ValueError(f"Unknown metrics: {sorted(unknown)}")
        self.m = set(metrics)
        self.pids = list(pids or [])
        self.track_self = track_self
        self._procs = {}
        self._self_proc = psutil.Process(os.getpid()) if track_self else None
        self._prev_disk = None
        self._prev_net = None
        self.ncpu = psutil.cpu_count()

    def fields(self):
        f = ["timestamp", "elapsed_s"]
        if "cpu" in self.m:
            f += [f"cpu{i}_percent" for i in range(self.ncpu)]
        for name, col in (("freq", "cpu_freq_MHz"), ("temp", "soc_temp_C"), ("throttle", "throttled_flags_hex"),
                          ("memory", "memory_percent"), ("swap", "swap_percent"), ("voltage", "core_voltage_V")):
            if name in self.m:
                f.append(col)
        if "disk" in self.m:
            f += ["disk_read_bytes", "disk_write_bytes"]
        if "network" in self.m:
            f += ["net_bytes_sent", "net_bytes_recv"]
        if "process_mem" in self.m:
            f += ["process_cpu_percent", "process_memory_rss_MB"]
        if "threads" in self.m:
            f += ["process_num_threads", "process_running_threads"]
        if self.track_self:
            f.append("profiler_cpu_percent")
        return f

    def _tree(self):
        """Cached psutil.Process objects for every tracked PID and its children."""
        alive = []
        for pid in self.pids:
            try:
                root = self._procs.get(pid) or psutil.Process(pid)
                self._procs[pid] = root
                members = [root] + root.children(recursive=True)
            except psutil.NoSuchProcess:
                continue
            for p in members:
                cached = self._procs.setdefault(p.pid, p)
                if cached not in alive:
                    alive.append(cached)
        return alive

    def prime(self):
        """Baseline call for every delta-based metric; the next sample() then
        covers a real interval."""
        if "cpu" in self.m:
            psutil.cpu_percent(percpu=True)
        if "disk" in self.m:
            self._prev_disk = psutil.disk_io_counters()
        if "network" in self.m:
            self._prev_net = psutil.net_io_counters()
        if "process_mem" in self.m:
            for p in self._tree():
                try:
                    p.cpu_percent()
                except psutil.NoSuchProcess:
                    pass
        if self._self_proc:
            self._self_proc.cpu_percent()

    def sample(self, mono_start):
        row = {"timestamp": now_iso(), "elapsed_s": round(time.monotonic() - mono_start, 3)}
        if "cpu" in self.m:
            for i, v in enumerate(psutil.cpu_percent(percpu=True)):
                row[f"cpu{i}_percent"] = v
        if "freq" in self.m:
            row["cpu_freq_MHz"] = read_cpu_freq_mhz()
        if "temp" in self.m:
            row["soc_temp_C"] = read_soc_temp_c()
        if "throttle" in self.m:
            row["throttled_flags_hex"] = read_throttled()
        if "memory" in self.m:
            row["memory_percent"] = psutil.virtual_memory().percent
        if "swap" in self.m:
            row["swap_percent"] = psutil.swap_memory().percent
        if "voltage" in self.m:
            row["core_voltage_V"] = read_core_voltage()
        if "disk" in self.m:
            cur = psutil.disk_io_counters()
            row["disk_read_bytes"] = cur.read_bytes - self._prev_disk.read_bytes
            row["disk_write_bytes"] = cur.write_bytes - self._prev_disk.write_bytes
            self._prev_disk = cur
        if "network" in self.m:
            cur = psutil.net_io_counters()
            row["net_bytes_sent"] = cur.bytes_sent - self._prev_net.bytes_sent
            row["net_bytes_recv"] = cur.bytes_recv - self._prev_net.bytes_recv
            self._prev_net = cur
        if "process_mem" in self.m or "threads" in self.m:
            cpu_total, rss_total, threads, running = 0.0, 0, 0, 0
            for p in self._tree():
                try:
                    if "process_mem" in self.m:
                        cpu_total += p.cpu_percent()
                        rss_total += p.memory_info().rss
                    if "threads" in self.m:
                        threads += p.num_threads()
                        running += running_thread_count(p.pid)
                except psutil.NoSuchProcess:
                    continue
            if "process_mem" in self.m:
                row["process_cpu_percent"] = round(cpu_total, 2)
                row["process_memory_rss_MB"] = round(rss_total / 1e6, 1)
            if "threads" in self.m:
                row["process_num_threads"] = threads
                row["process_running_threads"] = running
        if self._self_proc:
            row["profiler_cpu_percent"] = self._self_proc.cpu_percent()
        return row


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
    parser.add_argument("--flush-every", type=float, default=30.0,
                         help="Seconds between writes of buffered samples to <out>.partial.csv (default: 30)")
    parser.add_argument("--no-preflight", action="store_true",
                         help="Skip the interactive pre-flight check (setup.py already did it)")
    args = parser.parse_args()

    if args.process_mem and not args.pid:
        parser.error("--process-mem requires --pid")
    if args.threads and not args.pid:
        parser.error("--threads requires --pid")

    csv_path = os.path.abspath(args.out)

    metrics = [m for m in PlatformSampler.METRICS if getattr(args, m)]
    sampler = PlatformSampler(metrics, pids=args.pid)

    if not args.no_preflight:
        preflight_snapshot = run_preflight(args)
        preflight_path = csv_path[:-4] + "_preflight.json" if csv_path.endswith(".csv") else csv_path + "_preflight.json"
        os.makedirs(os.path.dirname(preflight_path), exist_ok=True)
        with open(preflight_path, "w") as f:
            json.dump(preflight_snapshot, f, indent=2)
        print(f"Pre-flight snapshot saved: {preflight_path}")

    sampler.prime()

    if args.memory:
        total_ram_mb = round(psutil.virtual_memory().total / 1e6, 1)
        print(f"Total RAM: {total_ram_mb} MB (fixed for this run - not repeated per sample, only memory_percent is logged)")
    if args.swap:
        total_swap_mb = round(psutil.swap_memory().total / 1e6, 1)
        print(f"Total swap: {total_swap_mb} MB (fixed for this run - not repeated per sample, only swap_percent is logged)")

    wall_clock_start, mono_start, anchor_line = anchor()
    print(f"Anchor: wall_clock_start={wall_clock_start} mono_start={mono_start:.6f}")
    writer = PeriodicCsvWriter(csv_path, sampler.fields(), [anchor_line], args.flush_every)

    try:
        start = time.monotonic()
        # Sleep one interval before the first sample so every delta-based metric
        # (cpu_percent, disk/network I/O, per-process CPU) covers a full interval.
        time.sleep(args.interval)
        while True:
            loop_start = time.monotonic()
            writer.add(sampler.sample(mono_start))
            writer.maybe_flush()

            if args.duration and (time.monotonic() - start) >= args.duration:
                break

            elapsed = time.monotonic() - loop_start
            time.sleep(max(0.0, args.interval - elapsed))
    except KeyboardInterrupt:
        print("\nMeasurement stopped by user.")
    finally:
        path = writer.close()
        print(f"CSV file saved: {path} ({writer.count} samples)")


if __name__ == "__main__":
    main()
