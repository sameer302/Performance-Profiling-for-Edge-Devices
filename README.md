# performance-analysis

Platform performance profiling toolkit for edge devices. Currently Raspberry Pi 5. This file is just the how-to; see **Further reading** below for the reasoning behind it.

## Layout

| Folder | What it holds |
|---|---|
| `common/` | Shared by every device: timestamp format, session folders, merging, summary, plotting |
| `raspberry_pi_5/` | Pi 5 checks (`profile_pi5.json`), `setup.py`, `measure.py`, monitors, `GUIDE.md` |

Other devices (Jetson, ESP32, ...) will get their own folder next to `raspberry_pi_5/` and reuse `common/`.

## Setup (Pi 5)

```bash
git clone --filter=blob:none --sparse https://github.com/sameer302/Performance-Profiling-for-Edge-Devices perf
cd perf
git sparse-checkout set common raspberry_pi_5
sudo apt install python3-psutil python3-matplotlib     # requirements.txt; Pi OS blocks system-wide pip
```

For the external power meter only:
```bash
sudo apt install python3-bleak
```

## Quick start (Pi 5)

Full walkthrough: **`raspberry_pi_5/GUIDE.md`**. Part A has the checklists (OS, device, what your inference script must do); Part B is the step-by-step profiling.

```bash
python3 raspberry_pi_5/setup.py                         # Stage 1: questions, checks, idle baseline -> creates a session folder
python3 raspberry_pi_5/measure.py --session raspberry_pi_5/results/<session>   # Stage 2: N measured runs of your workload
python3 common/summarize_session.py --session raspberry_pi_5/results/<session> # every run + mean ± SD
python3 common/merge_runs.py --run raspberry_pi_5/results/<session>/run_01     # one run, platform + your CSV
python3 common/plot_csv.py --csv raspberry_pi_5/results/<session>/run_01/merged.csv \
    --x elapsed_s --y inference_fps cpu1_percent soc_temp_C --shade-phases
```

Your workload's own CSV only needs a `timestamp` column written with `datetime.now().isoformat()`; that is how it is merged with the platform CSVs.

## What's in `raspberry_pi_5/`

| Script | Purpose |
|---|---|
| `setup.py` | Stage 1: pre-run checks (ask, check, suggest), session folder, environment record, idle baseline |
| `measure.py` | Stage 2: runs your workload N times with warm-up, temperature limit and platform logging |
| `profile_pi5.json` | The list of Pi 5 checks and when each one applies |
| `environment.py` | Records OS, kernel, firmware, boot config, Python and package versions to `environment.json` (run by `setup.py`, or on its own) |
| `platform_monitor.py` | CPU, memory, thermal, I/O metrics (used by `measure.py`; also runs standalone) |
| `examples/` | Dummy workload and launcher script, for testing and as a template |
| `current_measurement/power_monitor.py` | External ESP32+INA260 power/current/voltage over BLE; started by `setup.py`/`measure.py` when the power meter is chosen, or run on its own |
| `power_capture.py` | Starts/stops the power logger next to the baseline and each run |
| `accelerator_monitoring/hailo_npu_monitor.py` | Hailo NPU accelerator metrics (to be updated) |
| `run_experiment.py` | Older orchestrator (baseline/workload/post in one recording), kept for existing runs |

## What's in `common/`

| Script | Purpose |
|---|---|
| `merge_runs.py` | Merges one run's CSVs on the platform timeline by ISO timestamp; adds a `phase` column |
| `summarize_session.py` | Summary table for a session: idle baseline, each run, mean ± SD over complete runs |
| `plot_csv.py` | One panel per chosen column, optional phase shading |
| `timefmt.py`, `csvtools.py`, `session.py`, `ui.py` | Shared helpers |

## Notes

- Every CSV uses the same ISO timestamp format, which is what makes merging work.
- The profiler pins only itself to one core; pinning your workload is up to you (see `GUIDE.md`).
- The power meter (`power_monitor.py`) needs the ESP32+INA260 powered on and within Bluetooth range; if it is not found, runs go on without power data and the logger keeps searching.

## Further reading

- **`raspberry_pi_5/GUIDE.md`**: the step-by-step workflow on the Pi 5
- **`Edge_Device_Experiment_Guidelines.md`**: general experiment protocol (clean environment, warm-up, CPU governor, timestamp correlation, etc.)
- **`raspberry_pi_5/parameters.md`**: every platform/accelerator/power parameter: what it is, why it's measured, how, and its known thresholds
- **`raspberry_pi_5/operating-system.md`**: OS choice for the Pi 5
