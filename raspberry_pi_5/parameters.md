# Platform Performance Parameters — Raspberry Pi 5

## Scope and purpose

This document lists the **platform-level** performance metrics to be continuously monitored on the Raspberry Pi 5 while an edge AI workload runs on it. These are properties of the *device* (CPU, memory, thermal, power, I/O, network) — not properties of the *model* being run on it. Model-level metrics (inference latency, throughput, accuracy, etc.) are tracked separately by a different instrument and correlated against this data post-hoc using timestamps, per the alignment approach agreed on for this project (see `Edge_Device_Experiment_Guidelines.md`).

Each parameter below is specified with: category, rationale, units, concrete measurement method on Pi 5 (Raspberry Pi OS / Linux), suggested sampling rate, measurement cost/overhead, access requirements, known thresholds/expected ranges, and a literature reference where one could be verified. Where no specific citation could be verified for a metric, that is stated plainly rather than inventing one.

Default sampling rate for all parameters below is **1 Hz (once per second)** unless noted otherwise — this matches the granularity used elsewhere in this project (e.g. `current_measurement/power_monitor.py`) and is cheap enough on Pi 5 that literature on IoT/edge stream-processing benchmarks (e.g. RIoTBench) samples resource-utilization metrics at comparable or coarser granularity without materially perturbing the workload.

---

## 1. CPU Utilization

- **Category:** CPU
- **Rationale:** Direct indicator of how much of the Pi 5's compute capacity the AI workload (plus OS/background load) is consuming; the primary metric for correlating compute-bound stages of the pipeline with resource pressure.
- **Units:** % (per-core and/or aggregate, 0–100)
- **Measurement method on Pi 5:** `psutil.cpu_percent(percpu=True)` (Python, samples `/proc/stat` deltas internally), or read `/proc/stat` directly and compute deltas between samples.
- **Suggested sampling rate:** 1 Hz.
- **Measurement cost/overhead:** Very cheap — a `/proc/stat` read is a fast in-kernel text file read; safe to poll at 1 Hz with negligible perturbation.
- **Access requirements/caveats:** No root needed. Requires `psutil` (`pip install psutil`) or manual `/proc/stat` parsing.
- **Known thresholds/expected range:** Idle Pi 5 typically sits in low single-digit %; a fully loaded single core reads 100% for that core. Quad-core Pi 5, so aggregate can reach 400% in `top`-style accounting or is normalized to 100% by `psutil` depending on convention — decide and document convention used.
- **Reference:** Shukla, A., Chaturvedi, S., & Simmhan, Y. "RIoTBench: A Real-time IoT Benchmark for Distributed Stream Processing Platforms." *Concurrency and Computation: Practice and Experience*, 2017 (arXiv:1701.08530) — tracks CPU utilization as one of five core metrics for IoT dataflow benchmarking. Also: Varghese, B., Wang, N., Bermbach, D., et al. "A Survey on Edge Performance Benchmarking." *ACM Computing Surveys*, 2021 (DOI: 10.1145/3444692) — identifies embedded CPU as a primary infrastructure resource under benchmarking.

---

## 2. CPU Frequency (cluster-wide clock)

