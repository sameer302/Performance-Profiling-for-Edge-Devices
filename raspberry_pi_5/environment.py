#!/usr/bin/env python3
"""
Records the software and system environment of a Raspberry Pi 5 to a JSON file:
OS image and version, kernel, firmware and bootloader, boot config, CPU, RAM
and swap, storage, cameras seen by the system, Python and package versions
(for the profiler and for the workload's own Python), and the profiler's git
commit.

setup.py runs this automatically and saves '<session>/environment.json'.
It can also be run on its own:

    python3 raspberry_pi_5/environment.py --out my_environment.json
    python3 raspberry_pi_5/environment.py --workload-python ~/app/.venv/bin/python

It only reads information; nothing is changed. Anything that cannot be read
(e.g. vcgencmd missing) is stored as null. Things a script cannot know, such
as the cooling setup, ambient temperature, model version or accelerator
runtime, still have to be written down by hand (GUIDE.md, section A5).
"""

import argparse
import json
import os
import platform
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, REPO)

from common.timefmt import now_iso  # noqa: E402

# Debian packages worth recording for camera and vision pipelines (glob patterns).
DPKG_PATTERNS = ["python3-picamera2", "rpicam-apps*", "libcamera*", "python3-libcamera", "python3-opencv",
                 "python3-numpy", "python3-psutil", "python3-matplotlib", "hailo*", "python3-hailort*"]


def run(cmd, timeout=10):
    """stdout of a command (stripped), or None if it is missing or fails."""
    if not shutil.which(cmd[0]):
        return None
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired):
        return None
    out = (r.stdout or "").strip() or (r.stderr or "").strip()
    return out if out else None


def read_file(path):
    try:
        with open(path) as f:
            return f.read().strip("\x00\n ")
    except OSError:
        return None


def os_release():
    info = {}
    text = read_file("/etc/os-release") or ""
    for line in text.splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            info[k] = v.strip('"')
    return {k: info.get(k) for k in ("PRETTY_NAME", "VERSION_ID", "VERSION_CODENAME")}


def boot_config():
    for path in ("/boot/firmware/config.txt", "/boot/config.txt"):
        text = read_file(path)
        if text is not None:
            lines = [l.strip() for l in text.splitlines() if l.strip() and not l.strip().startswith("#")]
            return {"path": path, "active_lines": lines}
    return None


def cpu_info():
    n = os.cpu_count()
    gov = [read_file(f"/sys/devices/system/cpu/cpu{i}/cpufreq/scaling_governor") for i in range(n)]
    max_khz = read_file("/sys/devices/system/cpu/cpu0/cpufreq/cpuinfo_max_freq")
    return {"cores": n, "max_freq_MHz": int(max_khz) / 1000 if max_khz else None, "governors": gov}


def memory_info():
    try:
        import psutil
        vm, sw = psutil.virtual_memory(), psutil.swap_memory()
        totals = {"ram_total_MB": round(vm.total / 1e6, 1), "swap_total_MB": round(sw.total / 1e6, 1)}
    except ImportError:
        totals = {}
    totals["free_h"] = run(["free", "-h"])
    return totals


def python_info(executable):
    """Version and package list of a Python interpreter (the profiler's or the workload's)."""
    if executable == sys.executable:
        version = sys.version.split()[0]
    else:
        version = run([executable, "-c", "import sys; print(sys.version.split()[0])"])
    packages = run([executable, "-m", "pip", "list", "--format=freeze", "--disable-pip-version-check"], timeout=60)
    in_venv = run([executable, "-c", "import sys; print(sys.prefix != sys.base_prefix)"])
    return {"executable": executable, "version": version, "virtualenv": in_venv == "True",
            "pip_packages": packages.splitlines() if packages and "==" in packages else None}


def profiler_libraries():
    out = {}
    for name in ("psutil", "matplotlib"):
        try:
            mod = __import__(name)
            out[name] = {"version": getattr(mod, "__version__", None), "path": os.path.dirname(mod.__file__)}
        except ImportError:
            out[name] = None
    return out


def dpkg_versions():
    text = run(["dpkg-query", "-W", "-f=${db:Status-Abbrev}|${Package}=${Version}\\n"] + DPKG_PATTERNS)
    if not text:
        return None
    # keep installed packages only ('ii'); patterns with no match print an error line instead
    return [l.split("|", 1)[1] for l in text.splitlines() if l.startswith("ii") and "|" in l]


def git_commit():
    commit = run(["git", "-C", REPO, "rev-parse", "HEAD"])
    if not commit or " " in commit:
        return None
    dirty = run(["git", "-C", REPO, "status", "--porcelain", "--untracked-files=no"])
    return {"commit": commit, "uncommitted_changes": bool(dirty)}


def collect(workload_python=None, with_cameras=True):
    env = {
        "captured_at": now_iso(),
        "hostname": platform.node(),
        "device_model": read_file("/proc/device-tree/model"),
        "os": os_release(),
        "pi_os_image": (read_file("/etc/rpi-issue") or "").splitlines()[0] if read_file("/etc/rpi-issue") else None,
        "kernel": platform.release(),
        "uname": " ".join(platform.uname()),
        "userspace_bits": run(["getconf", "LONG_BIT"]),
        "firmware": run(["vcgencmd", "version"]),
        "bootloader": run(["vcgencmd", "bootloader_version"]),
        "throttled_now": run(["vcgencmd", "get_throttled"]),
        "boot_config": boot_config(),
        "cpu": cpu_info(),
        "memory": memory_info(),
        "storage": {"root_fs": run(["df", "-h", "/"]), "disks": run(["lsblk", "-dno", "NAME,MODEL,SIZE,TYPE"])},
        "uptime": run(["uptime", "-p"]),
        "profiler_python": python_info(sys.executable),
        "profiler_libraries": profiler_libraries(),
        "dpkg_packages": dpkg_versions(),
        "profiler_git": git_commit(),
    }
    if workload_python:
        exe = shutil.which(workload_python) or workload_python
        if os.path.realpath(exe) != os.path.realpath(sys.executable):
            env["workload_python"] = python_info(exe)
    if with_cameras:
        env["cameras"] = run(["rpicam-hello", "--list-cameras"], timeout=15)
    return env


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--out", default="environment.json", help="Output JSON (default: ./environment.json)")
    p.add_argument("--workload-python", default=None,
                   help="Python used by your workload (e.g. a venv's bin/python), to record its packages too")
    p.add_argument("--no-cameras", action="store_true", help="Skip 'rpicam-hello --list-cameras'")
    args = p.parse_args()
    env = collect(args.workload_python, not args.no_cameras)
    with open(args.out, "w") as f:
        json.dump(env, f, indent=2)
    print(f"Environment saved: {args.out}")


if __name__ == "__main__":
    main()
