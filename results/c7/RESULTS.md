# C.7 headless Ubuntu Core 26 (IoT) check -- RESULTS

Amendment 6 of the EROFS-for-snaps investigation: a cheap
1 vCPU / 512 MB headless sanity check for Ubuntu Core IoT, xz vs squashfs
zstd.  This is a descriptive guideline, **not** a decision rule; the C.6
result stands.

Pre-registered plan: `PLAN.md`, committed before the first data boot.  Analysis: `analysis.json`, `analysis.txt` (produced by `analyse.py`
over every valid boot of all 10 sessions).

## Seeds and arms

Official image `ubuntu-core-26-amd64.img` (cdimage stable 26, 2026-05-06,
3,896,508,416 B, sha256 `be0e82c2...6780`).  All five seed blobs ship
**xz/128K**:

| blob | revision | size (B) | sha256 |
|---|---|---|---|
| console-conf | 88 | 16,769,024 | `4aab7c8d...5ba5` |
| core26 | 380 | 68,288,512 | `9b7f510c...4326` |
| pc (gadget) | 227 | 1,855,488 | `bc07d323...74d2` |
| pc-kernel | 3419 | 386,187,264 | `9de3fad1...2a68` |
| snapd | 26865 | 51,654,656 | `295983a7...a100` |

Full inventory in `seed-inventory.tsv`; the blobs as actually seeded in
`<arm>/seed-audit.tsv` (every sha256 matches the repacked input).

| arm | recipe | seed used (B) | vs xz | master sha256 |
|---|---|---|---|---|
| IoT-xz | all five blobs repacked xz/128K (V0L recipe) | 522,997,760 | 100.0% | `e6d21a4b...23b4` |
| IoT-zstd | console-conf/core26/pc/snapd repacked zstd/128K (V1 recipe); pc-kernel the same xz/128K repack | 535,166,976 | 102.3% | `0c938415...2a85` |

Both arms are all-local/unasserted under one dangerous core26 model
(system-user test account, key-only SSH) and seed the same five snaps.  The
`pc-kernel` is byte-identical in both arms (`d543a726...`) because the signed
grub in install mode cannot read a zstd squashfs kernel snap: the first
pre-data zstd build failed with `error: unknown filesystem` and
`Failed to boot both default and fallback entries`.  This is the C.5 V1/V0L
bootloader constraint, not a format result.

Reference smoke of the unmodified official image at 512 MB: console-conf
prompt at 31.8 s from qemu start, no SSH by design.  It cannot be driven
headlessly and is reference only.  Both arms booted at 512 MB in the smoke
pair.  The raw smoke logs and per-boot JSONs are part of the private
development record and are not included.

## Validity and counts

* 10/10 sessions COMPLETE (5 per arm), 0 MISSING.
* 30 valid boots (5 first + 10 later per arm); 2 invalid rows, both
  `cotenant` during the b3-IoT-zstd first boot, both replaced; 32 rows total.
* All 32 rows: connection set equal to the smoke set (1 connection,
  `network:console-conf:network`), 9 squashfs mounts, no failed units,
  0 OOM kills (`oom_kill` and dmesg), 0 writes to the NVMe masters
  (mtime and sha256 unchanged before/after the sweep).
* No fallback was needed: both arms reached SSH within 10 min at 512 MB in
  the smoke and in every data session.

## Results (valid boots; medians, 95% bootstrap CI, Welch p)

Times are seconds from qemu spawn.  Memory is at SSH-ready + 150 s + the
recorded probe start delay (<= 11.4 s); `seed used` is the later-boot
`ubuntu-seed` df.