- **Category:** CPU
- **Rationale:** Pi 5 uses dynamic frequency scaling (DVFS); the SoC can throttle its clock down under thermal or voltage stress. Logging actual frequency alongside utilization distinguishes "device is busy" from "device is being throttled and doing less work per unit time" — critical for interpreting latency anomalies.
- **Units:** MHz (or Hz)
- **Measurement method on Pi 5:** Read `/sys/devices/system/cpu/cpu0/cpufreq/scaling_cur_freq` — a single read, not per-core. **Resolved and verified empirically on this project's actual Pi 5 hardware (2026-09-09):** all four cores share one `cpufreq` policy (`/sys/devices/system/cpu/cpufreq/policy0/related_cpus` = `0 1 2 3`, driver `cpufreq-dt`) — the BCM2712 SoC has a single shared clock domain for all cores, not independent per-core DVFS. Reading any one core's `scaling_cur_freq` is therefore representative of the whole cluster; looping over all four cores is redundant, and `vcgencmd measure_clock arm` (used by the existing `system_metrics_logger.py` script) reads the same shared value via a costlier subprocess call. The sysfs read from one core is the cheapest correct method — this is what the common profiling script should use.
- **Suggested sampling rate:** 1 Hz.
- **Measurement cost/overhead:** Cheap sysfs read (single file, not four); no subprocess needed.
- **Access requirements/caveats:** No root needed for the sysfs read.
- **Known thresholds/expected range:** Pi 5 (BCM2712) base clock ~2.4 GHz; drops toward its minimum (~1.5 GHz range, model-dependent) under sustained thermal throttling.
- **Reference:** No specific literature reference verified for Pi-5-specific frequency-scaling figures beyond vendor/community documentation (Raspberry Pi Ltd. official announcement "Heating and cooling Raspberry Pi 5," raspberrypi.com); the general practice of correlating DVFS state with performance is discussed in edge benchmarking literature (Varghese et al., 2021) without Pi 5-specific numbers. The shared-cluster-clock finding above is a direct empirical observation on this project's hardware, not from literature.

---

## 3. SoC Temperature

- **Category:** Thermal
- **Rationale:** Central variable in the guidelines doc's "thermal carry-over between runs" concern; needed to detect and explain throttling events and to check the device returned to a known temperature baseline between repetitions.
- **Units:** °C
- **Measurement method on Pi 5:** `/sys/class/thermal/thermal_zone0/temp` (value in millidegrees C, divide by 1000), or `vcgencmd measure_temp`.
- **Suggested sampling rate:** 1 Hz.
- **Measurement cost/overhead:** Cheap sysfs read; safe at 1 Hz.
- **Access requirements/caveats:** No root needed.
- **Known thresholds/expected range:** Pi 5 soft throttle limit **80°C** (frequency reduction begins), hard limit **85°C** (throttled to minimum frequency); unthrottled Pi 5 under sustained load without active cooling has been reported reaching up to ~80°C.
- **Reference:** Raspberry Pi Forums thread "Raspberry Pi 5 thermal throttling at 80C or 85C?" (community-verified against Raspberry Pi Ltd. behavior) and Raspberry Pi Ltd., "Heating and cooling Raspberry Pi 5" (official blog, raspberrypi.com) for the 80°C/85°C thresholds. Peer-reviewed context: the Georgia Southern University IEEE conference paper "Benchmarking Edge AI Platforms: Performance Analysis of NVIDIA Jetson and Raspberry Pi 5 with Coral TPU" (IEEE, 2025; IEEE Xplore doc 10971592) reports Pi 5 reaching up to 80°C without active cooling and thermal throttling reducing sustained performance by 10–20%.

---

## 4. Throttling State

