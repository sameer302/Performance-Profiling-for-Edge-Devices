# General Guidelines for Performance Profiling on Edge Devices

A reference to follow when running any performance benchmarking experiment on an edge device (e.g. Raspberry Pi 5). Add to this as new points come up.

---

## 1. Using dev tools (e.g. Claude Code) on the device

Tools like Claude Code run their inference on remote servers — the local process just reads files, runs commands, and streams to/from the API. Local compute is not a constraint; network is. Fine to install and use on the device in general, but see §2 for why not to run it *during* measurement.

---

## 2. Background processes during measurement

Running things like Claude Code, a browser with tabs open, or other agents in the background will interfere with the device's compute and thermal state, so performance profiling won't be fair. Decide the exact environment to maintain during profiling.

### a) Don't use the "baseline + overhead" approach

I.e. don't measure a baseline with background apps running, then try to subtract that overhead. Inefficient for two reasons:

- **Not reproducible.** You can try to replicate the same tabs/agents, but the compute load and thermal effect they cause won't be the same each time — it's uncontrolled.
- **Not additive.** Any number of processes are all competing for the same fixed resources (e.g. 4 CPU cores). Load doesn't simply add up, so subtracting an "overhead" number gives an error in an unpredictable direction.

### b) Use a clean environment instead

Simple version: **turn off everything else on the device before measuring.**

This can feel unrealistic if the real deployment needs some supplementary process (pre/post-processing, etc.) running alongside the main pipeline — but in that case, treat that process as **part of the pipeline itself**, and turn off everything else.

Also: run multiple repetitions and report mean + standard deviation, not a single number.

**Three-phase structure (a disciplined loop):**
1. **Setup once** — fix the config, cooling, versions, governor.
2. **For each run** — start clean, run the workload, record, then let the device cool back to a known temperature before the next run. Concretely: start every run at or below a fixed upper limit (default **50°C**) with active cooling in place, verified before each run begins — not just "let it cool for a while." An upper limit rather than a range, because an idle Pi 5 with active cooling can sit below 45°C and would never reach a lower bound (seen in this project's own idle runs, about 43°C). Pi 5 begins throttling at 80°C (soft) and 85°C (hard) per Raspberry Pi Ltd.'s own documentation ("Heating and cooling Raspberry Pi 5," raspberrypi.com); starting well below that band gives consistent headroom before any run can drift into throttling territory. The Georgia Southern IEEE 2025 benchmarking paper (IEEE Xplore doc 10971592) reports Pi 5 reaching up to 80°C without active cooling and thermal throttling reducing sustained performance by 10–20% — active cooling plus a fixed starting range is what prevents that from becoming a confound.
3. **Restore** — put the machine back to its starting state so run 5 begins the same way run 1 did.

This ensures measurement isolation and avoids confounds like background OS activity and thermal carry-over between runs.

### c) Different deployment scenarios are a real variable, not noise

The pipeline being profiled can legitimately differ — e.g. one variant displays/renders results, another skips display and sends alerts over network instead. Same capture, same inference, different sink. This is reproducible and realistic, unlike the browser-tabs/background-agents approach.

### d) Remote access is an unavoidable constant, not noise to chase

If experiments are run on a headless device via SSH, Tailscale, or similar remote access, that connection's own baseline traffic (keep-alives, session overhead) cannot be eliminated the way a stray browser tab can — there's no way to control a headless device at all without some connection. Confirmed directly on this project's hardware (2026-09-10): an idle-baseline profiling run still showed small, sporadic network I/O, traced via `ss -tp` to an active SSH session and Tailscale connections, not to any experiment-related process. Document which remote-access method is in use as part of the environment record (§4e), and treat its baseline traffic as an accepted constant — don't try to chase it to zero or read it as a confound.

---

## 3. Does installing applications affect profiling?

No — installing something makes no difference by itself. It's just a binary sitting on storage (SD card), not using CPU or RAM. The only thing that matters is **not running it** during the actual measurement.

---

## 4. Practical controls worth adopting

**a) Measure idle state, don't assume it.**
Do a profiling pass during idle (no workload running) and report that figure — don't just assume idle draw is zero or negligible.

