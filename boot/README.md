# boot -- unattended Ubuntu Core Desktop boot measurement

Measures a **UC Desktop image boot**, first boot (install + seed) and later
run-mode boots, with the same harness for every variant (V0 shipped, V1-V5
re-packed seed sets).  The headline numbers are the ones the user asked for
(Home Assistant OS #5218 style): boot to a usable desktop, image size, cold
read of every mounted snap, and memory after settling.

    boot/run-boots.sh --variant V0 --master /path/V0-master.img \
        --out "$EROFS_SNAPS_WORK/boots/pilot" --first 2 --later 3 --label PILOT

One CSV row per boot (`runs.csv`), one timestamped serial log per boot
(`logs/<variant>-<kind>-<idx>/`), plus `manifest.txt`, `image.sha256`,
`host-sampler.log` (1 Hz contention samples) and `host-gate.log`.

> The early exploratory steps (Step 3a-3e, Step 6, Step S, Step 8) and their
> result directories are **not** included in this archive.  References to
> them below describe the development record.

## What one boot is

1. **Fresh qcow2 overlay** (`overlays/<variant>-first-<n>.qcow2`) backed by
   the variant master (raw image), `qemu-img create -b ... -F raw`.  First
   boots always start from a byte-identical never-booted image, so install
   mode + seeding really happen every time.  Amendment 4: the overlay is
   writable churn, so it lives in a **RAM scratch** (`--overlay-dir`, e.g.
   a RAM-backed tmpfs), and the NVMe master is only ever the read-only backing
   file.  A first + later boot pair shares one overlay, which is deleted
   (`--destroy`) as soon as the pair finishes.  `boot.json`'s `blockstats`
   (QMP `query-blockstats`) records the writes each node received, so a boot
   can be shown to write to the overlay and not to the master.
2. **QEMU**: 4 vCPU / 8 GiB, `-machine q35 -cpu host`, all qemu threads
   confined with `taskset` to `--cpuset` (default `6,11,14,26`) and each KVM
   vCPU pinned 1:1 via `query-cpus-fast`, the same scheme as
   `vm/launch-vm.sh`.  OS disk (the disposable RAM overlay)
   `cache=unsafe` (Amendment 4a: the host rule for disposable RAM
   overlays; guest flushes are no-ops, identically for every arm), while
   the NVMe master is only the read-only backing file.  UEFI from
   the qemu command: `-bios /usr/share/ovmf/OVMF.fd` (no TPM: the image's gadget
   does not use FDE), display `virtio-vga-gl` + `egl-headless,gl=on`, user
   networking with `hostfwd` port 2299 for emergencies.
3. **Serial console** (`-serial unix:...`), read by `bootrun.py`, every line
   written to the log with a host-relative timestamp (seconds since qemu was
   spawned, so firmware time is included).  This is the evidence channel and
   is captured for every boot, including the first boot's install-mode
   messages (grub "no such device: ubuntu-boot", initramfs installer, seeding).
4. **Guest probe** (`guest-probe.sh`, uploaded over SSH and run as a detached
   guest process writing `/run/ucd/probe.out`, which `bootrun.py` polls with
   short SSH round-trips): as soon as run-mode root ssh answers, a **passive
   wait** polls the guest journal (one short read-only ssh command every 5 s)
   until the session-ready marker exists; only then is the probe started, so
   no probe load lands inside the measured window (C.1 review).  The wait is
   recorded (`marker_seen_s`, `probe_wait_source`,
   `probe_start_after_marker_s` in the CSV).  The probe then waits for
   `session ready`, samples memory 150 s later, drops the page cache and
   cold-reads every file of every mounted snap, then collects
   `systemd-analyze` / unit / journal evidence.  The harness, not the probe,
   powers the guest off after fetching the output.
   The probe arrives over SSH, not the console: the console tty does not submit
   a line on LF (CR is required), interactive prompts are not
   newline-terminated, and a console-driven login is therefore fragile.  Root
   SSH with a key baked in at build time (`--ssh-authorized-keys`) works from
   the moment the run-mode sshd is up (~93 s on a first boot, ~16 s on a later
   boot) and is checked to be in `mode=run`
   (`/var/lib/snapd/modeenv`) before the probe starts.
   Why detached and file-polled: the older `ssh root 'bash -s'` streaming form
   connected but emitted nothing on the go-build images (C.2e), and any ssh or
   console hiccup killed the probe and lost the measurement.  A detached probe
   survives sshd restarts and client timeouts, and the lines collected before a
   failure are still in the log/CSV.  Every probe line scanned must end with a
   newline (`wc -l`), so a half-written line is picked up on the next poll.
   The probe's scalar counters are `value=<n>` pairs (`snap_connections_count`,
   `avc_denied`) so `bootrun.py` can put them in `summary` and the CSV.
