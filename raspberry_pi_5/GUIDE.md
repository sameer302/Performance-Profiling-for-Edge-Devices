# Raspberry Pi 5: how to profile a workload

This guide covers the full workflow on a Raspberry Pi 5: preparing the device and your workload, the pre-run check (`setup.py`), the measurement runs (`measure.py`), and the analysis (`../common/`). The reasoning behind each rule is in `../Edge_Device_Experiment_Guidelines.md`; every parameter is explained in `parameters.md`.

The flow in short:

```
python3 raspberry_pi_5/setup.py                         # Stage 1: questions, checks, idle baseline
python3 raspberry_pi_5/measure.py --session <folder>    # Stage 2: N runs of your workload, measured
python3 common/summarize_session.py --session <folder>  # table: every run + mean ± SD
python3 common/merge_runs.py --run <folder>/run_01      # one run: platform + your CSV on one timeline
python3 common/plot_csv.py --csv <folder>/run_01/merged.csv --x elapsed_s --y ... --shade-phases
```

Run all commands from the repository folder (the one containing `common/` and `raspberry_pi_5/`).

---

## 1. Get the code

Only the Pi 5 part and the shared scripts are needed:

```
git clone --filter=blob:none --sparse https://github.com/sameer302/Performance-Profiling-for-Edge-Devices perf
cd perf
git sparse-checkout set common raspberry_pi_5
sudo apt install python3-psutil python3-matplotlib
```

`git clone` creates the `perf` folder itself. Raspberry Pi OS blocks system-wide `pip install`, so the two libraries (`requirements.txt`) are installed with apt.

---

## 2. Before you start: decisions and records that are yours

### a) Operating system

The OS cannot be changed by a script, so choose it before setting up the experiment, based on how your pipeline delivers its result:

| Result is... | Use | Why |
|---|---|---|
| Shown on a screen (HDMI window) | Raspberry Pi OS 64-bit **with desktop** | A window needs a desktop session |
| Sent over the network, or only logged | Raspberry Pi OS **Lite** 64-bit (or boot the desktop image to console) | No desktop, compositor or panel running in the background |

Details and alternatives: `operating-system.md`. If you use the desktop image without a display output, boot to console (`sudo raspi-config` → System Options → Boot / Auto Login → Console) so the desktop is not running during measurement.

### b) Environment record

Write these down once per session, in a text file next to the session folder. They are needed to reproduce or explain a result.

- OS image and version (`cat /etc/os-release`), kernel (`uname -a`), firmware and bootloader (`vcgencmd version`, `sudo rpi-eeprom-update`)
- Python version and the versions of every package your workload uses (`pip freeze`, `dpkg -l | grep -E "picamera2|libcamera"`)
- Model file, its version and input size
- Accelerator runtime and firmware versions, if any
- Cooling (active cooler, fan, case), ambient temperature, power supply
- Camera module, resolution, frame rate and any camera settings you fixed or left automatic
- How you are connected (keyboard and screen, SSH, Tailscale, VNC)
- Storage (SD card model or SSD)

---

## 3. Prepare your workload

`measure.py` starts your workload itself, once per run. Give `setup.py` either:

