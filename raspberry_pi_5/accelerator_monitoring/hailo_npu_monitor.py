"""
Separate accelerator profiling script for the Hailo NPU (see parameters.md, Parameters 13-15).

Kept out of the common platform profiling script deliberately: `hailortcli monitor`
needs over a second to produce one utilization reading (see NPU_POLL_INTERVAL_S below),
which would silently slow down a shared 1 Hz loop if merged in. Run this alongside the
common platform script (and the power rig, if in use) only when the pipeline being
profiled actually uses the Hailo NPU. Correlate readings across scripts by wall-clock
timestamp - see Edge_Device_Experiment_Guidelines.md §4d.
"""

import argparse
import csv
import os
import subprocess
import threading
import time
from datetime import datetime

LOG_INTERVAL_S = 1.0          # cadence for chip temp / clock (cheap SDK calls)
NPU_POLL_INTERVAL_S = 1.2     # hailortcli monitor needs >1s to catch one refresh cycle

_hailo_device = None


def _get_hailo_device():
    global _hailo_device
    if _hailo_device is None:
        try:
            from hailo_platform import Device
            _hailo_device = Device()
        except Exception as e:
            print(f"[WARNING] Could not initialize Hailo device: {e}")
            _hailo_device = False
    return _hailo_device if _hailo_device else None


def get_hailo_temp():
    device = _get_hailo_device()
    if device is None:
        return None
    try:
        return device.control.get_chip_temperature().ts0_temperature
    except Exception:
        return None


def get_hailo_clock():
    device = _get_hailo_device()
    if device is None:
        return None
    try:
        info = device.control.get_extended_device_information()
        for line in str(info).splitlines():
            if "Neural Network Core Clock Rate" in line:
                return float(line.split(":")[1].strip().replace("MHz", ""))
        return None
    except Exception:
        return None


class NpuUtilizationPoller:
    """Polls `hailortcli monitor` on its own thread/cadence so the main 1 Hz loop
    for temp/clock stays clean. Exposes the latest reading plus when it was taken."""

    def __init__(self):
        self._lock = threading.Lock()
        self._latest_util = None
        self._latest_ts = None
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def start(self):
        self._thread.start()

    def stop(self):
        self._stop.set()
        self._thread.join(timeout=2)

    def _run(self):
        while not self._stop.is_set():
            util = self._sample_once()
            with self._lock:
                self._latest_util = util
                self._latest_ts = datetime.now().isoformat()

    def _sample_once(self):
        try:
            p = subprocess.Popen(
                ["hailortcli", "monitor"],
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
            )
            time.sleep(NPU_POLL_INTERVAL_S)
            p.terminate()
            out, _ = p.communicate(timeout=1)
            for line in out.splitlines():
                parts = line.split()
                if len(parts) >= 4:
                    try:
                        return float(parts[1])
                    except ValueError:
                        continue
            return None
        except Exception:
            return None

    def latest(self):
        with self._lock:
            return self._latest_util, self._latest_ts


def main():
    parser = argparse.ArgumentParser(description="Hailo NPU performance profiling script")
    parser.add_argument("--duration", type=int, default=0, help="Duration in seconds (0 = infinite)")
    parser.add_argument("--out", type=str, default="hailo_npu_log.csv", help="Path to output CSV file")
    args = parser.parse_args()

    csv_path = os.path.abspath(args.out)
    os.makedirs(os.path.dirname(csv_path), exist_ok=True) if os.path.dirname(csv_path) else None

    wall_clock_start = datetime.now().isoformat()
    mono_start = time.monotonic()
    print(f"Anchor: wall_clock_start={wall_clock_start} mono_start={mono_start:.6f}")

    poller = NpuUtilizationPoller()
    poller.start()

    fields = [
        "timestamp", "elapsed_s",
        "hailo_temp_C", "hailo_clock_MHz",
        "npu_utilization_percent", "npu_utilization_sampled_at",
    ]

    try:
        with open(csv_path, "w", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=fields)
            writer.writeheader()
            f.write(f"# anchor: wall_clock_start={wall_clock_start} mono_start={mono_start:.6f}\n")

            start = time.monotonic()
            while True:
                loop_start = time.monotonic()
                util, util_ts = poller.latest()

                row = {
                    "timestamp": datetime.now().isoformat(),
                    "elapsed_s": round(time.monotonic() - mono_start, 3),
                    "hailo_temp_C": get_hailo_temp(),
                    "hailo_clock_MHz": get_hailo_clock(),
                    "npu_utilization_percent": util,
                    "npu_utilization_sampled_at": util_ts,
                }
                writer.writerow(row)
                f.flush()

                if args.duration and (time.monotonic() - start) >= args.duration:
                    break

                elapsed = time.monotonic() - loop_start
                time.sleep(max(0.0, LOG_INTERVAL_S - elapsed))
    except KeyboardInterrupt:
        print("\nMeasurement stopped by user.")
    finally:
        poller.stop()
        print(f"CSV file saved: {csv_path}")


if __name__ == "__main__":
    main()
