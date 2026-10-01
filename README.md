# performance-analysis

Platform performance profiling toolkit for Raspberry Pi 5. This file is just the how-to — see **Further reading** below for the reasoning behind it.

## Setup

```bash
pip install psutil matplotlib
```

For the power rig only:
```bash
cd raspberry_pi_5/current_measurement
python3 -m venv ble_env
./ble_env/bin/pip install bleak
```

## What's in `raspberry_pi_5/`

| Script | Purpose |
|---|---|
| `platform_monitor.py` | CPU, memory, thermal, I/O metrics |
| `current_measurement/power_monitor.py` | External ESP32+INA260 power/current/voltage over BLE |
| `accelerator_monitoring/hailo_npu_monitor.py` | Hailo NPU accelerator metrics |
| `run_experiment.py` | Runs the above together for one experiment |
| `merge_runs.py` | Merges the resulting CSVs by timestamp |
| `plot_csv.py` | Plots chosen columns from any CSV |

Each monitoring script can also be run standalone — see `--help` on any of them.

## Quick start

**1. Pick which scripts to run**, in a config file (`raspberry_pi_5/experiment_config.json` is the default/template):
```json
{
  "scripts": {
    "platform": {"cmd": "python3 platform_monitor.py --cpu --freq --temp --throttle --memory --swap --voltage --disk --network"},
    "power": {"cmd": "current_measurement/ble_env/bin/python3 current_measurement/power_monitor.py"}
  }
}
```

**2. Run the experiment** (from `raspberry_pi_5/`):
```bash
python3 run_experiment.py \
  --config experiment_config.json \
  --out-dir runs/<name> \
  --baseline-duration 60 --workload-duration 600 --post-duration 60 \
  --workload-cmd "python3 my_inference.py --out {out_dir}/workload.csv --duration 600"
```
- `{out_dir}` in `--workload-cmd` is replaced with the run folder's path, so your workload's own CSV lands alongside the others.
- Omit `--workload-cmd` to run the workload yourself manually — the orchestrator will tell you when to start/stop it.
- Respond to the pre-flight prompt if it flags anything (CPU governor, temperature, etc.).

**3. Merge the CSVs**, once you've checked what's in the run folder:
```bash
python3 merge_runs.py --run-dir runs/<name>
```
Produces `runs/<name>/merged.csv`, with a `phase` column (`baseline`/`workload`/`post`).

**4. Plot whatever you want to look at:**
```bash
python3 plot_csv.py --csv runs/<name>/merged.csv --x elapsed_s --y soc_temp_C cpu0_percent
```

## Notes

- All profiling scripts use the same ISO timestamp format — required for merging to work.
- To pin anything to specific CPU cores, prefix the command with `taskset -c <cores>` in the config or `--workload-cmd`.
- The power rig (`power_monitor.py`) requires the ESP32+INA260 device powered on and within BLE range.

## Further reading

This README only covers *how* to run things. For *why* — measurement methodology, experiment protocol, what each parameter means and how it's measured, and the reasoning behind design decisions in these scripts — see:
- **`Edge_Device_Experiment_Guidelines.md`** — general experiment protocol (clean environment, warm-up, CPU governor, timestamp correlation, running multiple scripts together, etc.)
- **`raspberry_pi_5/parameters.md`** — every platform/accelerator/power parameter: what it is, why it's measured, how, and its known thresholds