**b) Warm-up and repetition discipline.**
Run some warm-up iterations or discard the first few before measuring, to absorb kernel init, cache population, and allocation overhead — otherwise these affect reproducibility and interpretation. Repeat each experiment configuration more than once, and report mean and standard deviation, not a single number.

**c) The profiler itself adds overhead.**
Use a two-phase design:
- **Light pass** — timestamps only at start and end of the pipeline, so the inference loop is barely disturbed.
- **Heavy pass** — timestamps at each intermediate stage, for detailed insight.

Run the pipeline both instrumented and uninstrumented and report the delta (difference in end-to-end latency caused by profiling itself).

Where possible: use a monotonic clock, write timestamps to a pre-allocated in-memory buffer, and flush to disk only after the run ends. Logging to disk inside the loop is usually what makes instrumentation expensive.

The profiling scripts themselves (`platform_monitor.py`, `measure.py`) make one exception for safety: they append their buffered samples to `<name>.partial.csv` every 30 s and rename it when the run ends. One small write every 30 s does not touch the per-sample loop, and a power cut mid-run still leaves the data up to the last write on disk.

**d) Correlating timestamps across multiple profiling scripts.**
This project runs several separate scripts (common platform script, accelerator script, external power rig) that need to be correlated post-hoc. Two distinct cases, with different solutions:

- **Scripts running on the Pi 5 itself** (common platform script, accelerator/NPU script): these already share the same system wall clock — no drift or clock-domain mismatch between them. Have each script log `datetime.now()` per sample as usual, and additionally record one `(wall_clock_start, time.monotonic())` anchor pair at startup. Use `time.monotonic()` deltas within a script to compute precise elapsed time robust to any system-clock adjustment (e.g. NTP correction) mid-run; correlate *across* scripts simply by joining on nearest wall-clock timestamp — no special alignment procedure needed beyond that.
- **The external power rig (ESP32 + INA260 over BLE):** the receiving script (`power_monitor.py`) already timestamps each reading with the Pi's own `datetime.now()` at the moment the BLE notification is received — so it's nominally on the same clock domain too. The real alignment concern here isn't clock drift, it's **latency between the physical measurement on the ESP32 and the timestamp assigned on receipt** (BLE notification interval, radio latency, buffering) — this delay is small but not zero, and its size should be characterized (or at minimum acknowledged) if sub-second correlation precision matters; at ~1 Hz analysis granularity it's usually safe to treat as noise.
- **Use the same timestamp string format in every script's CSV, not just the same clock.** Sharing a clock domain doesn't help if one script writes `datetime.now().isoformat()` and another writes a custom `strftime` format — a merge script then has to detect and parse multiple formats instead of one. Found the hard way in this project (2026-09-12): `power_monitor.py` originally used a different format than `platform_monitor.py`, only caught when writing the CSV-merging step; fixed by standardizing on `datetime.now().isoformat()` everywhere. Any new profiling script should use that same format from the start.

**e) Document the environment.**
CPU governor, cooling configuration, ambient temperature, OS/kernel version, accelerator runtime and firmware versions, camera driver, etc. Freeze package versions and record them. Also capture a memory/cache snapshot (e.g. `free -h`) before each run, alongside the other environment records — cheap to do, and useful context if a run's numbers look anomalous later.

**f) Write the protocol down before collecting data.**
Workload, metrics, and other relevant details should be decided in advance, including the duration for which the experiment will run.

**g) Look for correlations and explanations.**
Check for correlation between recorded metrics, and try to find the reason behind what's observed for each metric — not just report the numbers.

**h) Choose the OS to match the workload, before starting.**
Decide the operating system based on what the experiment actually needs, not by default. A full desktop OS running headless just adds background load (compositor, desktop services) that competes with the workload and confounds measurement (see §2) — pick the leanest OS that still gives adequate driver/accelerator support for the hardware in use. See `raspberry_pi_5/operating-system.md` for the full comparison and decision factors worked out for this project.

