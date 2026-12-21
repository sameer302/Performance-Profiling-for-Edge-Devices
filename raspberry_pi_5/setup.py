#!/usr/bin/env python3
"""
Stage 1 - pre-run system check for the Raspberry Pi 5.

Asks what the experiment uses, checks the system settings that matter for a
fair measurement (reading them automatically where possible), suggests a
command for anything that is off, and records every answer and override.
It never changes a setting by itself: you run the suggested command (in
another terminal, or here when offered) and choose Recheck or Proceed.

Ends by creating the session folder, saving environment.json (OS, kernel,
firmware, Python and package versions; see environment.py) and recording an
idle baseline. The session folder is:
    raspberry_pi_5/results/<date>_<time>_<label>_<components>_<N>x<M>s/
Stage 2 is then:  python3 raspberry_pi_5/measure.py --session <that folder>

Checks are listed in profile_pi5.json; see GUIDE.md for the full workflow.
"""

import argparse
import getpass
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import time
from datetime import datetime

import psutil

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

from common.csvtools import PeriodicCsvWriter  # noqa: E402
from common.session import write_json  # noqa: E402
from common.timefmt import anchor, now_iso  # noqa: E402
from common.ui import ask, ask_letter, ask_multi, ask_yes_no, heading, print, progress  # noqa: E402,A004
import environment  # noqa: E402
import platform_monitor as pm  # noqa: E402
import power_capture  # noqa: E402

PROFILE_PATH = os.path.join(HERE, "profile_pi5.json")
RESULTS_DIR = os.path.join(HERE, "results")
BOOT_CONFIGS = ("/boot/firmware/config.txt", "/boot/config.txt")
TOTAL_STEPS = 8


def load_profile():
    import json
    with open(PROFILE_PATH) as f:
        return json.load(f)


def read_model():
    try:
        with open("/proc/device-tree/model") as f:
            return f.read().strip("\x00\n ")
    except OSError:
        return None


# ---------------------------------------------------------------- readers ---

def read_boot_config_pcie_gen():
    """'3' or '2' from dtparam=pciex1_gen=N in the boot config, '2 (default)' if
    not set, None if no boot config is readable."""
    for path in BOOT_CONFIGS:
        try:
            with open(path) as f:
                lines = f.readlines()
        except OSError:
            continue
        gen = None
        for line in lines:
            line = line.split("#", 1)[0].strip()
            m = re.search(r"pciex1_gen\s*=\s*(\d)", line)
            if line.startswith("dtparam") and m:
                gen = m.group(1)
        return gen or "2 (default)"
    return None


READERS = {
    "governors": lambda: [g for g in pm.read_governors() if g is not None] or None,
    "swap_percent": lambda: psutil.swap_memory().percent,
    "throttled": pm.read_throttled,
    "boot_config_pcie_gen": read_boot_config_pcie_gen,
}


def evaluate(check, value):
    if value is None:
        return None
    if check["read"] == "governors":
        return all(g == check["expected"] for g in value)
    if "expected_max" in check:
        return value <= check["expected_max"]
    return str(value) == str(check["expected"])


def show_value(check, value):
    if check["read"] == "governors" and value:
        return " ".join(value) if len(set(value)) > 1 else f"{value[0]} x{len(value)}"
    if check["read"] == "swap_percent":
        return f"{value}%"
    return str(value)


def applies(check, components):
    cond = check.get("applies_when", "always")
    if cond == "always":
        return True
    if ":" in cond:
        comp, option = cond.split(":", 1)
        return components.get(comp) and components.get(f"{comp}_connection") == option
    return bool(components.get(cond))


# ------------------------------------------------------------------ steps ---

def step_components(profile):
    heading(f"[1/{TOTAL_STEPS}] What does your pipeline use besides the Pi 5 CPU?")
    comps = profile["components"]
    picks = ask_multi("Your choice", [c["label"] for c in comps])
    chosen = {c["id"]: (i in picks) for i, c in enumerate(comps)}
    for i, c in enumerate(comps):
        if i in picks and c.get("options"):
            print(f"  {c['ask']}")
            for j, opt in enumerate(c["options"], 1):
                print(f"    {j}) {opt}")
            k = ask("  Your choice", 1, int, lambda v: None if 1 <= v <= len(c["options"]) else "Out of range")
            chosen[f"{c['id']}_connection"] = c["options"][k - 1]
    if chosen.get("accelerator"):
        print("  → This script does not monitor the accelerator itself. Log its metrics with your own script,")
        print("    using datetime.now().isoformat() timestamps, and merge that CSV later with merge_runs.py.")
    if chosen.get("power_meter"):
        check_power_meter(chosen)
    return chosen


