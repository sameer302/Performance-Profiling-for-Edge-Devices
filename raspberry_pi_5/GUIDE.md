# Raspberry Pi 5: how to profile a workload

This guide has two parts:

- **Part A, before you start:** checklists for the operating system, the code, the device, your inference script and the environment record. Go through them once.
- **Part B, profiling step by step:** the pre-run check (`setup.py`), the measurement runs (`measure.py`) and the analysis (`../common/`).

The reasoning behind each rule is in `../Edge_Device_Experiment_Guidelines.md`; every measured parameter is explained in `parameters.md`.

The whole flow, once Part A is done:

```
python3 raspberry_pi_5/setup.py                         # Stage 1: questions, checks, environment record, idle baseline
python3 raspberry_pi_5/measure.py --session <folder>    # Stage 2: N runs of your workload, measured
python3 common/summarize_session.py --session <folder>  # table: every run + mean ± SD
python3 common/merge_runs.py --run <folder>/run_01      # one run: platform + your CSV on one timeline
python3 common/plot_csv.py --csv <folder>/run_01/merged.csv --x elapsed_s --y ... --shade-phases
```

Run all commands from the repository folder (the one containing `common/` and `raspberry_pi_5/`).

---

# Part A: Before you start

## A1. Choose the operating system

The OS cannot be changed by a script, so choose it before anything else, based on how your pipeline delivers its result:

| Result is... | Use | Why |
|---|---|---|
| Shown on a screen (HDMI window) | Raspberry Pi OS 64-bit **with desktop** | A window needs a desktop session |
| Sent over the network, or only logged | Raspberry Pi OS **Lite** 64-bit (or boot the desktop image to console) | No desktop, compositor or panel running in the background |

Details and alternatives: `operating-system.md`. If you use the desktop image without a display output, boot to console (`sudo raspi-config` → System Options → Boot / Auto Login → Console) so the desktop is not running during measurement.

## A2. Get the code and install the libraries

Only the Pi 5 part and the shared scripts are needed:

```
git clone --filter=blob:none --sparse https://github.com/sameer302/Performance-Profiling-for-Edge-Devices perf
cd perf
git sparse-checkout set common raspberry_pi_5
sudo apt install python3-psutil python3-matplotlib
sudo apt install python3-bleak        # only for the external power meter (A3)
```

`git clone` creates the `perf` folder itself. Raspberry Pi OS blocks system-wide `pip install`, so the two libraries (`requirements.txt`) are installed with apt. If they are already installed, apt reports "already the newest version" and changes nothing.

## A3. Device checklist

- [ ] Raspberry Pi 5 with a 5 V / 5 A supply (the official 27 W USB-C supply), so the board is not limited by power
- [ ] Active cooling fitted (Active Cooler, or a case with a fan). The start-temperature limit (default 50 °C) assumes it
- [ ] Raspberry Pi OS 64-bit, chosen as in A1. It already includes `python3`, `vcgencmd` (temperature, throttle flags, voltage) and `taskset` (core pinning). On other operating systems those readings are left empty
- [ ] `git` installed (`sudo apt install git` on Lite)
- [ ] `sudo` rights, to run the commands `setup.py` suggests (CPU governor, services)
- [ ] Camera, display and any accelerator already working: this tool does not test hardware
- [ ] A few MB of free storage per session

## A4. Inference script checklist

`measure.py` starts your workload itself, once per run. Give `setup.py` either:

- the path of a **`.py` file** (you can name the Python to use, e.g. your venv's `.venv/bin/python`), or
- the path of a **`.sh` script** that starts everything your pipeline needs. Use this when there is more than one process, or when you want to set core pinning, thread counts or environment variables.

It runs from the file's own folder, so relative paths inside your code keep working.

### Required

- [ ] **Your script writes a `timestamp` column with `datetime.now().isoformat()` on every row** (one row per frame or per result). This ISO timestamp is the only link used to merge your CSV with the platform CSVs. Your other columns are up to you (e.g. `fps`, `cycle_time_ms`, `e2e_latency_ms`).
- [ ] **Your script saves its CSV when it is stopped.** `measure.py` stops the workload with SIGINT, the same signal as pressing Ctrl+C. Your script has to catch that and write its file before exiting. Nothing in this repository does it for you: you add the structure below to your own script. It uses Python's standard `try` / `except` / `finally`, placed around your existing main loop:
   ```python
   import csv, os, signal
   from datetime import datetime

   # 1. Turn both Ctrl+C (SIGINT) and SIGTERM into KeyboardInterrupt
   signal.signal(signal.SIGINT, signal.default_int_handler)
   signal.signal(signal.SIGTERM, signal.default_int_handler)

   run = os.environ.get("PROFILER_RUN", "manual")           # set by measure.py: 1, 2, 3, ...
   path = f"logs/infer_run{run}_{datetime.now():%Y-%m-%d_%H-%M-%S}.csv"
   rows = []                                                # keep rows in memory during the run

   try:
       while True:                                          # 2. your capture -> inference -> display loop
           ...
           rows.append({"timestamp": datetime.now().isoformat(),
                        "fps": fps, "e2e_latency_ms": latency_ms})
   except KeyboardInterrupt:
       pass                                                 # 3. stopped by measure.py or Ctrl+C: go on to save
   finally:
       os.makedirs("logs", exist_ok=True)                   # 4. always runs: write the CSV once
       with open(path, "w", newline="") as f:
           w = csv.DictWriter(f, fieldnames=["timestamp", "fps", "e2e_latency_ms"])
           w.writeheader()
           w.writerows(rows)
   ```
   How it works: when the signal arrives, Python raises `KeyboardInterrupt` inside your loop, the `except` line catches it, and the `finally` block runs and writes the file. The two `signal.signal` lines matter when your `.sh` script starts the Python process in the background with `&`: bash makes background processes ignore SIGINT unless the program re-enables it. `examples/dummy_workload.py` uses exactly this structure.
- [ ] **Your script never overwrites an earlier run's file.** Either put the start time or the run number in the file name (as above), or append to one file. `measure.py` sets these environment variables for your workload:

   | Variable | Value |
   |---|---|
   | `PROFILER_RUN` | 1, 2, 3, ... |
   | `PROFILER_SESSION` | full path of the session folder |
   | `PROFILER_RUN_DIR` | full path of this run's folder |

   You may save your CSV anywhere; the analysis scripts ask for its path.
- [ ] **You have run it by hand once:** start it, press Ctrl+C after a few seconds, and check that the CSV appears with sensible values. This catches display, camera and path problems before they cost a measured run.

`examples/dummy_workload.py` meets all of these and can be used as a template. It also lets you test the whole flow without a camera or model (B5).

### Optional (your choice, part of your experiment)

**Core pinning.** The profiler pins **only itself** to one core (chosen in `setup.py`, default core 0). Your workload starts with all cores allowed, and how it uses them is part of your experiment. Pin it inside your `.sh` script, for example:

```bash
exec taskset -c 1-3 python3 infer.py              # leave core 0 to the profiler
exec taskset -c 0-3 python3 infer.py              # use all four cores
taskset -c 1 python3 capture.py &                 # separate stages on separate cores
taskset -c 2-3 python3 infer.py
```

A process started by your script keeps the cores it was given, and so do its threads and child processes. If your workload shares the profiler's core, the profiler's own load is logged as `profiler_cpu_percent` so you can see its share. The cores actually allowed for every process of your workload are recorded in each run's `run_meta.json`.

**Thread counts.** Libraries such as PyTorch, ONNX Runtime and OpenCV often start one worker thread per core of the whole machine, even when the process is pinned to fewer cores. Whether to match them is part of your experiment. Common settings, in your `.sh` script or code:

```bash
export OMP_NUM_THREADS=3
```
```python
torch.set_num_threads(3)
cv2.setNumThreads(3)
```

**Showing a window on the HDMI screen when started over SSH.** A process started from an SSH session does not know which screen to use. Set it in your `.sh` script, usually `export DISPLAY=:0` (on the Raspberry Pi OS desktop this works for OpenCV windows through Xwayland). Test the script by hand once before measuring.

**External power meter (ESP32 + INA260 over Bluetooth).** Choose it in `setup.py` step 1 and it is logged automatically: `current_measurement/power_monitor.py` runs as its own process next to the idle baseline and every run (`power.csv`, about one reading per second), and `merge_runs.py` and `summarize_session.py` include it without asking. It is a separate process on purpose: Bluetooth readings arrive on the ESP32's schedule, and a missing or dropped connection must not delay or stop the platform sampling. If the ESP32 is not found, the run goes on and the logger keeps searching. It can also run on its own: `python3 raspberry_pi_5/current_measurement/power_monitor.py --out power.csv` (Ctrl+C to stop), or `--scan-only` to check the device can be found.

**External accelerators.** This tool does not monitor accelerators. Log their metrics with your own script, using the same `datetime.now().isoformat()` timestamps, and add that CSV when merging (B3). The old `accelerator_monitoring/hailo_npu_monitor.py` will be updated separately.

**A `.sh` launcher, for reference** (`examples/run_dummy.sh` is a working one):

```bash
#!/usr/bin/env bash
cd "$(dirname "$0")"
export DISPLAY=:0                    # only if the result is shown on HDMI
export OMP_NUM_THREADS=3             # optional
exec taskset -c 1-3 python3 infer.py # 'exec' hands the stop signal straight to Python
```

## A5. Environment record

**Recorded automatically.** `setup.py` saves `environment.json` in every session folder (script: `environment.py`, which you can also run on its own). It contains:

- OS name and version, Raspberry Pi OS image, kernel, 32/64-bit userland
- Firmware and bootloader versions, active lines of `/boot/firmware/config.txt`, throttle flags at that moment
- CPU cores, maximum clock, governor per core; RAM and swap size, `free -h`
- Storage (`df -h /`, disk models), uptime, hostname
- Profiler Python version and its `psutil` / `matplotlib` versions and locations
- Your workload's Python (if you gave one in `setup.py`): version, whether it is a virtual environment, and its `pip list`
- Installed camera and vision packages (Picamera2, libcamera, rpicam-apps, OpenCV, NumPy, Hailo packages if present)
- Cameras seen by the system (`rpicam-hello --list-cameras`)
- The git commit of this profiling repository

To check any of these by hand: `cat /etc/os-release`, `uname -a`, `vcgencmd version`, `sudo rpi-eeprom-update`, `free -h`, `pip freeze`, `dpkg -l | grep -E "picamera2|libcamera"`.

**Write these down by hand**, in a text file next to the session folder. A script cannot know them, and they are needed to reproduce or explain a result:

- Model file, its version and input size
- Accelerator runtime and firmware versions, if any
- Cooling (active cooler, fan, case), ambient temperature, power supply
- Camera module, resolution, frame rate and any camera settings you fixed or left automatic
- How you are connected (keyboard and screen, SSH, Tailscale, VNC)
- Storage (SD card model or SSD), if the disk model above is not clear

---

# Part B: Profiling step by step

## B1. Stage 1: `setup.py`

```
python3 raspberry_pi_5/setup.py
```

It asks, checks and suggests; it never changes a setting by itself. When something is off it shows the command to run (in another terminal) and lets you **Recheck** or **Proceed anyway**. Every answer and every override is saved in the session's `session.json`.

| Step | What happens |
|---|---|
| 1 | What the pipeline uses besides the CPU: camera, display, network output, external accelerator (and how it connects), external power meter, other Bluetooth device. Later checks depend on this. If the power meter is chosen, it checks the ESP32 can be found (Recheck / continue without it / proceed anyway). |
| 2 | CPU governor must be `performance` |
| 3 | Swap use about 0 %, throttle flags `0x0`; PCIe Gen 3 setting only if an accelerator is on PCIe |
| 4 | Background processes, sampled for 3 s and sorted into: kept for remote access (SSH, Tailscale, VNC), kept desktop session, kept system services, and processes to close (above 2 % CPU). Your own apps can be closed from here. Unused optional services (e.g. Bluetooth when neither the power meter nor another Bluetooth device is used) are listed with a `systemctl stop` command. |
| 5 | Path of your `.py` or `.sh` workload, Python to use, extra arguments |
| 6 | Core for the profiler |
| 7 | Platform metrics, workload process metrics, sampling interval, warm-up, measurement length, repetitions, start-temperature limit (upper limit, default 50 °C) |
| 8 | Confirmation that your script meets the A4 checklist |
| - | Optional label; then the session folder is created, `environment.json` is saved (A5) and a 60 s **idle baseline** is recorded (after waiting for the temperature limit), with the power meter if chosen |

Remote-access and system processes are not stopped: you need them to use the device. They are treated as a constant, and their cost is visible in the idle baseline.

The session folder is `raspberry_pi_5/results/<date>_<time>_<label>_<components>_<N>x<M>s/`, e.g. `2026-12-08_1412_yolo11n_cpu_camera_hdmi_3x180s`.

## B2. Stage 2: `measure.py`

```
python3 raspberry_pi_5/measure.py --session raspberry_pi_5/results/<session>
```

For each of the N runs:

1. Waits until the SoC is at or below the temperature limit (your workload is not running during this wait).
2. If the session uses the power meter, starts the power logger and waits up to 20 s for it to connect (if it does not, the run goes on and the logger keeps searching). Then starts your workload from its own folder.
3. Records the platform metrics every interval. The first `warm-up` seconds are marked `warmup` (kept in the CSV, excluded from statistics), then the `measurement` window starts.
4. When the time is up, stops the workload with SIGINT, then SIGTERM after 15 s, then SIGKILL; then stops the power logger. How many power readings were logged, and any disconnects, are recorded in `run_meta.json`.

A run is kept and marked **stopped early** (shown in the summary, left out of mean ± SD) when:

- you press **Ctrl+C** in the `measure.py` terminal: the run is closed and saved, and you are asked whether to continue with the next run;
- your workload **exits by itself** (crash, window closed): the exit code and the last lines of its output are recorded;
- the device **loses power**: samples are written to disk every 30 s, so `platform.partial.csv` holds the data up to the last write. After rebooting, start a new session with `setup.py`.

Your workload's console output goes to `run_XX/workload.log`.

`measure.py` refuses to run on a session that already has runs, so results are never overwritten.

## B3. Analysis

### Summary of the whole session
```
python3 common/summarize_session.py --session raspberry_pi_5/results/<session>
```
It asks for your CSVs (give all of them, in any order; rows are matched to runs by timestamp). For each run it uses the measurement window only and shows the mean, SD and 99th percentile of every numeric column of your CSV, plus CPU per core, workload CPU and RAM, profiler CPU, clock, RAM, SoC temperature and throttling, next to the idle baseline. With the power meter it adds mean, SD and max power, mean current, lowest supply voltage and the energy used in the measurement window (mean power × window length), for the baseline too. The last column is mean ± SD over the complete runs. Saved as `session_summary.csv`.

### One run on one timeline
```
python3 common/merge_runs.py --run raspberry_pi_5/results/<session>/run_01
```
It asks for the other CSVs to merge and a short name for each (e.g. `inference`). Your per-frame rows are averaged into the platform's 1-second rows (`inference_fps`, `inference_n` = frames in that second). The run's `power.csv` is always added when present (`power_current_mA`, `power_voltage_mV`, `power_power_mW`). A `phase` column (`warmup` / `measurement`) is added. Saved as `run_01/merged.csv`.

### Plot
```
python3 common/plot_csv.py --csv raspberry_pi_5/results/<session>/run_01/merged.csv --x elapsed_s \
    --y inference_fps inference_e2e_latency_ms cpu1_percent soc_temp_C --shade-phases
```
One panel per column, warm-up shaded grey. `--overlay` puts columns that share a unit (e.g. `cpu0_percent cpu1_percent`) on one panel.

## B4. Session folder

```
results/<session>/
├── session.json            every setup answer, check result and override
├── environment.json        OS, kernel, firmware, Python and package versions (A5)
├── baseline/platform.csv   idle baseline
├── baseline/power.csv      power meter during the baseline (if used)
├── run_01/
│   ├── platform.csv        platform + workload process metrics (platform.partial.csv if interrupted)
│   ├── markers.json        run_start, measurement_start, measurement_end
│   ├── run_meta.json       status, reason, exit code, temperatures, cores of every process
│   ├── workload.log        your workload's console output
│   ├── power.csv           external power meter: timestamp, current_mA, voltage_mV, power_mW (if used)
│   ├── power.log           the power logger's own output (connects, disconnects)
│   └── merged.csv          after merge_runs.py
├── run_02/ ...
└── session_summary.csv     after summarize_session.py
```

`results/` is ignored by git; copy the sessions you want to keep elsewhere.

## B5. Test the flow without a camera or model

In `setup.py`, give `raspberry_pi_5/examples/run_dummy.sh` (pins the dummy to cores 1-3) or `raspberry_pi_5/examples/dummy_workload.py` as the workload, with short times (warm-up 5 s, measurement 20 s, 2 repetitions). The dummy writes `fps`, `cycle_time_ms` and `e2e_latency_ms` to `raspberry_pi_5/examples/logs/`.