5. **Later boots** reuse the overlay a first boot created (round-robin), so
   they are ordinary run-mode boots on real, already-seeded disk state after
   a clean poweroff.

## Markers (definition, in guest-monotonic seconds)

| marker | source |
| --- | --- |
| `seeded_s` | `snapd.seeded.service` `ActiveEnterTimestampMonotonic` |
| `graphical_target_s` | `graphical.target` `ActiveEnterTimestampMonotonic` |
| `session_ready_s` | **later of** the user manager's `graphical-session.target` ("Reached target", journal `--user-unit`) and gnome-shell's `GNOME Shell started at ...` journal record.  Both are single journal events, so the marker is exact and needs no polling.  Fallbacks, in order: the live poll, then `graphical.target`.  The chosen source is in the CSV (`session_ready_source`).  Known image limitation (2026-12-01): `journalctl --user-unit=graphical-session.target` returns nothing on this UC image, so the marker is the gnome-shell record; `user_graphical_target_s` is empty and the rule degrades to that one event. |
| `ready_live_s` | first live poll tick at which the autologin user's *seat* session is **active and wayland** (`loginctl`, the seatless "manager" session record of the same uid is skipped) and a live `gnome-shell` process exists for uid 1000.  Polled every 200 ms; also checked to stay true for 2 s (`ready_stable`).  It does **not** ask the session bus: the UC base ships no `gdbus`/`dbus-send`.  It fires ~5 s before the journal marker (process up vs. shell finished starting). |

Why two: the journal events are exact but cannot start a timed wait; the poll
can, but is delayed by login/poll latency and by the shell's D-Bus coming up
a moment after the process starts.  They are reported side by side; a gap
> 3 s is flagged as a robustness problem for that boot.

`snapd_seeded` etc. are converted to wall-clock-relative seconds with

    elapsed_from_qemu_start = (epoch - mono)_median + marker_mono - host_t0

using three (mono, epoch) pairs printed by the probe, so firmware/grub time
(about 5.5 s here) is included, as "from qemu start" requires.

## Cold read and memory

The seed partition's usage is recorded every boot (`df -B1` of every vfat
mount; `ubuntu-seed` is the one the size budget uses), as `seed_used_bytes`,
`seed_size_bytes` and `seed_avail_bytes` in the CSV.  It is a hard constraint
(the gadget declares 7000M), not a percentage.

* **Cold read**: `sync; echo 3 > /proc/sys/vm/drop_caches`, then, per
  `squashfs`/`erofs` mount in `/proc/mounts`, `find <mnt> -xdev -type f -exec
  cat {} +`.  Per-mount wall time, file count and byte count are recorded,
  plus the `/proc/diskstats` read-sector delta for every block device (loop
  devices per snap included).  Runs 150 s after session ready, after the
  memory sample, so the read does not contaminate it.
  **Sectors are reported for the backing disk only** (`vda`): the disk, its
  partitions (`vdaN`) and the per-snap loop devices all re-count the same
  reads, so the old all-device sum was a 3-4x inflation (14.98M sectors
  recorded against an 11.87 GB payload).  `coldread_sectors` is the `vda`
  delta, `coldread_sectors_alldev` keeps the old sum for reference, and
  `coldread_disk_dev` names the device used.
* **Memory at 150 s after the reported session-ready marker**: `SUnreclaim`,
  `MemAvailable`, `Cached`, `Slab`, `Shmem`, `AnonPages`; `Cached`/
  `SUnreclaim` again after the cold read (`cached_after_coldread_kb`), which
  is the page-cache cost of the whole mounted snap set per variant.  The
  anchor is the journal marker the report uses (`session_ready_journal`), not
  the live poll: the CSV records `mem150_anchor_s` (the anchor, equal to
  `session_ready_s`) and `mem150_delay_s` (actual delay, >= 150 s).

## Validity / contention