def check_power_meter(chosen):
    print("  → Power meter: logged automatically next to the idle baseline and every run (power.csv).")
    while True:
        print("    Looking for the ESP32 over Bluetooth...")
        found = power_capture.scan()
        if found:
            print("    Found ✓")
            chosen["power_meter_found_at_setup"] = True
            return
        if found is None:
            print("    The check could not run. Is bleak installed?  sudo apt install python3-bleak")
        else:
            print("    Not found. Is the ESP32 powered on and within range?")
        choice = ask_letter("    ", {"r": "Recheck", "w": "Continue without the power meter",
                                     "p": "Proceed anyway (each run will try again)"})
        if choice == "w":
            chosen["power_meter"] = False
            return
        if choice == "p":
            chosen["power_meter_found_at_setup"] = False
            return


def run_check(title, check, components, log):
    heading(title)
    if not applies(check, components):
        print(f"  Skipped (applies only when: {check['applies_when']}).")
        log.append({"id": check["id"], "status": "skipped"})
        return
    print(f"  Why: {check['why']}")
    while True:
        value = READERS[check["read"]]()
        ok = evaluate(check, value)
        expected = check.get("expected", f"<= {check.get('expected_max')}")
        if ok is None:
            print(f"  Could not read this automatically on this system (expected: {expected}).")
            print(f"  To set it: {check['fix']}")
            confirmed = ask_yes_no("  Have you confirmed it is set correctly?", False)
            log.append({"id": check["id"], "read": None, "expected": expected,
                        "status": "confirmed_by_user" if confirmed else "unconfirmed"})
            return
        if ok:
            print(f"  Read: {show_value(check, value)}   ✓")
            log.append({"id": check["id"], "read": value, "expected": expected, "status": "pass"})
            return
        print(f"  Read: {show_value(check, value)}   ✗ expected: {expected}")
        print(f"  Run this (in another terminal, or after this script):\n     {check['fix']}")
        if ask_letter("  ", {"r": "Recheck", "p": "Proceed anyway"}) == "p":
            log.append({"id": check["id"], "read": value, "expected": expected, "status": "overridden"})
            return


def sample_processes(seconds):
    """CPU% of every process over `seconds`, using one cached Process object per
    PID (psutil's cpu_percent needs an earlier call on the same object)."""
    procs = {}
    for p in psutil.process_iter(["name", "ppid", "username"]):
        try:
            p.cpu_percent()
            procs[p.pid] = p
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    time.sleep(seconds)
    rows = []
    for pid, p in procs.items():
        try:
            rows.append({"pid": pid, "name": p.info["name"] or "?", "ppid": p.info["ppid"],
                         "user": p.info["username"], "cpu": p.cpu_percent()})
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return rows


def own_tree_pids():
    me = psutil.Process(os.getpid())
    pids = {me.pid}
    try:
        for parent in me.parents():
            pids.add(parent.pid)
    except psutil.Error:
        pass
    return pids


def classify(row, cfg, mine):
    if row["pid"] in mine:
        return "self"
    if row["pid"] == 2 or row["ppid"] == 2 or row["name"].startswith(("kworker", "ksoftirqd", "migration", "rcu_")):
        return "system"
    for cat in ("remote_access", "desktop_session", "system"):
        if row["name"] in cfg[cat]:
            return cat
    return "other"


def service_active(name):
    if not shutil.which("systemctl"):
        return None
    r = subprocess.run(["systemctl", "is-active", name], capture_output=True, text=True)
    return r.stdout.strip() == "active"