**i) Measure external AI accelerators via their own separate script.**
If the workload uses a dedicated external AI accelerator (e.g. a Hailo NPU), its performance metrics (utilization, chip temperature, core clock) belong in a separate script from the common platform profiling script — run only when that accelerator is actually part of the pipeline being tested, not folded into the main loop. This mirrors how the external power/current rig is already handled: correlate readings across scripts using the shared timestamp-alignment approach (§4d), rather than coupling their sampling loops together. One concrete reason this matters: accelerator monitoring tools (e.g. `hailortcli monitor`) can have their own inherent sampling latency (over a second per read) that would silently slow down a shared loop if merged in — keeping it separate protects the common script's sampling rate. See `raspberry_pi_5/parameters.md` for the specific accelerator parameters this applies to.

**j) Pin the workload to specific CPU cores.**
Without pinning, the OS scheduler is free to migrate the workload process between cores from run to run (and even within a run), which introduces variability of its own — cache invalidation on migration, inconsistent core-to-core scheduling latency — on top of the variability the experiment is actually trying to measure. Fix the workload to specific cores before each run (e.g. `taskset -c <cores> <command>`, or `psutil.Process(pid).cpu_affinity([...])` from a monitoring/launcher script) as part of the "setup once" phase (§2b), and document exactly which cores were used and which were left free (e.g. reserving one core for the OS/logging process itself, pinning the workload to the rest) so the configuration is reproducible run to run.

**k) Language choice for profiling scripts vs. the workload itself.**
Python is a good default for the *profiling* scripts (common platform script, accelerator script, power rig) — at their ~1 Hz sampling rate, the real bottleneck is always an external subprocess/SDK call or a sysfs/procfs read, not the language runtime, so Python's own overhead (microseconds) is negligible next to a ~1000 ms sampling interval. It also matches the vendor tooling already in Python (Hailo's SDK, `bleak` for BLE) and this project's existing scripts. This does **not** mean Python is automatically right for the *workload/model pipeline* being profiled, or for per-frame instrumentation inside it (the "heavy pass" of §4c) — there, sub-millisecond timing can actually be perturbed by interpreter overhead. Choose the language for the workload itself later, per experiment, based on what that workload actually needs — don't assume the profiling scripts' language choice carries over.

**l) Lock the CPU governor to `performance` mode during experiments.**
The default `ondemand` governor scales frequency based on recent load, which is exactly the kind of uncontrolled variability an experiment is trying to avoid — it can keep the CPU at a lower clock during bursty/light load, producing large fluctuations in recorded latency that have nothing to do with the workload itself. Lock it before each run as part of the "setup once" phase (§2b):
```
sudo apt install cpufrequtils
sudo cpufreq-set -g performance
```
or per-core:
```
for cpu in /sys/devices/system/cpu/cpu[0-9]*; do
    echo performance | sudo tee $cpu/cpufreq/scaling_governor
done
```
Verify with `cat /sys/devices/system/cpu/cpu*/cpufreq/scaling_governor`. Using the performance governor is documented to reduce both execution time and run-to-run variability compared to load-following governors — see the reproducibility discussion in "HEP Benchmark Suite: Enhancing Efficiency and Sustainability in Worldwide LHC Computing Infrastructures" (arXiv:2408.12445), which addresses CPU frequency-scaling as a reproducibility concern in benchmarking infrastructure; the governor's own forced-max-frequency behavior is documented in the Linux Kernel's official CPU Performance Scaling guide (docs.kernel.org/admin-guide/pm/cpufreq.html).

---

## 5. External Components Guidelines

Some things an experiment's pipeline may or may not involve at all — unlike CPU/memory/thermal, which always apply. These are grouped here rather than folded into §4 because they only matter *if* the relevant hardware is actually part of the pipeline being tested, and each needs its own settings fixed and documented when it is.

### a) Camera

If the pipeline captures from a camera, fix its settings before comparing runs — camera auto-adjustments (autofocus, auto-exposure, auto white-balance) can change preprocessing time and image content run-to-run, introducing variability unrelated to the workload itself. Disable auto-adjustment and use fixed settings, and keep capture resolution fixed and documented too (inference cost depends on capture resolution, model input size, and display resolution together) — note the exact resolution used alongside the rest of the environment documentation (§4e).

