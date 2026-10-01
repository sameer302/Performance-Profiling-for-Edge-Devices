# OS Choice for Raspberry Pi 5

Discussion of which operating system to run on the Raspberry Pi 5 for this project. Motivated by the observation that running a full desktop OS (with display drivers, compositor, desktop services) on a device that will be used headless for performance monitoring is wasted RAM/CPU/disk — and per `Edge_Device_Experiment_Guidelines.md`, unnecessary background load directly confounds performance measurement.

---

## OS options

| OS | What it is | Pros | Cons | Driver/HAT/Accelerator difficulty |
|---|---|---|---|---|
| **Raspberry Pi OS (64-bit, Desktop)** | Official Debian-based image, full desktop | Huge community; most tutorials assume this; everything pre-configured out of the box | Desktop environment (X11/Wayland + compositor + services) runs even headless unless manually stripped — wastes RAM/CPU | **Easiest.** Official one-line installs (e.g. `sudo apt install hailo-all` for the Hailo AI kit); GPIO/camera/`raspi-config` all first-party and pre-validated against this exact kernel. |
| **Raspberry Pi OS Lite (64-bit)** | Same official image, no desktop packages | Smallest official-support footprint; well-tested for headless/server use | Still Debian's general-purpose defaults (some background services like `rsyslog`, `cron`, `avahi-daemon` you may want to trim further) | **Same as Desktop** — identical kernel/firmware, just missing GUI packages. Same one-line accelerator installs work exactly the same way. |
| **Ubuntu Server (ARM64)** | Canonical's official Pi image, headless by default | Newer kernel/toolchain cadence than Raspberry Pi OS sometimes; apt ecosystem is huge; good for matching a cloud/CI environment built on Ubuntu | In simple terms: Ubuntu Server quietly runs more background stuff by default than Pi OS Lite — things like `cloud-init` (tries to auto-configure the device like a cloud VM on every boot), `snapd` (Ubuntu's own separate app-packaging service), and `netplan` (a network-config layer Pi OS Lite doesn't bother with). None of it does anything useful for a single Pi sitting on a desk, but it still quietly eats a bit of RAM/CPU just by existing — that's the "heavier base" than Pi OS Lite. | **Harder than Pi OS.** Basic GPIO/I2C/SPI works fine (mainline kernel), but polished one-command accelerator installs (e.g. Hailo's) mainly target Raspberry Pi OS — expect manual `.deb` installs or building from source. |
| **Ubuntu Core** | In simple terms: think of how a phone works — apps come from an app store, each app is sandboxed, and the phone updates itself in the background, automatically rolling back if an update fails. Ubuntu Core applies that exact model to the whole OS, aimed at IoT devices sitting unattended in the field. Everything is a "snap" (a self-contained package with its own dependencies bundled in), and system updates swap the whole image atomically instead of patching files in place. | Built for fleets of unattended devices deployed far away — updates are safe (all-or-nothing, auto-rollback) so a bad update can't brick a device nobody can walk up to | Runs a `snapd` background service just to manage all this; the snap-packaging model adds indirection that fights "know exactly what's running" for clean benchmarking; a lot of overhead for a single actively-developed rig on a desk | **Hardest of the mainstream options.** Hardware access from inside a snap requires explicitly declared permissions ("interfaces"), and most vendor accelerator SDKs (e.g. Hailo's runtime) aren't packaged as snaps at all — you'd have to snap-package it yourself. |
| **DietPi** | Debian/Raspberry Pi OS base, aggressively minimized + has a menu-driven optimizer | Very low idle RAM/CPU footprint out of the box; built-in tools to disable/tune services; still Debian-compatible so most drivers still work | Smaller community than Pi OS itself; occasional lag adopting Pi 5-specific fixes since it's a derivative, not the primary vendor image | **Nearly as easy as Pi OS** — same Debian/kernel base — but it doesn't ship Raspberry Pi's own apt repos by default, so you add those yourself before something like `hailo-all` becomes available. |
| **Arch Linux ARM / Manjaro ARM** | Rolling-release, minimal-by-default | Extremely lean base; you control every installed package; latest kernels/software | Rolling release = version drift over time, which actively fights the "freeze package versions, ensure reproducibility" principle; smaller/slower community support for Pi-5-specific hardware quirks; more manual maintenance | **Manual.** Basic GPIO/I2C/SPI works, but no official vendor accelerator packages exist — expect to compile the Hailo runtime and similar SDKs from source yourself. |
| **Alpine Linux** | musl-libc, extremely minimal, security-focused | Tiny footprint (can run in tens of MB RAM at idle); fast boot | Real risk of fighting the OS instead of doing the actual project | **Hardest for software compatibility.** musl libc breaks binary compatibility with most glibc-built vendor SDKs and Python wheels (TensorFlow Lite, Hailo runtime) — expect to compile everything from source, if it works at all. |
| **Custom Yocto/Buildroot image** | You build the entire OS image yourself, include only what you need | Absolute minimum footprint, maximum reproducibility (image is fully specified/versioned), no unnecessary daemons at all | High setup cost and expertise required; overkill unless this becomes a long-running production fleet, not a benchmarking rig | **Fully manual.** Raspberry Pi's `meta-raspberrypi` and Hailo's own Yocto layer both exist, but integrating them into your own image is real embedded-engineering work, not a checkbox. |
| *(Related, not a distro)* PREEMPT_RT-patched kernel on any of the above | In simple terms: a normal Linux kernel is tuned for good *average* throughput — a high-priority task can occasionally wait a few milliseconds because the kernel won't interrupt something else mid-operation. PREEMPT_RT is a kernel patch (largely merged into mainline now) that makes almost everything interruptible, so an urgent task gets the CPU almost immediately — at some small cost to average throughput. | Gives deterministic low-latency scheduling — matters for things like robotics motor control or audio, where missing a deadline by milliseconds is an actual failure | Adds complexity for no benefit unless there are real RT deadlines — this project is about *measuring* performance, not *guaranteeing* it, so likely unnecessary | N/A — a kernel patch, not a driver/accelerator concern by itself. |

---

## What OS do research papers actually use on Pi 5 / SBCs?

Checked directly rather than assumed: the arXiv paper **"An Evaluation of LLMs Inference on Popular Single-board Computers"** (arXiv:2511.07425) states plainly that its Raspberry Pi 4 and Raspberry Pi 5 both ran **Raspberry Pi OS (64-bit, Bookworm edition)**, while the Orange Pi 5 Pro in the same study — a board with no equivalent official vendor OS — ran **Ubuntu Server 24.04 (64-bit)**. This matches the general pattern across edge-AI benchmarking literature: papers default to **whatever OS the board vendor officially ships** (Raspberry Pi OS for Raspberry Pi, JetPack — itself Ubuntu-based — for NVIDIA Jetson), and only fall back to a generic distro like Ubuntu Server when the board has no strong vendor OS of its own. This is mostly about reproducibility: readers can replicate the exact setup, and ML framework wheels/vendor SDKs are validated against the official OS first. Exotic minimal OSes (Alpine, Arch, custom Yocto) essentially don't appear in AI-benchmarking papers — they show up in embedded-systems-engineering papers about building a product, a different research area.

Not verified by direct quote: the specific OS used in the IEEE 2025 "Benchmarking Edge AI Platforms" paper (Jetson/Pi 5/Coral TPU) cited in `parameters.md` — its abstract/summary don't state the OS explicitly, and inferring "probably Raspberry Pi OS" without a direct quote would be a guess, not a verified fact.

---

## Decision factors

1. **Accelerator/driver support** — if pairing Pi 5 with a specific AI accelerator (e.g. Hailo AI kit, Coral USB), vendor support is usually Raspberry Pi OS first, Ubuntu second, everything else "you're on your own." This alone rules out Alpine/Arch/Yocto unless driver archaeology is acceptable.
2. **Reproducibility vs. freshness** — the guidelines doc emphasizes frozen, documented versions. A fixed-release OS (Raspberry Pi OS, Ubuntu LTS, DietPi) is easier to pin than a rolling release (Arch/Manjaro).
3. **Footprint budget** — how much idle RAM/CPU is tolerable as "OS noise" in measurements? Lite/DietPi/Alpine/Yocto minimize this; Desktop images maximize it.
4. **Effort vs. control tradeoff** — Yocto/Buildroot gives total control but costs real engineering time; Lite/DietPi give ~90% of the benefit for a fraction of the effort.
5. **Community support & debugging speed** — when something breaks on real hardware, how fast can an answer be found? Raspberry Pi OS > Ubuntu > DietPi > Arch/Manjaro > Alpine/Yocto, roughly.
6. **Fleet vs. single-device** — if this stays a single benchmarking rig, Ubuntu Core's atomic-update/fleet-management strengths are wasted overhead; if eventually deploying many devices in production, that calculus flips.
7. **Need for GUI ever** — even "occasionally," e.g. debugging a camera feed visually — favors keeping Desktop available (or SSH + X-forwarding on Lite) over something stripped so far it can't run a GUI app at all.

---

## Recommendation for this project

For this project's case (headless Pi 5, external power rig, need for driver-supported accelerators, and a guidelines doc that explicitly values reproducibility and minimal background load): **Raspberry Pi OS Lite (64-bit)** remains the strongest default — it uniquely satisfies factors 1, 2, and 5 simultaneously, with DietPi as the natural fallback if Lite's residual services still prove too heavy after profiling them. This also matches what the edge-AI benchmarking literature itself defaults to (see previous section).

---

## Open questions / follow-ups

*(to be added)*