def step_background(profile, components, record):
    heading(f"[4/{TOTAL_STEPS}] Background processes")
    cfg = profile["background_processes"]
    threshold = cfg["cpu_threshold_percent"]
    me = getpass.getuser()
    while True:
        print(f"  Sampling all processes for {cfg['sample_seconds']} s...")
        rows = sample_processes(cfg["sample_seconds"])
        mine = own_tree_pids()
        groups = {}
        for r in rows:
            groups.setdefault(classify(r, cfg, mine), []).append(r)

        def show(cat, title, note):
            items = sorted(groups.get(cat, []), key=lambda r: -r["cpu"])
            if not items:
                return
            total = sum(r["cpu"] for r in items)
            print(f"  KEPT, {title} ({total:.1f}% CPU in total){note}")
            for r in items[:6]:
                print(f"     {r['name']:<22} PID {r['pid']:<7} {r['cpu']:.1f}%")
            if len(items) > 6:
                print(f"     ... and {len(items) - 6} more")

        show("remote_access", "needed to control the device", " - treated as a constant, measured in the idle baseline")
        display_note = "" if components.get("display") else \
            " - your pipeline has no display output; to remove this load, boot to console instead (see GUIDE.md)"
        show("desktop_session", "desktop session", display_note)
        system = groups.get("system", [])
        print(f"  KEPT, system services and kernel threads: {len(system)} processes, "
              f"{sum(r['cpu'] for r in system):.1f}% CPU in total")

        busy = sorted((r for r in groups.get("other", []) if r["cpu"] >= threshold), key=lambda r: -r["cpu"])
        quiet = len(groups.get("other", [])) - len(busy)
        services = []
        for s in cfg["optional_services"]:
            needed = s["needed_with"] or []
            needed = [needed] if isinstance(needed, str) else needed
            if any(components.get(n) for n in needed):
                continue
            if service_active(s["service"]):
                services.append(s["service"])

        if busy:
            print(f"  CLOSE, not needed during measurement (above {threshold}% CPU):")
            for r in busy:
                print(f"     {r['name']:<22} PID {r['pid']:<7} {r['cpu']:.1f}%   (user {r['user']})")
            print(f"     Command:  kill {' '.join(str(r['pid']) for r in busy)}")
        else:
            print(f"  Nothing else above {threshold}% CPU ✓  ({quiet} other idle processes left alone)")
        if services:
            print("  OPTIONAL, services this experiment does not use:")
            for s in services:
                print(f"     {s:<22} Command: sudo systemctl stop {s}")

        if not busy:
            record["background"] = {"closed_or_left": [], "optional_services_running": services,
                                    "kept_remote": sorted({r['name'] for r in groups.get('remote_access', [])}),
                                    "kept_desktop": sorted({r['name'] for r in groups.get('desktop_session', [])}),
                                    "status": "pass"}
            return
        letters = {"r": "Recheck after closing them yourself", "p": "Proceed anyway"}
        own = [r for r in busy if r["user"] == me]
        if own:
            letters = {"k": f"Close my {len(own)} listed app(s) now", **letters}
        choice = ask_letter("  ", letters)
        if choice == "k":
            for r in own:
                try:
                    os.kill(r["pid"], signal.SIGTERM)
                    print(f"     sent SIGTERM to {r['name']} (PID {r['pid']})")
                except OSError as e:
                    print(f"     could not close {r['name']} (PID {r['pid']}): {e}")
            time.sleep(2)
        elif choice == "p":
            record["background"] = {"left_running": [f"{r['name']} ({r['pid']})" for r in busy],
                                    "optional_services_running": services, "status": "overridden"}
            return


def step_workload():
    heading(f"[5/{TOTAL_STEPS}] Workload to run")
    print("  Give the path of your .py file, or of a .sh script that starts all the processes you need.")

    def exists(p):
        return None if os.path.isfile(os.path.expanduser(p)) else "File not found."
    path = os.path.abspath(os.path.expanduser(ask("  Path", None, str, exists)))
    w = {"path": path, "cwd": os.path.dirname(path)}
    if path.endswith(".py"):
        w["type"] = "python"
        w["interpreter"] = ask("  Python to use (or the path to your venv's python)", "python3")
    elif path.endswith(".sh"):
        w["type"] = "bash"
    else:
        w["type"] = "executable"
        if not os.access(path, os.X_OK):
            print("  Note: this file is not executable; run 'chmod +x' on it before measuring.")
    w["args"] = shlex.split(ask("  Extra arguments (optional)", ""))
    print(f"  → It will run from {w['cwd']}/ so relative paths in your script still work.")
    print("  → Core pinning of the workload is up to you, inside your script (see GUIDE.md).")
    return w


