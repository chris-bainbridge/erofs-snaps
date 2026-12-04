# C.7 headless Ubuntu Core 26 (IoT) check -- PRE-REGISTERED PLAN

Status: **binding, written and committed before the first data boot**.  This
is Amendment 6 of the EROFS-for-snaps investigation: a cheap
headless sanity check for Ubuntu Core IoT at 1 vCPU / 512 MB, xz vs squashfs
zstd.  It is not a decision rule; the C.6 result stands.  No rule below
changes after data collection starts; if the protocol breaks, the sweep
stops and reports.

Companion files, committed with this plan: `plan.tsv` (the exact session
order and MACs), `run-sweep.py` (resumable driver), `boot-c7.py` (one boot),
`probe-c7.sh` (guest probe), `analyse.py` (analysis), `sizes.tsv`,
`seed-inventory.tsv` (official blob inventory), `<arm>/seed-audit.tsv`
(blobs as actually seeded), and `<arm>/BUILD-RECORD.md`.

## Arms

Official image: `ubuntu-core-26-amd64.img` (cdimage stable 26,
2026-05-06, xz `be0e82c2...6780`, 3,896,508,416 B).  Its seed has five
squashfs blobs, all shipped xz/128K: console-conf 88, core26 380, pc 227,
pc-kernel 3419, snapd 26865 (`seed-inventory.tsv`).  Both arms are assembled
from those blobs with stock ubuntu-image 3.10.10 into one dangerous core26
model (brand and account key supplied by the build), with a
signed `system-user` assertion for a test account (sudoer, key-only SSH).  Stock pc gadget, stock snapd, stock pc-kernel contents;
no EROFS kernel or snapd fork.  Both arms are all-local/unasserted and seed
the same five snaps, hence one identical connection set
(`network:console-conf:network`, count 1; verified in both smoke boots).

| arm | recipe |
|---|---|
| IoT-xz | every blob repacked with its shipped compression/block size (`-comp xz -b 131072`, C.3 V0L recipe) |
| IoT-zstd | console-conf/core26/pc/snapd repacked `-comp zstd -b 131072` (C.3 V1 recipe); pc-kernel is the **same xz/128K repack as IoT-xz** |

pc-kernel is constant across arms because the signed grub in install mode
loop-mounts the kernel snap with its own squashfs driver, which cannot read
zstd: a zstd pc-kernel image does not boot (`error: unknown filesystem`).
This was observed in the pre-data smoke build and is the C.5 V1/V0L
bootloader constraint, not a format result.  The final kernel blob is
byte-identical in both masters (`d543a726...`).  Per-blob content/metadata
equality against the official blob is proven by the streaming manifest
check (empty `.verify`), and `<arm>/seed-audit.tsv` compares the sha256 of
every blob as actually seeded with the repacked input.

Masters (one sparse copy-out per arm, <= 40 MB/s, in
`$EROFS_SNAPS_WORK/c7/`):

| arm | sha256 | seed used (bytes) |
|---|---|---|
| IoT-xz | `e6d21a4bc21fd970a684569992afb7fe0b2f02b0ff70515c6491dfd0772023b4` | 522,997,760 |
| IoT-zstd | `0c9384159f76ee4638979398741b94c0c0eea943605e9ee828df165e8eac2a85` | 535,166,976 |

Reference smoke (unmodified official image, asserted, 512 MB): reaches the
console-conf prompt at 31.8 s from qemu start (`Press enter to configure.`)
and has no SSH (no authorised key by design); recorded in the private
development history.
The official image cannot be driven headlessly, so it is reference only.

## Sample, blocks and order

* **N = 5 sessions per arm.**  One session = one fresh qcow2 RAM overlay +
  **1 first boot** (install + seed) + **2 later boots** on that same overlay.
  10 sessions, 30 scheduled boots.
* **Randomised blocks**: five blocks, each containing both arms once in a
  shuffled order, fixed by `random.Random(20261203)` and committed in
  `plan.tsv` (block, pos, arm, MAC, session id).  The runner follows
  `plan.tsv`; it never re-orders.
* MACs are the reserved range `52:54:00:00:00:01..0a`; the runner verifies
  the MAC is not in any running qemu before each session.

## Environment and validity (strict, pre-registered)