- the path of a **`.py` file** (you can name the Python to use, e.g. your venv's `.venv/bin/python`), or
- the path of a **`.sh` script** that starts everything your pipeline needs. Use this when there is more than one process, or when you want to set core pinning, thread counts or environment variables.

It runs from the file's own folder, so relative paths inside your code keep working.

### a) What your inference script must do

1. **Write a `timestamp` column with `datetime.now().isoformat()` on every row** (one row per frame or per result). This ISO timestamp is the only link used to merge your CSV with the platform CSVs. Your other columns are up to you (e.g. `fps`, `cycle_time_ms`, `e2e_latency_ms`).
2. **Save the CSV when it is stopped.** `measure.py` stops the workload with SIGINT (the same signal as Ctrl+C). Put these two lines at the start of your script, so both SIGINT and SIGTERM raise `KeyboardInterrupt` and your `finally:` block writes the file:
   ```python
   import signal
   signal.signal(signal.SIGINT, signal.default_int_handler)
   signal.signal(signal.SIGTERM, signal.default_int_handler)
   ```
   The first line matters when your `.sh` script starts the Python process in the background with `&`: bash makes background processes ignore SIGINT unless the program re-enables it.
3. **Never overwrite an earlier run's file.** Either put the start time or the run number in the file name, or append to one file. `measure.py` sets these environment variables for your workload:

   | Variable | Value |
   |---|---|
   | `PROFILER_RUN` | 1, 2, 3, ... |
   | `PROFILER_SESSION` | full path of the session folder |
   | `PROFILER_RUN_DIR` | full path of this run's folder |

   You may save your CSV anywhere; the analysis scripts ask for its path.

`examples/dummy_workload.py` does all three and can be used as a template. It also lets you test the whole flow without a camera or model.

### b) Core pinning (your choice)

The profiler pins **only itself** to one core (chosen in `setup.py`, default core 0). Your workload starts with all cores allowed, and how it uses them is part of your experiment. Pin it inside your `.sh` script, for example:

```bash
exec taskset -c 1-3 python3 infer.py              # leave core 0 to the profiler
exec taskset -c 0-3 python3 infer.py              # use all four cores
taskset -c 1 python3 capture.py &                 # separate stages on separate cores
taskset -c 2-3 python3 infer.py
```

A process started by your script keeps the cores it was given, and so do its threads and child processes. If your workload shares the profiler's core, the profiler's own load is logged as `profiler_cpu_percent` so you can see its share. The cores actually allowed for every process of your workload are recorded in each run's `run_meta.json`.

### c) Thread counts (your choice)

Libraries such as PyTorch, ONNX Runtime and OpenCV often start one worker thread per core of the whole machine, even when the process is pinned to fewer cores. Whether to match them is part of your experiment. Common settings, in your `.sh` script or code:

```bash
export OMP_NUM_THREADS=3
```
```python
torch.set_num_threads(3)
cv2.setNumThreads(3)
```

### d) Showing a window on the HDMI screen when started over SSH

A process started from an SSH session does not know which screen to use. Set it in your `.sh` script, usually `export DISPLAY=:0` (on the Raspberry Pi OS desktop this works for OpenCV windows through Xwayland). Test the script by hand once before measuring.

### e) External hardware (accelerators, power meters)

This tool does not monitor accelerators. Log their metrics with your own script, using the same `datetime.now().isoformat()` timestamps, and add that CSV when merging (section 6). The old `accelerator_monitoring/hailo_npu_monitor.py` will be updated separately.

---

## 4. Stage 1: `setup.py`

```
python3 raspberry_pi_5/setup.py
```

It asks, checks and suggests; it never changes a setting by itself. When something is off it shows the command to run (in another terminal) and lets you **Recheck** or **Proceed anyway**. Every answer and every override is saved in the session's `session.json`.

| Step | What happens |
|---|---|
| 1 | What the pipeline uses besides the CPU: camera, display, network output, external accelerator (and how it connects), Bluetooth device. Later checks depend on this. |
| 2 | CPU governor must be `performance` |
| 3 | Swap use about 0 %, throttle flags `0x0`; PCIe Gen 3 setting only if an accelerator is on PCIe |
| 4 | Background processes, sampled for 3 s and sorted into: kept for remote access (SSH, Tailscale, VNC), kept desktop session, kept system services, and processes to close (above 2 % CPU). Your own apps can be closed from here. Unused optional services (e.g. Bluetooth when no Bluetooth device is used) are listed with a `systemctl stop` command. |
| 5 | Path of your `.py` or `.sh` workload, Python to use, extra arguments |
| 6 | Core for the profiler |
| 7 | Platform metrics, workload process metrics, sampling interval, warm-up, measurement length, repetitions, start-temperature limit (upper limit, default 50 °C) |
| 8 | Confirmation that your script meets section 3a |
| - | Optional label, then the session folder is created and a 60 s **idle baseline** is recorded (after waiting for the temperature limit) |

Remote-access and system processes are not stopped: you need them to use the device. They are treated as a constant, and their cost is visible in the idle baseline.

The session folder is `raspberry_pi_5/results/<date>_<time>_<label>_<components>_<N>x<M>s/`, e.g. `2026-12-08_1412_yolo11n_cpu_camera_hdmi_3x180s`.

---

## 5. Stage 2: `measure.py`

```
python3 raspberry_pi_5/measure.py --session raspberry_pi_5/results/<session>
```

For each of the N runs:

1. Waits until the SoC is at or below the temperature limit (your workload is not running during this wait).
2. Starts your workload from its own folder.
3. Records the platform metrics every interval. The first `warm-up` seconds are marked `warmup` (kept in the CSV, excluded from statistics), then the `measurement` window starts.
4. When the time is up, stops the workload with SIGINT, then SIGTERM after 15 s, then SIGKILL.

A run is kept and marked **stopped early** (shown in the summary, left out of mean ± SD) when:

- you press **Ctrl+C** in the `measure.py` terminal: the run is closed and saved, and you are asked whether to continue with the next run;
- your workload **exits by itself** (crash, window closed): the exit code and the last lines of its output are recorded;
- the device **loses power**: samples are written to disk every 30 s, so `platform.partial.csv` holds the data up to the last write. After rebooting, start a new session with `setup.py`.

Your workload's console output goes to `run_XX/workload.log`.

`measure.py` refuses to run on a session that already has runs, so results are never overwritten.

---

## 6. Analysis

### Summary of the whole session
```
python3 common/summarize_session.py --session raspberry_pi_5/results/<session>
```
It asks for your CSVs (give all of them, in any order; rows are matched to runs by timestamp). For each run it uses the measurement window only and shows the mean, SD and 99th percentile of every numeric column of your CSV, plus CPU per core, workload CPU and RAM, profiler CPU, clock, RAM, SoC temperature and throttling, next to the idle baseline. The last column is mean ± SD over the complete runs. Saved as `session_summary.csv`.

### One run on one timeline
```
python3 common/merge_runs.py --run raspberry_pi_5/results/<session>/run_01
```
It asks for the other CSVs to merge and a short name for each (e.g. `inference`). Your per-frame rows are averaged into the platform's 1-second rows (`inference_fps`, `inference_n` = frames in that second). A `phase` column (`warmup` / `measurement`) is added. Saved as `run_01/merged.csv`.

### Plot
```
python3 common/plot_csv.py --csv raspberry_pi_5/results/<session>/run_01/merged.csv --x elapsed_s \
    --y inference_fps inference_e2e_latency_ms cpu1_percent soc_temp_C --shade-phases
```
One panel per column, warm-up shaded grey. `--overlay` puts columns that share a unit (e.g. `cpu0_percent cpu1_percent`) on one panel.

---

## 7. Session folder

```
results/<session>/
├── session.json            every setup answer, check result and override
├── baseline/platform.csv   idle baseline
├── run_01/
│   ├── platform.csv        platform + workload process metrics (platform.partial.csv if interrupted)
│   ├── markers.json        run_start, measurement_start, measurement_end
│   ├── run_meta.json       status, reason, exit code, temperatures, cores of every process
│   ├── workload.log        your workload's console output
│   └── merged.csv          after merge_runs.py
├── run_02/ ...
└── session_summary.csv     after summarize_session.py
```

`results/` is ignored by git; copy the sessions you want to keep elsewhere.

---

## 8. Test the flow without a camera or model

In `setup.py`, give `raspberry_pi_5/examples/run_dummy.sh` (pins the dummy to cores 1-3) or `raspberry_pi_5/examples/dummy_workload.py` as the workload, with short times (warm-up 5 s, measurement 20 s, 2 repetitions). The dummy writes `fps`, `cycle_time_ms` and `e2e_latency_ms` to `raspberry_pi_5/examples/logs/`.
