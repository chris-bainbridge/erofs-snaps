# C.5 boot sweep -- PRE-REGISTERED RUN PLAN (committed before the first data boot)

Amendment 2 (2026-12-01, user-approved) makes UC Desktop boot-to-desktop
time vs size the headline result; Amendments 3, 4, 4a and 5 amended the
arms, the I/O policy and V5's flags before any data.  This file is the C.5
run plan, written and committed **before the first measured boot**, and is
binding: no rule below changes after data collection starts.  If something
breaks the protocol, the sweep stops and reports rather than adapting.

Companion files (all committed in the same commit as this plan):
`plan.tsv` (the exact seeded session order), `run-sweep.sh` (the runner),
`analyse.py` (the analysis), `sizes.tsv` (C.3 size/build inputs),
`conns-smoke/<arm>.txt` (each arm's Amendment-3 connection set from its
smoke boot).

## Arms

Seed snaps are the 26 blobs of the V0 image; `pc-kernel` stays squashfs in
every arm (signed grub loop-mounts it in install mode).  Every arm except
V0 is assembled with the C.3a low-write pipeline (streaming conversion in a
RAM scratch, one sparse copy of the finished image to NVMe).

| arm | flags | format | master |
|---|---|---|---|
| V0 | shipped as-built (xz/lzo/zstd squashfs 128K) | product reference | `c1/V0-gobuild.img` |
| V0L | each blob's shipped compression + 128K block | squashfs | `c3/V0L/V0L-master.img` |
| V1 | `-comp zstd -b 131072` | squashfs | `c3/V1/V1-master.img` |
| V2 | `-zlz4hc,12 -C4096` | erofs | `c3/V2/V2-master.img` |
| V3 | `-zzstd,9 -C65536 -Efragments,ztailpacking` | erofs | `c3/V3/V3-master.img` |
| V4 | `-zzstd,9 -C262144 -Efragments,ztailpacking` | erofs | `c3/V4/V4-master.img` |
| V5 | `-zzstd,19 -C262144 -Efragments` (Amendment 5) | erofs | `c3/V5/V5-master.img` |

V0 is the product reference (133 connections, store-asserted blobs); V0L is
the decision baseline (106 connections, all-local repacked blobs).  The
decision rule is applied to V1-V5 against V0L only.  Master paths are under
`$EROFS_SNAPS_WORK/`; sha256 and sizes are in `sizes.tsv` and
each arm's BUILD-RECORD.

## Sample size, sessions and order

* **N = 5 overlay sessions per arm.**  One session = one fresh qcow2 RAM
  overlay + **1 first boot** (install + seed) + **2 later boots** on that
  same overlay (run mode, after a clean power-off) = 5 first boots and 10
  later boots per arm.  7 arms x 5 sessions = 35 sessions, 105 boots.
* **Order is randomised in blocks**: five blocks, each containing all seven
  arms exactly once in a randomly shuffled order.  The order is fixed by
  `random.Random(20261202)` and is committed in `plan.tsv` (block,
  position, arm, MAC, session id).  The runner follows `plan.tsv` in order;
  it never re-orders.
* A session is one `boot/run-boots.sh --first 1 --later 2` invocation, one
  VM at a time, MAC from `plan.tsv` verified free before the session.

## Validity and replacement (strict, pre-registered)

* **Co-tenant rule (Amendment 3 / Step 3e, unchanged):** a boot is INVALID
  if any 1 Hz host sample inside its window (qemu spawn -1 s .. poweroff
  +1 s) saw **a cotenant's qemu above 100% of one host CPU**
  (`cotenant_max_pct > 100`).  The other pre-existing rules apply
  unchanged: cgroup anonymous memory > 16 GiB or `memory.current` > 20 GiB
  at spawn, and missing host samples, also invalidate.
* An invalid boot is **kept in the CSV** and replaced: the runner waits for
  a quiet gate (`load1 < 16`, busy < 0.50, other qemu < 100%) and retries.
  **Cap: 3 replacements per scheduled boot** (`--replace-cap 4` = 1 attempt
  + 3 replacements).  A first-boot replacement starts from a never-booted
  overlay again.
* If a scheduled boot is still invalid after the cap, or fails for a
  content reason, the **slot is recorded MISSING** (session `MISSING`
  marker, reason in `SUMMARY.txt`) and is never retried.  Its arm's N falls
  by one for the affected metric, and RESULTS.md reports the shortfall.
* A boot that fails for a content reason (no session, probe timeout, boot
  loop, failed units) is a **result, not contention**: it is kept, never
  replaced, and treated as a correctness regression.
* **Connection-set rule (Amendment 3):** each boot's `snap connections` set
  must equal the arm's smoke set in `conns-smoke/<arm>.txt`; a mismatch
  makes the run a correctness regression and is reported, not silently
  dropped.
