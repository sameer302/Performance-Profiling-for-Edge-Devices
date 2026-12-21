"""
Starts and stops current_measurement/power_monitor.py next to a recording (the idle
baseline in setup.py, every run in measure.py) when the session uses the power meter.

The logger is a separate process: Bluetooth readings arrive on the ESP32's own schedule
(~1 per second), and a missing or dropped connection must not delay or stop the platform
sampling. It inherits the profiler's core pinning. Its CSV is merged by timestamp later.
"""

import os
import signal
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "current_measurement", "power_monitor.py")


def scan(timeout_s=15):
    """True if the ESP32 is found, False if not, None if the check itself failed (e.g. no bleak)."""
    r = subprocess.run([sys.executable, SCRIPT, "--scan-only", "--scan-timeout", str(timeout_s)],
                       capture_output=True, text=True)
    if r.returncode in (0, 2):
        return r.returncode == 0
    return None


def _log_text(path):
    try:
        with open(path, errors="replace") as f:
            return f.read()
    except OSError:
        return ""


def start(folder, wait_s=20):
    """Start the logger writing <folder>/power.csv (its output in <folder>/power.log) and wait up to
    wait_s for it to connect. Returns (process or None, status):
      'connected'  - logging;
      'searching'  - not connected yet; the logger keeps searching and connects as soon as it can;
      'failed'     - the logger exited (see power.log)."""
    log_path = os.path.join(folder, "power.log")
    log = open(log_path, "w")
    proc = subprocess.Popen([sys.executable, SCRIPT, "--out", os.path.join(folder, "power.csv")],
                            stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                            start_new_session=True)
    log.close()
    deadline = time.monotonic() + wait_s
    try:
        while time.monotonic() < deadline:
            if "] CONNECTED" in _log_text(log_path):
                return proc, "connected"
            if proc.poll() is not None:
                return None, "failed"
            time.sleep(0.25)
    except KeyboardInterrupt:      # Ctrl+C while connecting: don't leave the logger running
        stop(proc)
        raise
    return proc, "searching"


def stop(proc, grace_s=10):
    """SIGINT (the logger saves its CSV), then SIGKILL if it hangs. Returns the exit code."""
    if proc is None:
        return None
    if proc.poll() is None:
        try:
            os.killpg(proc.pid, signal.SIGINT)
            proc.wait(timeout=grace_s)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.wait()
        except ProcessLookupError:
            pass
    return proc.returncode


def summary(folder, status, exit_code=None):
    """Record for run_meta.json / session.json."""
    csv_path = os.path.join(folder, "power.csv")
    readings = 0
    if os.path.exists(csv_path):
        with open(csv_path) as f:
            readings = sum(1 for line in f if line[:1].isdigit())
    text = _log_text(os.path.join(folder, "power.log"))
    if status == "searching":
        status = "connected_late" if "] CONNECTED" in text else "not_found"
    out = {"status": status, "readings": readings, "disconnects": text.count("DISCONNECTED"),
           "first_reading": None}
    if readings:
        with open(csv_path) as f:
            out["first_reading"] = next(line.split(",", 1)[0] for line in f if line[:1].isdigit())
    if exit_code is not None:
        out["exit_code"] = exit_code
    return out