def step_profiler_core(profile):
    heading(f"[6/{TOTAL_STEPS}] Core for the profiler")
    n = psutil.cpu_count()
    print("  The profiler pins only itself to this core. Your workload is not pinned by this tool.")
    return ask(f"  Core (0-{n - 1})", profile["defaults"]["profiler_core"], int,
               lambda v: None if 0 <= v < n else f"Choose a core between 0 and {n - 1}")


def step_measurement(profile):
    heading(f"[7/{TOTAL_STEPS}] Measurement settings")
    d = profile["defaults"]
    allowed = [m for m in pm.PlatformSampler.METRICS if m not in ("process_mem", "threads")]

    def valid_metrics(text):
        bad = [m for m in text.split() if m not in allowed]
        return f"Unknown: {bad}. Choose from: {' '.join(allowed)}" if bad else None
    metrics = ask("  Platform metrics", " ".join(d["metrics"]), str, valid_metrics).split()
    if ask_yes_no("  Also record the workload's own CPU, RAM and thread count?", True):
        metrics += ["process_mem", "threads"]
    pos = lambda v: None if v > 0 else "Must be greater than 0"  # noqa: E731
    return {
        "metrics": metrics,
        "interval_s": ask("  Sampling interval (s)", d["interval_s"], float, pos),
        "warmup_s": ask("  Warm-up before measuring (s)", d["warmup_s"], int, lambda v: None if v >= 0 else "Must be 0 or more"),
        "measure_s": ask("  Measurement length (s)", d["measure_s"], int, pos),
        "repetitions": ask("  Repetitions", d["repetitions"], int, pos),
        "temp_limit_c": ask("  Start-temperature limit (°C)", d["temp_limit_c"], float, pos),
        "flush_every_s": d["flush_every_s"],
        "stop_grace_s": d["stop_grace_s"],
    }


def step_requirements():
    heading(f"[8/{TOTAL_STEPS}] Your workload's own CSV (checklist and code template: GUIDE.md, section A4)")
    print("  • Write a timestamp column with datetime.now().isoformat() on every row.")
    print("    This is the only link used to merge it with the platform CSVs.")
    print("  • Save the CSV when the process is stopped: measure.py sends SIGINT, like Ctrl+C.")
    print("    This needs a try / except KeyboardInterrupt / finally around your main loop (template in GUIDE.md).")
    print("  • Never overwrite an earlier run's file: use a new name per run, or append to one file.")
    print("    measure.py sets PROFILER_RUN (1, 2, 3...) and PROFILER_SESSION for your script to use.")
    while not ask_yes_no("  Done?", False):
        print("  Please update your script first (GUIDE.md has a template), then answer y.")


def short_components(components):
    parts = ["cpu"]
    for key, short in (("camera", "camera"), ("display", "hdmi"), ("network_output", "net"),
                       ("power_meter", "power"), ("bluetooth_device", "bt")):
        if components.get(key):
            parts.append(short)
    if components.get("accelerator"):
        parts.append("accel-" + components.get("accelerator_connection", "other").lower())
    return "_".join(parts)