| metric | IoT-xz | IoT-zstd | zstd vs xz | Welch p |
|---|---|---|---|---|
| first boot -> ssh-ready | 19.672 [18.707, 21.194] (5) | 18.254 [18.250, 18.289] (5) | -7.2% | 0.017 |
| first boot -> seeded | 29.344 [25.940, 30.261] (5) | 24.037 [23.002, 24.511] (5) | -18.1% | 0.0016 |
| later boot -> ssh-ready | 18.667 [18.563, 18.742] (10) | 18.311 [18.306, 18.313] (10) | -1.9% | 4.0e-06 |
| MemAvailable (kB) | 325,520 [324,056, 326,516] (15) | 325,668 [321,092, 326,880] (15) | +0.0% | 0.90 |
| SUnreclaim (kB) | 37,128 [36,976, 38,808] (15) | 36,464 [36,352, 38,600] (15) | -1.8% | 0.32 |
| Cached (kB) | 293,648 [292,036, 295,104] (15) | 294,280 [289,488, 295,972] (15) | +0.2% | 0.63 |
| seed used (B) | 522,997,760 (10) | 535,166,976 (10) | +2.3% | - |

No OOM kills and no meaningful PSI memory pressure were observed in any
valid boot: `some`/`full` avg10 = 0.00 in every sample, the largest avg60
was 0.06, and `oom_kill` = 0.

## Guideline (descriptive only)

At 1 vCPU / 512 MB, headless Ubuntu Core 26 is bootable in both formats, and
the squashfs-zstd seed is a small, consistent win on the boot path: first
boot reaches SSH ~7% sooner and finishes seeding ~18% sooner (about 5 s), and
later boots reach SSH ~2% sooner (about 0.35 s).  The zstd seed is 2.3%
larger, and the settled memory picture (MemAvailable, SUnreclaim, Cached) is
indistinguishable.  Because this is a cheap, single-configuration sanity
check with N=5 sessions per arm and no decision rule, the honest reading is:
**zstd is not worse and seeds a little faster on this small IoT seed set;
the difference is small enough that it should not by itself drive a format
migration.**  The seed-size result also shows that "zstd 128K" is not a size
win for these particular blobs (the base and kernel dominate and are already
xz-compressed).  For the desktop decision, C.6 remains authoritative.

## Protocol notes and anomalies

* **pc-kernel constant.**  Repacking the kernel snap to zstd makes the image
  unbootable (signed grub's squashfs driver has no zstd).  The zstd arm
  therefore uses the same xz/128K pc-kernel repack as the xz arm; only the
  other four blobs differ.  Recorded in `IoT-zstd/BUILD-RECORD.md` before
  data.
* **PSI parsing (a post-first-session change).**  The probe's
  `some="$line"` lost its quotes in the guest shell, so `parse_pairs` stored
  only `some`/`full`.  The runner now recovers the intact lines from the
  raw probe output and the first session's CSV rows were backfilled from its
  JSON.  This changed **no** pre-registered metric definition, arm or
  validity rule: PSI was collected from the first boot, and the same raw
  data is used for every boot.  It is a parser fix, not a measurement
  change.
* **Two cotenant-invalid boots.**  b3-IoT-zstd first boot attempts 1 and 2
  each saw a cotenant's qemu above 100% of one CPU; attempt 3 was clean.
  Rows are kept in `runs.csv`; the session is COMPLETE.
* **NVMe writes.**  Master/copy-out writes: 531,140,608 B (a first xz build
  that had silently resolved store snaps and was discarded), 531,144,704 B
  (IoT-xz master), 544,129,024 B (IoT-zstd clean copy) and 391,987,200 B
  (in-place pc-kernel repair allocation) = **1,998,401,536 B = 1.86 GiB**
  (2.00 GB decimal), plus a few MB of logs/commits.  The zstd master's
  allocated size is 936 MB because the in-place repair left the old
  kernel clusters in the sparse file; it is one master, not a second
  copy-out.  All overlays were in RAM.
* **Model.**  Dangerous `ubuntu-core-26-c7-dangerous`, signed with the
  test account key; system-user assertion (no password, SSH key
  the test account).  "Initialize device" changes error on a dangerous model
  with no serial; this is expected and does not affect seeding or SSH.

## Commits

Plan and code: the pre-registration commit.  First data session: the first
per-session commit.  PSI parser fix: one post-first-session commit.
Sessions: one commit per session.  This results commit follows them.