* One VM at a time, `-smp 1 -m 512`, headless (`-display none`), OVMF (no
  Secure Boot), qemu pinned to host core 6 (`taskset -c 6`), user networking
  with `hostfwd` port 2399.
* OS disk: per-session qcow2 overlay in a RAM scratch, `cache=unsafe`; the
  master on NVMe is the read-only backing file and must receive 0 writes
  (QMP blockstats recorded per boot).
* **Cache drop** of this task's page cache for the master and overlay before
  every session and before every boot (`boot/cache-drop.py`).
* **Co-tenant rule (unchanged from C.5):** a boot is INVALID if any 1 Hz
  host sample inside its window (qemu spawn -1 s .. poweroff +1 s) saw
  a cotenant's qemu above 100% of one host CPU (`max_qemu_other_cpu_pct >
  100`), or if the window has no host samples, or if this task's cgroup held
  > 16 GiB anon or > 20 GiB `memory.current` at spawn.
* An invalid boot is kept in `runs.csv` and replaced after a quiet gate;
  **cap 3 replacements per scheduled slot** (4 attempts).  A first-boot
  replacement starts from a never-booted overlay.  Still invalid after the
  cap -> the slot is `MISSING`, never retried; N falls by one and RESULTS
  says so.  A content failure (no SSH in 10 min, probe timeout, failed
  units) is a result, not contention: kept, never replaced.
* **Connection-set rule:** the `snap connections` set on every boot must
  equal the smoke set (1 entry).  A mismatch is a correctness regression and
  is reported, not dropped.
* **Stop rule:** three consecutive sessions ending with a missing slot ->
  write `PAUSED-REPORT.txt` and stop.  The sweep is resumable; finished
  sessions (COMPLETE or MISSING) are skipped.

## Metrics (Amendment 6 definitions)

* **first boot ssh-ready**: host seconds from qemu spawn to the first
  successful run-mode check as the test account (`mode=run` in modeenv); 1 s poll.
* **seeded** (first boot): `snapd.seeded.service` `ActiveState=active`
  (also read as `ActiveEnterTimestampMonotonic`), mapped to qemu-start
  seconds with the guest's three (mono, epoch) clock pairs; the host wait
  time is recorded too.
* **later boot ssh-ready**: same marker on later boots.
* **mem150**: `MemAvailable`, `SUnreclaim`, `Cached`, `MemTotal` sampled
  150 s after the probe starts; the probe starts only after SSH is up, so
  the sample is at the SSH-ready marker + 150 s + the recorded probe startup
  delay.  The probe sleeps passively (no journal polling) during that
  window.
* **PSI**: `/proc/pressure/memory` some/full lines at the mem150 sample.
* **OOM**: `oom_kill` from `/proc/vmstat` and count of "Out of memory:
  Killed process" / "oom-kill:" in the boot's dmesg, at the mem150 sample.
* **seed size per arm**: `df -B1 /run/mnt/ubuntu-seed` used bytes (later
  boots).
* Correctness per boot: connection set, `failed_units`, mount pattern
  (9 squashfs entries), `snap list`.

## Analysis (pre-registered, descriptive)

`analyse.py` reports, per arm on valid boots:

* median and 95% percentile bootstrap CI (10,000 resamples, seed 424242) for
  first-boot ssh-ready, seeded, later-boot ssh-ready, MemAvailable,
  SUnreclaim, Cached, seed used;
* Welch two-sample t-test p and the % change of zstd vs xz for each metric.

These are descriptive guideline numbers, **not** a decision rule.  No
Holm correction or effect-size threshold is applied; RESULTS.md says so.

## Fallback (Amendment 6)

If **both** arms fail to reach SSH within 10 min in their first scheduled
session (content failure, not contention), record "512 MB not bootable,
format-independent" and run the same plan once at 1 GiB, labelled fallback.
If only one arm fails, report that as a format-dependent finding.  (Pre-data
smoke showed both arms boot at 512 MB, so this is not expected.)

## Execution and commits

`run-sweep.py` writes one session directory per `plan.tsv` row, appends to
`runs.csv`, writes `SUMMARY.txt` and `COMPLETE`/`MISSING`, and makes one
commit per session.  The runner's log is `logs/runner.log`.  RESULTS.md is
produced only from `analyse.py` over all valid boots; no result is reported
from a single boot.