`bench/host-gate.py` samples the host at 1 Hz for the whole session (it is
the Step 3e guard, reused unchanged): load1, busy, other-qemu CPU%, swap and
MemAvailable.  The gate must report `ok` (load1 < 16, busy over 10 s < 0.50,
other qemu < 100%) before every boot; per boot the CSV records
`host_load1_before`, `host_load1_max` and `cotenant_max_pct` over the boot
window.

`boot/rules.py` (unit-tested in `tests/test_boot_rules.py`) applies the
pre-registered Amendment-3 validity rules **per boot**:

* **co-tenant**: `valid=0`, reason `cotenant`, when *any* 1 Hz sample inside
  the boot window (`qemu spawn-1 s .. poweroff+1 s`) saw a cotenant's qemu
  above 100% of one host CPU.  The row is kept (never silently dropped) and
  `run-boots.sh` replaces the boot - a fresh overlay again for a first boot -
  up to `--replace-cap` attempts (default 3), each waiting for a clean gate
  first.  This is the C.1 finding: three pilot later boots ran at 376-752%
  co-tenant CPU and were still recorded as valid.
* **cgroup**: `valid=0`, reason `cgroup-anon` when this task's cgroup already
  held more than 16 GiB of anonymous memory, or `cgroup-current` above 20 GiB
  of `memory.current`, when qemu was spawned.  `memory.stat`
  anon/file/shmem/slab and `memory.high` are recorded per boot in
  `hostmeta.json` and as `cgroup_anon_start_bytes`,
  `cgroup_memory_current_bytes` and `cgroup_memory_high_bytes` in the CSV.
* **no-host-samples** (a boot outside the sampler's coverage) is invalid too,
  so a missing guard can never look like a clean run.
* A boot that fails for a *content* reason (no session, probe timeout, boot
  loop) is a result, not contention, and is never replaced.

`cache-drop.py` evicts this task's own page cache for the master and overlay
(`posix_fadvise(DONTNEED)`, no root) before **and after** every boot, so each
boot starts from the same pre-staged state instead of inheriting whatever the
previous boot left in cache (Amendment 3).  `bootrun.py` also drops for its
own invocations and records the result in `boot.json` (`cache_drop`); the
harness records both drops in `hostmeta.json` (`cache_drop_pre`,
`cache_drop_post`) and `memory.current` after the pre-boot drop
(`cgroup_memory_current_bytes`).  The images are 21.5 GB each and their cache
is charged to the task's memory cgroup; without the drop `memory.current`
starts at `memory.high` (24 GiB) and qemu's guest-RAM faults stall behind
reclaim/throttling -- the C.2e boots that went silent mid-boot all started at
25.7 GB.

## Files

| file | role |
| --- | --- |
| `run-boots.sh` | session driver: overlays, gate, per-boot invocation, CSV |
| `bootrun.py` | one boot: qemu, vCPU pinning, serial console, SSH, probe, JSON |
| `guest-probe.sh` | in-guest probe (markers, 150 s memory, cold read, evidence) |
| `cache-drop.py` | evict this cgroup's clean page cache for the images |
| `mkrow.py` | one JSON -> one CSV row |
| `README.md` | this file |

## Known limits

* The guest is driven over key-based root SSH (the serial console is the
  evidence channel only); the image must be built with
  `--ssh-authorized-keys` and a root password is not used.
* `--ssh-port` is re-probed before each boot: qemu cannot bind the previous
  boot's port while the old ssh connections are in TIME_WAIT.
* `llvmpipe` vs host GL: the VM uses `virtio-vga-gl` with `egl-headless`, so
  the guest gets the host GPU.  All variants run identically, so a GPU
  difference from the 2026-09-27 baseline affects the level, not the
  comparison.
* vCPU pinning: the whole qemu process is confined to `--cpuset` with
  `taskset` and each KVM vCPU thread is pinned 1:1 afterwards
  (`query-cpus-fast` + `taskset -pc`, the `vm/launch-vm.sh` scheme); the
  resulting pins are recorded per boot in `boot.json` (`vcpu_pins`).
* The snapshot of the host page cache is not controlled: the master image
  backing file is read through the host page cache by design (the OS disk
  overlay itself is `cache=unsafe` on tmpfs, Amendment 4a).  First boots warm
  it after the first run; this is
  recorded, not "fixed", because the sweep interleaves variants.