*(Other external components — the Hailo NPU accelerator and the external power-measurement rig — are already covered in §4i and §4d respectively; they'd belong conceptually in this section too, kept where they are for now since those points already exist.)*

---

## 6. Model Performance Metrics (General Categories)

Distinct from the platform metrics in `raspberry_pi_5/parameters.md` — these describe the *pipeline's own* performance, not the device's. Documented here only at the level of general categories, because unlike CPU/memory (which mean the same thing regardless of workload), the concrete units and implementation of these do vary by model/modality — e.g. "FPS" assumes a frame-based vision workload, while an LLM would use tokens/sec instead; a rolling-window size chosen to match one camera's 30 FPS sensor doesn't transfer to a different sensor or a non-vision model. Treat the categories below as what to define for any given deployment; define the concrete units/thresholds per deployment, in that deployment's own repo — not here.

**a) End-to-end latency.**
Per-unit-of-work (e.g. per frame) time from input capture through preprocessing, inference, postprocessing, to the final sink (display/render/network alert). Captures the worst case a pipeline stage actually waits, not just the model's own cost.

**b) Inference-only latency.**
Just the accelerator/model execution time, isolated from capture/pre/post-processing pipeline noise — needed to separate "the model is slow" from "the pipeline around the model is slow."

**c) Throughput (e.g. FPS for vision workloads).**
Not simply the inverse of latency — pipeline stages can overlap (multiple units of work in flight simultaneously), so throughput needs measuring as its own metric, typically via a rolling window sized to the input rate (e.g. a 30-frame window for a 30 FPS camera gives one throughput update per second — the window size itself is deployment-specific, pick one that matches the actual input rate).

**d) Inference-only throughput.**
Throughput isolating just the accelerator/model, analogous to (b) for latency — isolates the model/accelerator's own capability from pipeline overhead.

**e) Jitter and dropped units of work.**
Frame-time (or equivalent) jitter, and any dropped frames/work-units — both point to pipeline instability that mean/stddev latency alone can hide.

**Literature basis:** percentile-latency and throughput (categories a–d above) are the standard systems metrics for ML inference benchmarking per MLPerf Inference Benchmark (Reddi, V.J. et al., arXiv:1911.02549, ISCA 2020) — MLPerf explicitly treats latency-bounded throughput, not raw latency alone, as the more relevant metric for many inference scenarios, matching the throughput-isn't-just-inverse-latency point above. No specific literature reference found for jitter/dropped-frames (category e) as ML-benchmarking-specific metrics — this follows general real-time/video-streaming systems practice rather than an ML-benchmarking paper; stated plainly rather than inventing a citation.

---

## 7. Running Multiple Profiling Scripts Together

As more hardware components get their own profiling script (the common platform script, the external power rig, the Hailo NPU accelerator script, and any future accelerator/sensor script), this section governs how they're used together for a single experiment.

### a) Keep scripts and their CSVs separate; merge by timestamp afterward