* **Stop rule:** if three consecutive sessions end with a missing slot, the
  runner writes `PAUSED-REPORT.txt` and exits instead of burning more
  replacements.  (Pre-registered: do not fight cotenants' VMs for more
  than ~2 h; a paused sweep is resumed later, finished slots skipped.)

## Controlled conditions

* **One VM at a time**, 4 vCPU / 8 GiB, qemu threads confined to
  `--cpuset 6,11,14,26` and each KVM vCPU pinned 1:1 (the Step 3 scheme).
* **OS disk:** per-session qcow2 overlay in a RAM scratch, `cache=unsafe`
  (Amendment 4a, identical for every arm); the NVMe master is only the
  read-only backing file.  Boots must write **0 B to the NVMe master**;
  verified per session from QMP `query-blockstats` (`boot.json`
  `blockstats`) and the master's mtime.
* **Master page cache evicted before every session** (`boot/cache-drop.py`,
  which run-boots also applies before and after every boot).
* UEFI OVMF (no Secure Boot), `virtio-vga-gl` + egl-headless, serial
  console captured for every boot.
* Host contention is sampled at 1 Hz for the whole session
  (`host-sampler.log`), and `load1`, `cotenant_max_pct`, cgroup memory and
  steal are recorded per boot in the CSV.

## Metrics (Amendment 2 definitions)

Per arm, on valid boots:

* **size**: seed partition bytes and the same excluding `pc-kernel`, as a
  percentage of V0L's excl-kernel size; per-snap bytes in `seed-audit.tsv`;
* **build**: conversion wall time, `mkfs.erofs`/`mksquashfs` wall time for
  the gnome-46-2404 payload at 16 and 4 workers, build.sh wall time;
* **primary**: later-boot run-mode time to desktop session ready
  (`session_ready_s`: later of the user manager's graphical-session target
  and gnome-shell's "GNOME Shell started" journal record);
* **co-primary**: first-boot time to session ready and the `snapd.seeded`
  duration (`seeded_s`), both from first boots;
* `graphical.target` time on later boots, reported alongside;
* **cold read** of every file in every mounted snap after `drop_caches`:
  wall seconds and MB/s, on the backing disk only (`vda` sectors);
* **memory** 150 s after the reported session-ready marker on later boots:
  `SUnreclaim`, `MemAvailable`, `Cached`;
* correctness per boot: failed units, mount pattern (V0/V0L/V1 30
  squashfs; V2-V5 28 erofs + 2 squashfs), connection set, AppArmor denials.

## Analysis (pre-registered)

`results/c5/analyse.py` (committed with this plan):

* per arm: **median and mean with a 95% percentile bootstrap CI** (10,000
  resamples, seed 424242) for later-boot session ready, first-boot session
  ready, `seeded_s`, `graphical.target`, cold-read seconds and MB/s,
  `SUnreclaim`, `MemAvailable`, `Cached`; size and build facts from
  `sizes.tsv`;
* **decision rule vs V0L**, per arm: later-boot session ready >=5% faster
  **and** first-boot seeding >=15% faster, each with **Welch two-sample
  t-test p<0.001 after Holm correction across V1-V5** (Holm applied
  separately within each of the two metric families), **Cohen d >= 0.8**
  (negative d = faster) on both metrics, seed size excluding pc-kernel
  **<= 110% of V0L**, and **no correctness regression** (no failed units,
  expected mount pattern, connection set equal to the arm's smoke set).
  An arm meeting all of these is "migrate"; anything less is reported as a
  measured result for that arm, with its effect size and CI.
* RESULTS.md is written in the HA #5218 style: arm, flags, seed size excl.
  kernel and % V0L, mkfs time 16w/4w, first boot, later boot, cold read,
  memory, plus the decision outcome per arm and the validity counts.

## Execution and resilience

* `run-sweep.sh` is resumable: a session whose directory holds `COMPLETE`
  or `MISSING` is skipped, a partially-run session is kept as
  `<session>.attempt-<utc>` and re-run from scratch.
* After every session the runner writes `SUMMARY.txt`, `PROGRESS.txt`, the
  CSV/logs and a git commit, so a crash loses at most the session in
  flight (never more than one block).
* Expected wall time 8-10 h (V0L sessions are the slow ones: its later-boot
  cold read alone is ~42 s).  The sweep runs unattended; the analysis and
  RESULTS.md are produced after it finishes.

## Commit discipline

Each session commit adds that session's `runs.csv`, `boot.json`s, serial
and probe logs, `host-sampler.log`, `SUMMARY.txt` and the STATUS marker.
The runner's own log is `results/c5/logs/runner.log`.  No result may be
reported from a single boot; every number in RESULTS.md comes from the
`analyse.py` output over all valid boots of the arm.