- **Category:** Thermal / Power
- **Rationale:** A direct flag for whether the SoC is currently (or has previously) throttled due to thermal or under-voltage conditions — resolves ambiguity that raw temperature/frequency alone can leave (e.g. gradual throttling that doesn't show as an obvious frequency cliff).
- **Units:** Bitmask (hex)
- **Measurement method on Pi 5:** `vcgencmd get_throttled` — returns a bitmask; bit 0 = under-voltage now, bit 1 = ARM frequency capped now, bit 2 = currently throttled, bits 16–19 = same conditions having occurred since boot.
- **Suggested sampling rate:** 1 Hz — standardized with the rest of the common script (the `--interval` CLI argument applies uniformly; no per-parameter override for consistency).
- **Measurement cost/overhead:** Spawns a subprocess (`vcgencmd`) — more expensive than a sysfs read but still lightweight (sub-millisecond typical); safe at 1 Hz on Pi 5, but if minimizing overhead is critical, sample at lower rate (e.g. every 5s) since throttling state changes are not usually sub-second events.
- **Access requirements/caveats:** Requires `vcgencmd` (part of `libraspberrypi-bin`, preinstalled on Raspberry Pi OS); no root needed on stock Pi OS.
- **Known thresholds/expected range:** `0x0` = no issue; any nonzero value flags a throttling/under-voltage event. Note (per community reporting): `get_throttled` can under-report soft thermal throttling in some cases — cross-check against temperature and frequency logs, not this flag alone.
- **Reference:** No peer-reviewed literature reference verified specifically for `get_throttled` semantics — this is vendor/community documentation (Raspberry Pi Forums, SunFounder "Raspberry Pi Temperature Guide"). Stated as general practice, not backed by an academic citation.

---

## 5. Memory (RAM) Utilization

- **Category:** Memory
- **Rationale:** Edge AI workloads (model weights, intermediate activations, buffers) can be memory-constrained on Pi-class devices; tracking usage helps identify memory pressure as a bottleneck or cause of swapping/slowdowns.
- **Units:** MB or % (used / available / total)
- **Measurement method on Pi 5:** `psutil.virtual_memory()` (Python), or parse `/proc/meminfo` directly (`MemTotal`, `MemAvailable`, `MemFree`).
- **Suggested sampling rate:** 1 Hz.
- **Measurement cost/overhead:** Cheap — `/proc/meminfo` is a fast text read; safe at 1 Hz.
- **Access requirements/caveats:** No root needed. `psutil` package if using Python convenience wrapper.
- **Known thresholds/expected range:** Pi 5 ships with 4GB/8GB/16GB RAM variants — record which variant is in use; "available" memory (not "free") is the correct figure to track per standard Linux memory-accounting practice, since Linux aggressively uses free RAM for caching.
- **Reference:** Varghese, B., Wang, N., Bermbach, D., et al. "A Survey on Edge Performance Benchmarking." *ACM Computing Surveys*, 2021 (DOI: 10.1145/3444692) — identifies memory as a primary infrastructure resource benchmarked on edge devices including Raspberry Pi boards. Also RIoTBench (Shukla et al., 2017) tracks memory utilization as one of its five core dataflow benchmarking metrics.

---

## 6. Swap Usage

- **Category:** Memory
- **Rationale:** Swapping indicates the workload has exceeded available physical RAM, which introduces large, non-representative latency spikes (disk/SD-card I/O in the critical path) that would otherwise confound model-latency measurements taken elsewhere.
- **Units:** MB or %
- **Measurement method on Pi 5:** `psutil.swap_memory()`, or `/proc/meminfo` (`SwapTotal`, `SwapFree`).
- **Suggested sampling rate:** 1 Hz.
- **Measurement cost/overhead:** Cheap sysfs/procfs read; negligible overhead.
- **Access requirements/caveats:** No root needed.
- **Known thresholds/expected range:** Ideally at or near 0 during a well-scoped experiment; any nonzero sustained swap usage during a run is itself a flag worth investigating, per the guidelines doc's "look for correlations and explanations" principle.
- **Reference:** No specific literature reference found for swap-monitoring on Raspberry Pi specifically — general Linux performance-monitoring practice.

---

## 7. Core/SoC Voltage

- **Category:** Power
- **Rationale:** Voltage sag under load is both a cause and a symptom of under-voltage throttling events (see Parameter 4); logging it gives a continuous signal rather than a coarse bitmask alone, and it is the closest thing to an "internal power proxy" the Pi 5 firmware exposes without an external meter.
- **Units:** V
- **Measurement method on Pi 5:** `vcgencmd measure_volts core` (and optionally `sdram_c`, `sdram_i`, `sdram_p` rails for completeness). **What "core" actually is (confirmed 2026-09-10):** this is the SoC's shared core logic rail — it powers the CPU cores *and* the GPU together, since on the BCM2712 they sit on the same die sharing this voltage domain, not the CPU in isolation. It is regulated and supplied by the Pi 5's onboard PMIC (power management IC) — the same physical component whose temperature is exposed separately via `vcgencmd measure_temp pmic` (considered as a parameter and discarded, see parameters.md's Open Questions / follow-ups).
- **Suggested sampling rate:** 1 Hz — standardized with the rest of the common script (the `--interval` CLI argument applies uniformly; no per-parameter override for consistency).
- **Measurement cost/overhead:** Subprocess call per read; lightweight but non-trivial compared to a sysfs read — acceptable at 1 Hz, but batch with the throttling-state read (Parameter 4) if optimizing subprocess count.
- **Access requirements/caveats:** Requires `vcgencmd` (`libraspberrypi-bin`); no root needed on stock Pi OS.
- **Known thresholds/expected range:** Nominal Pi 5 core voltage is device/firmware-dependent (typically in the ~0.8–0.9V range under DVFS); a sustained drop below nominal alongside a Parameter-4 under-voltage flag confirms a power-delivery issue (e.g. inadequate USB-C PSU) rather than a purely thermal one.
- **Reference:** No specific literature reference found — vendor documentation only (Raspberry Pi `vcgencmd` documentation). Note: the Pi 5 does not expose an onboard current/power sensor via firmware in the way `vcgencmd` exposes voltage/temperature/clocks; actual power draw (W) on this project is measured by the separate external rig (`current_measurement/power_monitor.py`, ESP32 + INA260 over BLE), not derived from this parameter. This entry is a *proxy/diagnostic* signal, not a power measurement.

---

## 8. Disk (Storage) I/O

- **Category:** I/O
- **Rationale:** Logging to disk, model/weight loading, or dataset reads can introduce SD-card-bound latency spikes distinct from compute-bound slowdowns; also directly relevant to the guidelines doc's warning that "logging to disk inside the loop is usually what makes instrumentation expensive" — this metric lets that claim be verified empirically for this project's own scripts. Concretely: this parameter gives you the timestamps to check whether a latency anomaly elsewhere lines up with disk activity (e.g. a heavy-pass vs. buffered-write comparison, or a startup latency spike lining up with model-loading I/O).
- **Units:** Bytes read/written (cumulative or per-interval), and/or IOPS
- **Measurement method on Pi 5:** `psutil.disk_io_counters()` (Python), or parse `/proc/diskstats` directly for the relevant block device (e.g. `mmcblk0` for SD card, or `nvme0n1`/`sda` if booting from NVMe/USB).
- **Suggested sampling rate:** 1 Hz.
- **Measurement cost/overhead:** Cheap procfs read; safe at 1 Hz. Note the metric itself doesn't touch the disk — reading counters is separate from disk activity.
- **Access requirements/caveats:** No root needed. `psutil` for the convenience wrapper.
- **Known thresholds/expected range:** Highly workload-dependent; no fixed threshold — establish an idle baseline (per guidelines doc §4a) and compare against it during workload runs.
- **Reference:** Varghese, B., Wang, N., Bermbach, D., et al. "A Survey on Edge Performance Benchmarking." *ACM Computing Surveys*, 2021 (DOI: 10.1145/3444692) — the survey discusses storage-hardware benchmarking on edge devices including tools such as Bonnie++ for measuring read/write bandwidth and file operations per second (their methodology is for dedicated storage benchmarks, not continuous runtime monitoring, but it confirms storage I/O is a recognized infrastructure resource category for edge performance evaluation).

---

## 9. Network I/O

- **Category:** Network
- **Rationale:** Relevant when the deployment scenario involves sending results/alerts over network (per the guidelines doc's §2c example of headless-alerting vs. local-display sinks) — network activity can compete for CPU/bus bandwidth and its throughput is itself a pipeline-relevant signal for that scenario.
- **Units:** Bytes sent/received (cumulative or per-interval)
- **Measurement method on Pi 5:** `psutil.net_io_counters()` (Python), or parse `/proc/net/dev` directly for the relevant interface (`eth0`, `wlan0`).
- **Suggested sampling rate:** 1 Hz.
- **Measurement cost/overhead:** Cheap procfs read; safe at 1 Hz.
- **Access requirements/caveats:** No root needed.
- **Known thresholds/expected range:** No fixed threshold; depends entirely on deployment scenario — near-zero for a purely local/display pipeline, nonzero and bursty for a network-alerting or streaming pipeline.
- **Reference:** No specific literature reference found tying `/proc/net/dev`-style continuous network monitoring specifically to edge AI runtime profiling — the general resource category (network) is acknowledged as an infrastructure dimension in Varghese et al. (2021), but concrete methodology in that survey focuses on network benchmarking standards (e.g. RFC 2544-style throughput tests) rather than continuous runtime correlation. Treat this parameter as general engineering practice, not literature-validated for this specific use case.

---

## 10. GPU/VPU Clock (VideoCore)

- **Category:** GPU/Accelerator
- **Rationale:** If the workload uses GPU-accelerated operations (e.g. via OpenGL/Vulkan, video encode/decode, or camera ISP pipeline stages) on the Pi 5's VideoCore VII GPU, its clock state is relevant to explaining performance variation the same way ARM core frequency is (Parameter 2). Low priority if the AI workload is CPU/accelerator(non-GPU)-only.
- **Units:** MHz
- **Measurement method on Pi 5:** `vcgencmd measure_clock v3d` (or `core` for the VideoCore core clock).
- **Suggested sampling rate:** 1 Hz, or omit entirely if the workload doesn't exercise the GPU.
- **Measurement cost/overhead:** Subprocess call; lightweight but same caveat as Parameter 7 — batch with other `vcgencmd` reads if minimizing subprocess count matters.
- **Access requirements/caveats:** Requires `vcgencmd`; no root needed.
- **Known thresholds/expected range:** No general fixed threshold; establish idle vs. load baseline for the specific workload.
- **Reference:** No specific literature reference found — Pi 5's GPU does not expose a utilization-percentage metric the way desktop GPUs do via `nvidia-smi`; this is a vendor-tool-only proxy (clock state), not an academically validated metric. **Flagged as low-confidence/optional** — see Open Questions.
- **Decision (2026-09-10):** Excluded from the common profiling script's implementation. Pi 5's VideoCore VII GPU has no mainstream ML-framework backend (no TensorFlow Lite GPU delegate, ONNX Runtime, or PyTorch Mobile support) — using it for ML work would require hand-written Vulkan/OpenGL compute shaders, a substantial project of its own, not something any of this project's current or planned pipelines (CPU/ncnn, Hailo NPU) do. Kept documented here as a candidate parameter in case a future workload actually exercises the GPU (e.g. camera-ISP-heavy capture or GPU-accelerated video processing).

---

## 11. Per-Process CPU and Memory Usage (workload-specific)

- **Category:** CPU / Memory (process-scoped)
- **Rationale:** System-wide CPU/memory figures (Parameters 1 and 5) include OS and background-process load; isolating the actual AI-workload process's own resource footprint distinguishes "the pipeline is expensive" from "something else on the device is expensive" — directly supports the guidelines doc's clean-environment discipline by giving a way to verify it during the run itself, not just assume it from setup.
- **Units:** % CPU, MB RSS (resident set size)
- **Measurement method on Pi 5:** `psutil.Process(pid).cpu_percent()` and `.memory_info().rss`, targeting the PID of the workload process being profiled.
- **Suggested sampling rate:** 1 Hz.
- **Measurement cost/overhead:** Cheap — same procfs-backed mechanism as system-wide `psutil` calls, scoped to one PID; safe at 1 Hz.
- **Access requirements/caveats:** No root needed if monitoring a process owned by the same user; requires knowing/passing the workload's PID to the monitor script.
- **Known thresholds/expected range:** Workload-dependent; no fixed threshold.
- **Reference:** No specific academic citation verified for this exact process-scoped pattern; it follows standard `psutil`-based profiling practice used broadly in applied edge-AI benchmarking write-ups (e.g. the Georgia Southern IEEE 2025 Pi 5/Jetson/Coral TPU paper reports per-run resource utilization figures consistent with this approach, though the paper itself does not specify psutil's process-level API as its exact tool).

---

## 12. Per-Process Thread Count (total and running)

- **Category:** CPU (process-scoped)
- **Rationale:** Total thread count and the subset actually in the running (`R`) state distinguish "the workload spawned a lot of threads that are mostly idle/blocked" from "many threads are simultaneously contending for CPU right now" — a finer-grained signal than the aggregate per-process CPU% in Parameter 11 alone, useful for diagnosing contention or unexpected concurrency in the pipeline.
- **Units:** count (threads)
- **Measurement method on Pi 5:** Total threads via `psutil.Process(pid).num_threads()`; running-thread count by iterating `/proc/<pid>/task/<tid>/stat` for each thread ID and counting those whose state field is `R` — the exact approach already implemented in `Deployment-of-AI-ML-Models-on-Edge-Devices/performance_analysis/system_metrics_logger.py` (`get_running_threads_linux`).
- **Suggested sampling rate:** 1 Hz.
- **Measurement cost/overhead:** Cheap — procfs reads scoped to one PID's threads; safe at 1 Hz.
- **Access requirements/caveats:** No root needed for a process owned by the same user; requires the workload's PID, same as Parameter 11.
- **Known thresholds/expected range:** Workload-dependent; no fixed threshold. Running-thread count should not exceed the number of CPU cores (4 on Pi 5) for long stretches without indicating oversubscription.
- **Reference:** No specific literature reference found — general Linux process-monitoring practice (`/proc/<pid>/task` thread-state inspection), already implemented for this project's deployment pipeline.

---

## 13. External Power / Current / Voltage Measurement

- **Category:** Power
- **Rationale:** Direct measurement of board-level power draw (as opposed to Parameter 7's internal voltage proxy) — the ground-truth signal for correlating energy consumption with workload stages. Unlike the accelerator metrics below, this is a basic characteristic present on every Pi 5 regardless of which workload or accelerator is attached, so it belongs with the other core platform parameters (CPU, Memory, Thermal) conceptually, even though — for hardware reasons — it is captured by its own script rather than the common platform script.
- **Units:** mA (Current), mV (Voltage), mW (Power)
- **Measurement method on Pi 5:** External ESP32 + INA260 sensor, streaming over BLE to `current_measurement/power_monitor.py`. Choose the power meter in `setup.py` and it is logged automatically next to the idle baseline and every run (`baseline/power.csv`, `run_XX/power.csv`: `timestamp, current_mA, voltage_mV, power_mW`), and included by `merge_runs.py` / `summarize_session.py` (mean, SD, max power, mean current, minimum voltage, energy over the measurement window). Updated 2026-12-21.
- **Suggested sampling rate:** Event-driven — one sample per BLE notification from the ESP32 (observed ~1 Hz in the current log), not a fixed interval set by this script.
- **Measurement cost/overhead:** No CPU/RAM cost on the Pi 5 itself for the sensing (all sensing happens on the external ESP32); the Pi 5 side only runs a lightweight BLE client process.
- **Access requirements/caveats:** Requires the ESP32+INA260 rig powered on and in Bluetooth range, and the `bleak` package (system-wide: `sudo apt install python3-bleak`; the old `ble_env` venv was removed 2026-12-21). Runs as its own process next to the common profiling script (started and stopped by `measure.py`), correlated by ISO timestamp (see `Edge_Device_Experiment_Guidelines.md` §4d), because BLE readings arrive on the ESP32's schedule and a missing or dropped connection must not delay the platform sampling. If the ESP32 is not found, the run continues and the logger keeps searching; it also reconnects after a dropped link. Each reading is stamped on arrival at the Pi, a few tens of ms after the INA260 measured it, which is negligible at 1 s resolution. **Power path:** the 2026-09-10 note restricted this parameter to light scenarios because of a 7Semi USB-C breakout rated 1.5 A nominal / 3 A max. Updated 2026-12-21: the power board now in use is within its rating for these loads (confirmed by the user), so the parameter is collected for all scenarios.
- **Known thresholds/expected range:** Workload-dependent; establish an idle baseline first (per guidelines §4a). The earlier data-quality issue (many `Voltage (mV)` readings of `0.00`) was not seen in the 2026-12-21 log (673 readings, 4.95–5.15 V, 0.55–2.46 A, ~1.02 s apart).
- **Reference:** No specific literature reference found for this exact ESP32+INA260 BLE rig (it's a custom measurement setup for this project); the general practice of external power measurement alongside software profiling is discussed in Varghese, B., Wang, N., Bermbach, D., et al. "A Survey on Edge Performance Benchmarking." *ACM Computing Surveys*, 2021 (DOI: 10.1145/3444692).

---

## External AI Accelerators

Unlike CPU, Memory, Thermal, and Power above — basic characteristics present on every Pi 5 run regardless of workload — the parameters below apply only when the pipeline actually uses a dedicated external AI accelerator (e.g. a Hailo NPU). For that reason they are grouped in their own section here, and per the guidelines doc, measured by their own separate script rather than folded into the common platform profiling script — run only when that accelerator is actually part of the pipeline being tested, and correlated with the other scripts via shared timestamps.

### 14. NPU (Hailo) Utilization

- **Category:** External Accelerator
- **Rationale:** Indicates how much of the accelerator's compute capacity the AI workload is actually using. CPU-level metrics alone don't reflect accelerator-side load or headroom — low NPU utilization while CPU is busy can point to a pipeline bottleneck upstream (capture/preprocessing) rather than in the accelerator itself.
- **Units:** %
- **Measurement method on Pi 5:** `hailortcli monitor` (parse its tabular output), or set the `HAILO_MONITOR=1` environment variable before running the workload and read the resulting monitor output.
- **Suggested sampling rate:** ~1 sample per ~1.2 s — not a clean 1 Hz. `hailortcli monitor` needs to run for over a second to capture one refresh cycle, so this metric cannot be sampled at the same cadence as the cheap sysfs-based metrics above.
- **Measurement cost/overhead:** Moderate-to-high relative to the other metrics in this document — spawns a subprocess and blocks for ~1.2 s per sample. This is the concrete reason this metric must live in its own script/loop rather than the common platform script's 1 Hz loop — folding it in would silently slow that entire loop down below 1 Hz.
- **Access requirements/caveats:** Requires HailoRT/`hailortcli` installed and the accelerator physically present and initialized. Per Hailo's own guidance, avoid measuring on-chip power via the Hailo API at the same time as running a `hailortcli` benchmark — the two can collide and produce incorrect readings.
- **Known thresholds/expected range:** No fixed threshold; workload-dependent. 0% indicates the accelerator is idle / not currently used by the pipeline.
- **Reference:** Hailo's own HailoRT CLI documentation describes the `hailortcli monitor` / `HAILO_MONITOR` mechanism (vendor docs, not peer-reviewed). Academic context: "Cloud to Edge: Benchmarking LLM Inference On Hardware-Accelerated Single-Board Computers" (arXiv:2604.24785) benchmarks Hailo-10H NPU utilization and efficiency alongside throughput as part of a multi-dimensional edge-accelerator evaluation methodology.

### 15. Hailo NPU Chip Temperature

- **Category:** External Accelerator
- **Rationale:** The accelerator has its own thermal envelope, separate from the SoC/CPU die. Sustained load can heat the accelerator toward a throttling point independent of host CPU temperature, so accelerator-side slowdowns need their own thermal trace to be explained rather than assumed from CPU temperature alone.
- **Units:** °C
- **Measurement method on Pi 5:** Hailo Python SDK — `hailo_platform.Device().control.get_chip_temperature().ts0_temperature`.
- **Suggested sampling rate:** 1 Hz — this is a lightweight direct SDK call, not subject to the `hailortcli monitor` refresh-cycle constraint above, so it can run at a clean cadence within the (separate) accelerator-monitoring script.
- **Measurement cost/overhead:** Low — a direct SDK call, not a subprocess spawn; safe at 1 Hz.
- **Access requirements/caveats:** Requires the `hailo_platform` Python package and the device to be present/initialized; returns `None`/raises if the accelerator isn't attached — handle this gracefully so the script still runs when no accelerator is present.
- **Known thresholds/expected range:** No general fixed threshold found in vendor docs at time of writing; establish an idle-vs-load baseline empirically for the specific Hailo module in use (e.g. Hailo-8 vs. Hailo-8L vs. Hailo-10H).
- **Reference:** No specific peer-reviewed literature reference found for Hailo-specific thermal thresholds — vendor SDK documentation only.

### 16. Hailo NPU Neural Core Clock Rate

- **Category:** External Accelerator
- **Rationale:** Like ARM core frequency (Parameter 2), the accelerator's own clock can drop under thermal or power stress. Tracking it distinguishes "the accelerator is busy" from "the accelerator is being throttled and doing less work per unit time."
- **Units:** MHz
- **Measurement method on Pi 5:** Hailo Python SDK — `hailo_platform.Device().control.get_extended_device_information()`, parsing the "Neural Network Core Clock Rate" field from the returned info string.
- **Suggested sampling rate:** 1 Hz.
- **Measurement cost/overhead:** Low — direct SDK call, safe at 1 Hz.
- **Access requirements/caveats:** Requires the `hailo_platform` package; device must be initialized.
- **Known thresholds/expected range:** Workload/module-dependent; no fixed general threshold found. Establish an empirical baseline.
- **Reference:** No specific peer-reviewed literature reference found — vendor SDK documentation only.

---

## Open questions / follow-ups

1. ~~GPU/VPU utilization (Parameter 10) — decide whether to include.~~ **Resolved (2026-09-10):** excluded from the common script's implementation, kept documented only — see Parameter 10's "Decision" note.
2. **Network I/O (Parameter 9)** has no literature reference specifically validating continuous runtime network monitoring as a *correlatable* metric for on-device AI workload profiling (as opposed to network-benchmarking-as-its-own-subject, e.g. RFC 2544). Include on engineering-practice grounds, flagged as literature-unverified for this specific use. Reviewed and kept during the 2026-09-10 parameter review.
3. **Core/SoC Voltage (Parameter 7)** and **Throttling State (Parameter 4)** are both sourced from vendor/community documentation, not peer-reviewed literature — reasonable given they are Pi-5-firmware-specific mechanisms with no generic academic treatment, but worth knowing if a reviewer asks for a citation. Both reviewed and kept during the 2026-09-10 parameter review.
4. ~~Not yet decided: single unified script/CSV vs. conditional inclusion.~~ **Resolved (2026-09-10):** all parameters except GPU/VPU clock and the two already-separate scripts (external power rig, Hailo accelerator) go into one common script, all sampled at a uniform `--interval` (default 1 Hz). GPU/VPU clock stays out entirely (see #1). No per-scenario conditional inclusion within the common script itself — a given run just uses whichever `--pid`/flags apply.
5. **Full 2026-09-10 parameter review outcome:** all 11 common-script parameters (1–3, 5–9, 11, 12) kept as originally drafted; Parameters 11 and 12 (per-process CPU/memory, per-process thread count) both require a `--pid` argument and will support multiple PIDs with recursive children-summing (for multi-process pipelines) when the script is written. Parameter 10 (GPU/VPU clock) excluded from the script, documented only. Parameters 13–16 (external power, NPU/Hailo metrics) unchanged — already in their own separate, already-written scripts. A candidate PMIC-temperature parameter was considered and discarded (redundant with existing thermal/voltage/throttling parameters, no documented Pi 5 threshold to interpret it against).