Each profiling script runs as its own independent process, in its own terminal, with its own CLI arguments and its own output CSV — don't try to unify them into one script or one CSV. This scales cleanly as new hardware components are added (each just needs its own script following the established anchor-logging pattern, see §4d), without growing a monolith or coupling unrelated scripts' failure domains together (a BLE hiccup in the power rig shouldn't be able to take down platform-level logging, and vice versa — already established for the accelerator/power rig split in §4i). Correlate the resulting CSVs post-hoc by timestamp (§4d), not by trying to synchronize their sampling loops.

### b) Start all monitoring scripts before the workload, not alongside it

For a single experiment run, follow this order:
1. **Start every relevant profiling script first** (platform script + power rig + accelerator script, as applicable to the scenario) and let them run for a few minutes before starting the workload. This becomes the idle/baseline phase of the *same continuous recording*, rather than a separate historical run captured days apart — it guarantees the baseline and workload phases share identical environmental conditions (temperature, governor state, etc.), since nothing is restarted in between.
2. **Mark the exact moment the workload starts as a machine-readable timestamp, not a mental note** — e.g. run `date +%s.%N > workload_start_marker.txt` immediately before launching the workload command. This is what actually lets a single continuous recording be sliced into a baseline phase and a workload phase during analysis, using the same timestamp-join method as everything else in §4d.
3. **Run the workload.**
4. **Mark the exact moment the workload ends the same way** — `date +%s.%N > workload_end_marker.txt` immediately after it finishes. Symmetric with step 2: without this, there's no principled way to separate the workload phase from whatever comes after it (a cool-down period, post-workload idle tail, etc.) — only where it started.
5. **Stop the profiling scripts once done** (or let `--duration` expire). Each script's CSV now contains all phases in one continuous file, ready to merge and slice using the recorded start/end marker timestamps.

### c) Use `raspberry_pi_5/run_experiment.py` instead of doing (b) by hand

Doing (b) manually across multiple terminals is exactly how the marker-mistype error happened during this project's own idle-baseline testing (a command meant for `workload_end_marker.txt` got typed into `workload_start_marker.txt` instead, and the real start marker was never run at all). `run_experiment.py` exists to remove that failure mode by automating the whole sequence — it doesn't replace (a) or (b) conceptually, it just executes them without manual timing/typing.

**Config file** (`raspberry_pi_5/experiment_config.json` by default) lists which monitoring scripts to run for a given experiment — edit this per scenario (e.g. remove the `power` entry for the AI-HAT scenario per the power-path limitation noted elsewhere in this project):
```json
{
  "scripts": {
    "platform": {"cmd": "python3 platform_monitor.py --cpu --freq --temp --throttle --memory --swap --voltage --disk --network"},
    "power": {"cmd": "current_measurement/ble_env/bin/python3 current_measurement/power_monitor.py"},
    "npu": {"cmd": "python3 accelerator_monitoring/hailo_npu_monitor.py"}
  }
}
```
Each script's `--out` and `--duration` are appended automatically — don't include them in the config.

**Run it** (from `raspberry_pi_5/`):
```
python3 run_experiment.py --out-dir runs/<name> --baseline-duration 60 --workload-duration <seconds> --post-duration 60 [--workload-cmd "<command>"]
```
- `--workload-cmd` given: the workload is launched and terminated automatically at the right moments — for a single-command workload.
- `--workload-cmd` omitted: the orchestrator prints "Start your workload now" / "Stop your workload now" at the right moments instead, for a multi-step workload it can't launch itself, and continues its own timers regardless of when you actually act on the prompt.

It writes `workload_start_marker.txt` / `workload_end_marker.txt` itself (ISO timestamp, matching each script's own anchor format — see §4d), and all monitoring scripts' subprocesses keep their own terminal I/O, so an interactive pre-flight prompt (e.g. `platform_monitor.py` flagging a governor/temperature issue) still works normally — the orchestrator only adds timing and marker automation on top, it does not silence or auto-approve anything.

**One real limitation, not a bug:** per-process tracking (`--process-mem`/`--threads`) needs `--pid` at each script's own startup, but the workload doesn't exist yet when monitoring starts — so those columns can't be continuous across all three phases in one file. Leave them out of the config unless/until per-process metrics for a specific already-running process are actually needed.

### d) Getting the workload's own CSV into the same folder

`--workload-cmd` is just an arbitrary shell command string — the orchestrator doesn't know or assume anything about the workload script's own CLI, including how it saves its output. To get its CSV into the same run folder as everything else, put the literal text `{out_dir}` anywhere in `--workload-cmd`; the orchestrator substitutes it with this run's actual output directory before launching:
```
--workload-cmd "python3 my_inference.py --out {out_dir}/workload.csv --duration 600"
```
This works regardless of whatever flag your workload script actually uses (`--out`, `--save-dir`, `--log`, ...) — you decide how `{out_dir}` gets used in the command, the orchestrator just does the substitution. A workload script's own CSV needs the same ISO timestamp format as everything else (§4d) to be mergeable — the same rule applies here as to any other profiling script.

### e) Pinning CPU cores — already supported, no extra tooling needed

Both `--workload-cmd` and each config entry's `"cmd"` are plain command strings passed straight to the OS, so core-pinning per §4j is just a `taskset` prefix — no orchestrator feature needed for this:
```json
"platform": {"cmd": "taskset -c 0 python3 platform_monitor.py --cpu --freq --temp ..."}
```
```
--workload-cmd "taskset -c 1,2,3 python3 my_inference.py --out {out_dir}/workload.csv"
```
`taskset <mask> <command>` sets CPU affinity and then `exec`s the target command into the same process, so the PID stays correct — `platform_monitor.py --process-mem --pid <that-pid>` still tracks the right process if you're also doing per-process monitoring. Multithreading inside the workload itself (Python `threading`/`multiprocessing`, a framework's own internal parallelism) is entirely the workload script's own business — the orchestrator has no involvement either way.

### f) Merging the CSVs — `common/merge_runs.py`

A separate script, deliberately **not** called automatically by `run_experiment.py` — merging is a distinct decision made after looking at what's actually in the run folder, not an automatic last step. Joins by nearest timestamp (§4d, §7a) — not exact match, since each source samples independently — and derives a `phase` column (`baseline`/`workload`/`post`) from the marker files for whichever CSVs are continuous across the whole run; a workload CSV that only exists during the workload phase doesn't need this column, every one of its rows is workload by construction.

```
python3 ../common/merge_runs.py --run-dir runs/<name>
```
auto-discovers every `*.csv` directly inside `--run-dir` and merges them, using `platform` as the default reference timeline (`--base` to override). Or select specific CSVs explicitly, from anywhere (not just inside `--run-dir` — e.g. a workload CSV saved elsewhere entirely):
```
python3 ../common/merge_runs.py --run-dir runs/<name> --csvs runs/<name>/platform.csv runs/<name>/power.csv /some/other/path/workload.csv
```
Unmatched rows (nothing within `--tolerance`, default 1.0s) are left blank rather than force-matched — an honest gap, not fabricated data; each merged row also carries a `<source>_time_diff_s` column showing exactly how close its match was, so join quality is visible rather than assumed.

### g) Worked example, start to finish

Run with a config containing just the platform script (`{"scripts": {"platform": {"cmd": "python3 platform_monitor.py --cpu --temp --memory"}}}`), a 5s baseline, an 8s workload phase, and a 5s post phase, `--workload-cmd` pointing at a small script that logs one `inference_latency_ms` reading per second:
```
python3 run_experiment.py --config config.json --out-dir runs/demo_run \
  --baseline-duration 5 --workload-duration 8 --post-duration 5 \
  --workload-cmd "python3 my_inference.py --out {out_dir}/workload.csv --duration 8"
```
Resulting folder:
```
runs/demo_run/
  platform.csv               # 18 rows, 1 per second for the full 18s run
  platform_preflight.json
  workload.csv                # 8 rows, only during the workload phase
  workload_start_marker.txt
  workload_end_marker.txt
```
`workload.csv` (the workload script's own output, written independently):
```
timestamp,inference_latency_ms
2026-09-29T21:47:47.572181,18.23
2026-09-29T21:47:48.572352,20.36
...
```
Then merge:
```
python3 ../common/merge_runs.py --run-dir runs/demo_run
```
`merged.csv` — platform metrics on every row, `workload_*` columns only populated during the workload phase:
```
timestamp             phase      cpu0_percent  soc_temp_C  workload_inference_latency_ms  workload_time_diff_s
21:47:44               baseline   0.0           41.35       (empty)                         (empty)
21:47:45               baseline   0.0           40.80       (empty)                         (empty)
21:47:47               baseline   0.0           41.35       18.23                           0.488
21:47:48               workload   2.0           41.35       20.36                           0.488
21:47:49               workload   2.0           41.90       20.88                           0.488
...
21:47:55               workload   1.0           40.80       22.91                           0.511
21:47:56               post       1.0           41.90       (empty)                         (empty)
21:47:57               post       0.0           40.80       (empty)                         (empty)
```
Note the row at 21:47:47: still labeled `baseline` (its own timestamp landed a fraction of a second before the marker), even though a workload sample had already arrived nearby — an honest edge case at 1Hz sampling near a phase boundary, not a bug; `workload_time_diff_s` shows exactly how close that match was.

---

## 8. Two-stage workflow: `setup.py` and `measure.py`

From 2026-12-08 the Pi 5 workflow is split into two stages, described step by step in `raspberry_pi_5/GUIDE.md`:

- **Stage 1, `setup.py`**: asks what the experiment uses, checks the system settings above (governor §4l, swap, throttling, background processes §2, PCIe only when an accelerator is on PCIe), suggests a command for anything that is off and records every answer and override. It never changes a setting itself. It creates the session folder, saves `environment.json` (OS, kernel, firmware, boot config, Python and package versions, covering most of §4e automatically) and ends with an idle baseline, recorded as its own run.
- **Stage 2, `measure.py`**: starts the user's workload N times. Before each run it waits for the start-temperature limit (§2b); each run has a marked warm-up (§4b) followed by the measurement window. The profiler pins only itself to one core; pinning the workload is the user's decision, made in their own launcher script (§4j). Runs that end before their time (Ctrl+C, workload exit, power loss) are kept and marked stopped early.

The workload's own CSV is never written by this tool: it only needs ISO timestamps (§4d) and is merged later with `common/merge_runs.py` or summarized with `common/summarize_session.py`. `run_experiment.py` (§7) remains for the older single-recording layout.

---

## Change Log

| Date | Change |
|------|--------|
| 2026-08-27 | Initial version, based on notes on background processes, installed applications, and practical measurement controls. |
| 2026-09-09 | Added §4h: choose OS to match the workload before starting an experiment; see `raspberry_pi_5/operating-system.md`. |
| 2026-09-09 | Added §4i: measure external AI accelerators via their own separate script, not the common profiling script; see `raspberry_pi_5/parameters.md`. |
| 2026-09-09 | Added §4j: pin the workload to specific CPU cores during experiments to reduce run-to-run variability. |
| 2026-09-09 | Expanded §4d from a generic "plan to sync clocks" note into the actual method: same-host scripts share the system clock (monotonic-anchor + wall-clock join); the external power rig's concern is receipt latency, not clock drift. |
| 2026-09-09 | Added §4k: Python is fine for profiling scripts given their sampling rate; choose the workload/model pipeline's language separately, per experiment. |
| 2026-09-10 | Amended §2b with a concrete starting-temperature target (45–50°C, active cooling) and Pi 5 throttle-point citations; amended §4e to include a `free -h` snapshot per run. |
| 2026-09-10 | Added §4l: lock the CPU governor to `performance` mode during experiments, with commands and a reproducibility citation. |
| 2026-09-10 | Added §5 (External Components Guidelines) with a Camera subsection; added §6 (Model Performance Metrics — general categories only, concrete units/thresholds stay deployment-specific), with an MLPerf citation. |
| 2026-09-10 | Added §2d: remote access (SSH/Tailscale/etc.) baseline traffic is an unavoidable constant on a headless device, not noise to chase — confirmed via `ss -tp` attribution during this project's first idle-baseline profiling run. |
| 2026-09-12 | Added §7: protocol for running multiple profiling scripts together — keep scripts/CSVs separate and merge by timestamp; start all monitors before the workload to capture baseline and workload phases in one continuous recording, marking the workload's start time as a machine-readable timestamp. |
| 2026-09-12 | Added §7b step 4: mark the workload's end time symmetrically with its start, so a post-workload phase can be separated from the workload phase during analysis. |
| 2026-09-12 | Added §7c: `raspberry_pi_5/run_experiment.py` orchestrator, built after a manual §7b run produced a mistyped marker file — automates starting all monitoring scripts, timing the baseline/workload/post-workload phases, and writing both markers itself. |
| 2026-09-12 | Added §4d bullet: use the same timestamp string format across every profiling script's CSV, not just the same clock — `power_monitor.py` and `platform_monitor.py` originally didn't, only caught while writing the CSV-merge step. |
| 2026-09-29 | Added §7d–g: getting a workload's own CSV into the run folder via a `{out_dir}` placeholder in `--workload-cmd`, `taskset`-based core-pinning (already supported, no orchestrator feature needed), `merge_runs.py` usage (auto-discovery and explicit `--csvs` from anywhere), and a full worked example with real sample output. `merge_runs.py` deliberately stays separate from `run_experiment.py` — merging is a decision made after inspecting the run folder, not an automatic last step. |
| 2026-12-08 | §2b: start-temperature rule changed from a 45–50°C range to an upper limit (default 50°C). §4c: noted the 30-s `.partial.csv` writes in the profiling scripts. Added §8: two-stage workflow (`setup.py`, `measure.py`); `merge_runs.py` and `plot_csv.py` moved to `common/`. |
| 2026-12-09 | §8: `setup.py` now saves `environment.json` via `raspberry_pi_5/environment.py` (the readable part of §4e); `raspberry_pi_5/GUIDE.md` reorganised into Part A (checklists) and Part B (step by step). |