def record_baseline(session_dir, measurement, seconds, power_meter=False):
    heading("Idle baseline (separate run: nothing but the system should be running)")
    pm.wait_for_start_temperature(measurement["temp_limit_c"], label="Temperature")
    folder = os.path.join(session_dir, "baseline")
    os.makedirs(folder, exist_ok=True)
    power_proc, power_status = None, None
    if power_meter:
        print("  Connecting to the power meter...", end=" ")
        power_proc, power_status = power_capture.start(folder)
        print({"connected": "connected ✓", "searching": "not found yet - still searching during the baseline",
               "failed": "failed - see baseline/power.log"}[power_status])
    metrics = [m for m in measurement["metrics"] if m not in ("process_mem", "threads")]
    sampler = pm.PlatformSampler(metrics, track_self=True)
    wall, mono, anchor_line = anchor()
    writer = PeriodicCsvWriter(os.path.join(session_dir, "baseline", "platform.csv"), sampler.fields(),
                               [anchor_line], measurement["flush_every_s"])
    sampler.prime()
    interval = measurement["interval_s"]
    n = max(1, round(seconds / interval))
    start = time.monotonic()
    for k in range(1, n + 1):
        time.sleep(max(0.0, start + k * interval - time.monotonic()))
        writer.add(sampler.sample(mono))
        writer.maybe_flush()
        progress("Recording", k * interval, n * interval)
    path = writer.close()
    print(f"  Saved: {os.path.relpath(path, HERE)} ({writer.count} samples)")
    out = {"started": wall, "duration_s": seconds, "csv": os.path.relpath(path, session_dir)}
    if power_meter:
        code = power_capture.stop(power_proc)
        out["power"] = power_capture.summary(folder, power_status, code)
        if out["power"]["readings"]:
            print(f"  Saved: {os.path.relpath(os.path.join(folder, 'power.csv'), HERE)} "
                  f"({out['power']['readings']} power readings)")
    return out


def main():
    argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter).parse_args()
    profile = load_profile()
    print("=== Raspberry Pi 5 pre-run check ===")
    model = read_model()
    if model and profile["model_match"] not in model:
        print(f"  This device reports '{model}', not a {profile['platform']}.")
        if not ask_yes_no("  Continue with the Pi 5 checks anyway?", False):
            return
    elif model is None:
        print("  Could not read the device model; assuming Raspberry Pi 5.")

    record = {"schema": 1, "created": now_iso(), "device_model": model, "os": pm.read_os_info(),
              "profile": os.path.basename(PROFILE_PATH), "checks": []}
    components = step_components(profile)
    record["components"] = components

    checks = {c["id"]: c for c in profile["checks"]}
    run_check(f"[2/{TOTAL_STEPS}] {checks['governor']['title']}", checks["governor"], components, record["checks"])
    heading(f"[3/{TOTAL_STEPS}] Other system state")
    for cid in ("swap", "throttle", "pcie_gen"):
        run_check(f"  - {checks[cid]['title']}", checks[cid], components, record["checks"])
    step_background(profile, components, record)
    record["workload"] = step_workload()
    record["profiler_core"] = step_profiler_core(profile)
    record["measurement"] = step_measurement(profile)
    step_requirements()

    heading("Session name")
    label = ask("  Optional label (e.g. model name)", "")
    label = re.sub(r"[^A-Za-z0-9.-]+", "-", label).strip("-")
    m = record["measurement"]
    name = "_".join(p for p in (datetime.now().strftime("%Y-%m-%d_%H%M"), label, short_components(components),
                                f"{m['repetitions']}x{m['measure_s']}s") if p)
    session_dir = os.path.join(RESULTS_DIR, name)
    os.makedirs(session_dir, exist_ok=False)
    record["session_name"] = name
    write_json(os.path.join(session_dir, "session.json"), record)

    heading("Environment record")
    print("  Reading OS, kernel, firmware, boot config, Python and package versions...")
    w = record["workload"]
    env = environment.collect(workload_python=w.get("interpreter"))
    write_json(os.path.join(session_dir, "environment.json"), env)
    print("  Saved: environment.json. Still write down by hand: cooling, ambient temperature, power supply,")
    print("  model version, camera settings and any accelerator runtime (GUIDE.md, section A5).")

    record["baseline"] = record_baseline(session_dir, m, profile["defaults"]["baseline_s"],
                                         power_meter=bool(components.get("power_meter")))
    write_json(os.path.join(session_dir, "session.json"), record)

    overridden = [c["id"] for c in record["checks"] if c["status"] in ("overridden", "unconfirmed")]
    if record.get("background", {}).get("status") == "overridden":
        overridden.append("background")
    print(f"\n=== Session created: {os.path.relpath(session_dir, os.path.dirname(HERE))}/ ===")
    if overridden:
        print(f"  Proceeded despite: {', '.join(overridden)} (recorded in session.json)")
    print("Next (Stage 2):")
    print(f"  python3 raspberry_pi_5/measure.py --session {os.path.relpath(session_dir, os.path.dirname(HERE))}")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nStopped. No session was created unless shown above.")
