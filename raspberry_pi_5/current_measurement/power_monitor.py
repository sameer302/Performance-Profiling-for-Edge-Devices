#!/usr/bin/env python3
"""
External power logger: current, voltage and power of the Pi 5's supply, measured by an
ESP32 + INA260 between the power supply and the Pi, received over Bluetooth LE.

The ESP32 sends one reading about every second ("current_mA,voltage_mV,power_mW").
Each reading is stamped with datetime.now().isoformat() on arrival, the same format as
every other CSV in this project, so it can be merged by timestamp.

measure.py starts this script for every run when the power meter was selected in setup.py
(output: run_XX/power.csv). It also runs on its own:

    python3 raspberry_pi_5/current_measurement/power_monitor.py                 # power_<time>.csv here
    python3 raspberry_pi_5/current_measurement/power_monitor.py --out my.csv --duration 60
    python3 raspberry_pi_5/current_measurement/power_monitor.py --scan-only     # is the ESP32 reachable?

Stop with Ctrl+C / SIGINT / SIGTERM. Rows are written to '<out>.partial.csv' every
--flush-every seconds and renamed to <out> when stopped, so a power cut keeps the data
up to the last write. An existing file is never overwritten.

If the ESP32 is not found it keeps scanning until stopped, and reconnects after a dropped link.
Exit codes: 0 = data logged, 2 = device never found, 3 = connected but no reading received.
Needs the 'bleak' package (Pi OS: sudo apt install python3-bleak).
"""

import argparse
import asyncio
import os
import signal
import sys
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))
from common.csvtools import PeriodicCsvWriter  # noqa: E402
from common.timefmt import anchor, now_iso  # noqa: E402

from bleak import BleakClient, BleakScanner  # noqa: E402

DEVICE_NAME = "ESP32_INA260"
CHARACTERISTIC_UUID = "beb5483e-36e1-4688-b7f5-ea07361b26a8"
FIELDS = ["timestamp", "current_mA", "voltage_mV", "power_mW"]


def log(msg):
    print(f"[{now_iso()}] {msg}", flush=True)


async def find(name, timeout):
    return await BleakScanner.find_device_by_name(name, timeout=timeout)


async def run(args, out_path):
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)
    if args.duration:
        loop.call_later(args.duration, stop.set)

    log(f"Scanning for {args.device}...")
    device = None
    while device is None and not stop.is_set():          # one missed advertisement must not lose the run
        device = await find(args.device, args.scan_timeout)
        if device is None:
            log(f"NOT FOUND yet: {args.device}. Is the ESP32 powered on and in range? Still searching...")
    if device is None:
        log("Stopped before the device was found. No power data recorded.")
        return 2
    log(f"Found {args.device} at {device.address}.")

    wall, mono, anchor_line = anchor()
    writer = PeriodicCsvWriter(out_path, FIELDS, [anchor_line], args.flush_every)
    state = {"bad": 0}

    def on_reading(_sender, data):
        ts = now_iso()
        try:
            current, voltage, power = (float(v) for v in data.decode("utf-8").strip().split(","))
        except (ValueError, UnicodeDecodeError):
            state["bad"] += 1
            log(f"Could not parse reading: {data!r}")
            return
        writer.add({"timestamp": ts, "current_mA": current, "voltage_mV": voltage, "power_mW": power})
        writer.maybe_flush()
        if args.verbose:
            log(f"{current:.2f} mA  {voltage:.2f} mV  {power:.2f} mW")

    try:
        while not stop.is_set():
            lost = asyncio.Event()
            try:
                async with BleakClient(device, disconnected_callback=lambda _c: lost.set()) as client:
                    await client.start_notify(CHARACTERISTIC_UUID, on_reading)
                    log(f"CONNECTED. Logging to {out_path}")
                    waits = {asyncio.ensure_future(stop.wait()), asyncio.ensure_future(lost.wait())}
                    _, pending = await asyncio.wait(waits, return_when=asyncio.FIRST_COMPLETED)
                    for t in pending:
                        t.cancel()
                    if stop.is_set() and client.is_connected:
                        await client.stop_notify(CHARACTERISTIC_UUID)
            except Exception as e:  # noqa: BLE001 - any BLE error: log it and retry
                if not stop.is_set():                    # errors while shutting down are expected
                    log(f"BLE error: {e!r}")
            if not stop.is_set():
                log("DISCONNECTED. Reconnecting in 2 s (readings are missing until then)...")
                try:
                    await asyncio.wait_for(stop.wait(), timeout=2)
                except asyncio.TimeoutError:
                    pass
    finally:
        path = writer.close()
        log(f"Stopped. {writer.count} readings saved to {path}"
            + (f" ({state['bad']} unreadable)" if state["bad"] else ""))
    return 0 if writer.count else 3


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--out", default=None, help="CSV path (default: power_<start time>.csv in the current folder)")
    p.add_argument("--duration", type=float, default=0, help="Stop after this many seconds (0 = until stopped)")
    p.add_argument("--device", default=DEVICE_NAME, help=f"BLE name of the ESP32 (default {DEVICE_NAME})")
    p.add_argument("--scan-timeout", type=float, default=5.0,
                   help="Seconds per scan; the logger keeps scanning until found or stopped (default 5)")
    p.add_argument("--flush-every", type=float, default=30.0, help="Seconds between writes to disk (default 30)")
    p.add_argument("--scan-only", action="store_true", help="Only check that the device can be found")
    p.add_argument("--verbose", action="store_true", help="Print every reading")
    args = p.parse_args()

    if args.scan_only:
        device = asyncio.run(find(args.device, args.scan_timeout))
        print(f"Found {args.device} at {device.address}" if device else f"{args.device} not found")
        sys.exit(0 if device else 2)

    out = os.path.abspath(args.out or f"power_{datetime.now():%Y-%m-%d_%H-%M-%S}.csv")
    if os.path.exists(out):
        p.error(f"{out} already exists; results are never overwritten. Choose another --out.")
    sys.exit(asyncio.run(run(args, out)))


if __name__ == "__main__":
    main()
