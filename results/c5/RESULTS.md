# C.5 boot sweep -- results (2026-12-03; corrected after independent verification)

Status: **sweep complete** -- all 35 pre-registered sessions are resolved
(26 complete, 9 MISSING under the plan's 3-replacement cap).  The
pre-registered dataset is **162 boot rows: 90 valid, 72 invalid**; every
invalid row is `cotenant`.  "Complete" means no further sessions will be
run, **not** that the registered N was reached (see the N label below).
The `analysis-final.*` files mean "final analysis", not "full N".

This version corrects the report after `VERIFICATION.md` (private
development history).  The
only code change it needed was in `analyse.py`: it had loaded the
superseded `sessions/b2-V0L.attempt-*` directory, although PLAN says an
interrupted session is re-run from scratch and the kept attempt is
evidence, not data.  That directory is now excluded and the session
counts come from `plan.tsv`; every number below is from the clean set.

## N label (honest)

Pre-registered N: 5 first boots and 10 later boots per arm.

| arm | first valid | later valid | registered N met? |
|---|---|---|---|
| V0 | 4 | 9 | first no, later no (1 missing session) |
| V0L | 5 | 7 | first yes, later no (3 missing sessions) |
| V1 | 4 | 10 | first no (1 missing session) |
| V2 | **5** | **10** | **yes** |
| V3 | 3 | 7 | no (2 missing sessions) |
| V4 | 4 | 8 | no (1 missing session) |
| V5 | 4 | 10 | no (1 missing session) |

So the result is labelled **partial-N**: the registered N is met only by
V2; the arms with missing sessions fall one or two first boots short.  The
missing slots cannot be retried (PLAN: recorded MISSING is final), so
reaching the registered N would need a decision to extend the sweep.

## Decision: no arm meets the migration bar

| criterion (vs V0L) | required | result |
|---|---|---|
| later-boot session ready | >=5% faster, p<0.001 (Holm), d>=0.8 | **-25.9% to -28.6%**, Holm p 1.4e-13 to 3.5e-15, d -14 to -23: passes |
| first-boot `snapd.seeded` | >=15% faster, p<0.001 (Holm), d>=0.8 | **+0.4% to -7.0%**, Holm p 0.02-0.91: fails |
| seed size excl. pc-kernel | <=110% of V0L | V1 90.6, V3 97.0, V4 93.2, V5 83.3 pass; **V2 151.0 fails** |
| correctness | no regressions | passes on every valid boot |

The seeding shortfall is 2.2x away from the threshold (15% needed, 7.0%
best observed), not 3x.  At the registered N=5, reaching -15% would need a
new seeded boot of <=18 s (V1), <=40 s (V4) or <=42 s (V5), or two
averaging <=57 s (V3), against an observed range of 72.5-86.9 s -- so an
extension would firm up the numbers but cannot change the decision.

## V5 rebuild (Amendment 5, completed before any data)

V5 is `-zzstd,19 -C262144 -Efragments` (no ztailpacking, which zero-fills a
tail-packed file at level 19; separately filed).  Built with the C.3a
low-write pipeline:

    conversion        1399.1 s wall (23 blobs, 4 jobs x 16 workers)
    build.sh          146.0 s
    copy-out          2,044,076,032 B in 51.2 s at 39.9 MB/s (one sparse copy)
    master sha256     9905b768942ffddf7e900d15703a397ca657621c48db82157e1b4b17717af312
    seed              2,007,773,184 B; excl pc-kernel 1,619,546,112 B = 83.3% of V0L
    equality          23/23 blobs empty metadata diff; snapd/core26/gnome manifests identical
    mkfs (gnome)      1169.4 s at 4 workers, 863.8 s at 16

Smoke pair (label SMOKE, one VM, MAC e5:00:05, RAM overlay): first boot
85.6 s to session (seeded 74.6, graphical 82.2), later boot 13.9 s (seeded
10.1, graphical 16.7); 106 connections in both; 2 squashfs + 28 erofs
mounts; no failed units; cold read 9.2/9.4 s; 0 B written to the master.
Both boots are invalid under the co-tenant rule (378%/337%) and are
diagnostics, not data.  The invalid ztailpacking master was deleted.
`ztailpack-fix-check.md` confirms the later erofs-utils fix reproduces the
V3/V4 blobs byte-identically, so no arm changed.

## HA-style table (medians of valid boots; n shown per cell)

| arm | flags | seed excl. kernel | % V0L | mkfs 4w/16w | first boot to session | first boot seeded | later boot to session | later graphical.target | cold read | memory after cold read (MiB) |
|---|---|---|---|---|---|---|---|---|---|---|
| V0 | shipped as-built: xz/lzo/zstd squashfs 128K | 2,004,643,840 B | 103.2% | - | 100.6 (n=4) | 85.3 (n=4) | 19.6 (n=9) | 17.1 (n=9) | 40.7 s / 253 MB/s (n=9) | SUnrecl 205 / MemAvail 6.87 GiB / Cached 1223 (n=9) |
| V0L | shipped per-blob compression, squashfs 128K | 1,943,330,816 B | 100.0% | 12.3 / 12.6 s | 94.1 (n=5) | 78.3 (n=5) | 19.9 (n=7) | 17.0 (n=7) | 40.8 s / 253 MB/s (n=7) | SUnrecl 211 / MemAvail 6.86 GiB / Cached 1206 (n=7) |
| V1 | squashfs zstd, 128K | 1,761,505,280 B | 90.6% | 13.0 / 13.2 s | 87.5 (n=4) | 76.9 (n=4) | 14.5 (n=10) | 16.9 (n=10) | 11.1 s / 931 MB/s (n=10) | SUnrecl 212 / MemAvail 6.85 GiB / Cached 1225 (n=10) |
| V2 | erofs lz4hc,12 C4096, no fragments | 2,934,784,000 B | 151.0% | 15.6 / 9.3 s | 84.6 (n=5) | 74.4 (n=5) | 14.3 (n=10) | 17.3 (n=10) | 6.9 s / 1714 MB/s (n=10) | SUnrecl 202 / MemAvail 6.88 GiB / Cached 1148 (n=10) |
| V3 | erofs zstd,9 C65536 fragments+ztailpacking | 1,884,614,656 B | 97.0% | 67.2 / 37.4 s | 84.6 (n=3) | 74.2 (n=3) | 14.3 (n=7) | 17.2 (n=7) | 8.9 s / 1331 MB/s (n=7) | SUnrecl 206 / MemAvail 6.87 GiB / Cached 1397 (n=7) |
| V4 | erofs zstd,9 C262144 fragments+ztailpacking | 1,811,054,592 B | 93.2% | 73.7 / 40.0 s | 84.1 (n=4) | 73.8 (n=4) | 14.4 (n=8) | 17.3 (n=8) | 8.2 s / 1444 MB/s (n=8) | SUnrecl 210 / MemAvail 6.87 GiB / Cached 1763 (n=8) |
| V5 | erofs zstd,19 C262144 fragments (no ztailpacking) | 1,619,546,112 B | 83.3% | 1169.4 / 863.8 s | 84.1 (n=4) | 73.7 (n=4) | 14.7 (n=10) | 17.4 (n=10) | 9.2 s / 1292 MB/s (n=10) | SUnrecl 210 / MemAvail 6.88 GiB / Cached 1747 (n=10) |

Times are seconds from qemu start.  "first boot seeded" is the
pre-registered marker (`snapd.seeded.service` ActiveEnter, i.e. time to
seeded, not the service runtime).  Cold read is every file of every mounted
snap after `drop_caches`, backing disk only.  Memory is sampled at 150 s
after the later-boot session marker, **before** the cold read, and is in
**MiB** (kB/1024).  Full means, medians and bootstrap 95% CIs for every
metric: `analysis-final.txt` / `analysis-final.json`.  mkfs is the
gnome-46-2404 payload alone; per-payload data in
`results/c3/mkfs.tsv`.

### Validity counts (session list from `plan.tsv`)

| arm | sessions complete | sessions missing | valid boots | invalid boots | valid first | valid later |
|---|---|---|---|---|---|---|
| V0 | 4 | 1 | 13 | 10 | 4 | 9 |
| V0L | 2 | 3 | 12 | 15 | 5 | 7 |
| V1 | 4 | 1 | 14 | 5 | 4 | 10 |
| V2 | 5 | 0 | 15 | 0 | 5 | 10 |
| V3 | 3 | 2 | 10 | 23 | 3 | 7 |
| V4 | 4 | 1 | 12 | 12 | 4 | 8 |
| V5 | 4 | 1 | 14 | 7 | 4 | 10 |
| **total** | **26** | **9** | **90** | **72** | | |

All 72 invalid boots carry `valid_reasons=cotenant`, with other-qemu CPU
**125.2-447.7%** of one host CPU.  None was a cgroup or sampler failure.
No boot was dropped; invalid rows stay in the CSVs.  An independent
recomputation of all 162 rows found 0 validity mismatches.

## Decision rule vs V0L (Amendment 2), per arm

Welch two-sample t-test, Holm correction across V1-V5 applied separately
within each metric family; d is arm-minus-V0L so negative = faster.
"Cluster Holm p" is the secondary test on per-session later-boot means (the
independent unit is the overlay session, not the two boots on it); the
registered test is boot-level.

| arm | later mean [95% CI] | vs V0L | boot Holm p | cluster Holm p (n) | d | seeded marker mean [95% CI] | vs V0L | Holm p | seeded median | runtime mean [95% CI] | vs V0L | size | outcome |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| V1 | 14.48 [14.36, 14.61] | -27.3% | 1.4e-13 | 3.2e-09 (5) | -23 | 79.28 [76.56, 84.38] | +0.4% | 0.91 | 76.9 | 65.66 [62.99, 70.72] | +0.8% | 90.6% | **no**: seeding not faster |
| V2 | 14.22 [14.04, 14.40] | -28.6% | 3.5e-15 | 3.6e-10 (5) | -20 | 74.39 [73.78, 74.94] | -5.8% | 0.02 | 74.4 | 62.03 [61.48, 62.79] | -4.8% | 151.0% | **no**: seeding <15%, size |
| V3 | 14.26 [14.11, 14.40] | -28.4% | 1.2e-13 | 2.3e-09 (4) | -23 | 73.74 [72.69, 74.31] | -6.6% | 0.02 | 74.2 | 61.45 [61.13, 61.84] | -5.6% | 97.0% | **no**: seeding <15%; first-boot n=3 |
| V4 | 14.32 [14.15, 14.49] | -28.0% | 3.0e-14 | 2.5e-08 (4) | -21 | 73.90 [73.47, 74.38] | -6.4% | 0.02 | 73.8 | 61.09 [60.62, 61.62] | -6.2% | 93.2% | **no**: seeding <15% |
| V5 | 14.76 [14.54, 15.03] | -25.9% | 2.1e-14 | 1.8e-07 (5) | -14 | 73.43 [72.79, 73.88] | -7.0% | 0.02 | 73.7 | 61.10 [60.82, 61.39] | -6.2% | 83.3% | **no**: seeding <15% |

V0 (product reference, not in the decision): later 19.61 s, seeded 85.30 s,
cold read 40.8 s.  V0L (decision baseline, 5 first / 7 later valid): later
19.91 s, seeded 78.96 s.

Note on V1's seeding: the mean (+0.4%) is raised by one outlier first boot
(b4-V1, 86.9 s marker, 73.2 s runtime, no detected contention); the median
is 76.9 s (-1.9%) and the service runtime is +0.8%.  V1 still shows no
seeding gain, but "no effect" is more accurate than "slower".

## Reading

1. **Later boot to session: ~26-29% faster, consistently.**  Every repacked
   arm lands at 14.2-14.8 s against V0L's 19.9 s.  Boot-level p is
   1e-13-1e-15; the cluster-level test on session means gives Holm p
   1.8e-7 to 3.6e-10, so the conclusion survives the correlated boots.  The
   boot-level p overstates precision, as the two later boots of a session
   share an overlay.
2. **That gain is session startup after system boot, not system boot.**
   `graphical.target` is flat: V0L 17.0 s, V1 16.9, V2 17.3, V3 17.2,
   V4 17.3, V5 17.4 (no corrected significant difference; V5 +2.0%
   uncorrected p=0.02).  On every V1-V5 later boot the user session starts
   2.4-3.0 s *before* `graphical.target`; on V0/V0L it starts 2.5-2.9 s
   *after*.  The roughly 5.5 s difference is entirely gnome-shell/user-session
   startup, and the system boot itself did not get faster.
3. **It is mostly the xz -> zstd change, not EROFS.**  V1 (squashfs zstd,
   128 KiB blocks) gets 14.48 s, within 0.3 s of every EROFS arm: V2 14.22
   (-1.8% vs V1), V3 14.26 (-1.5%), V4 14.32 (-1.1%), V5 14.76 (+1.9%).
   EROFS's incremental later-boot benefit over squashfs-zstd is ~0.
4. **Cold read is where EROFS separates.**  V0L 40.8 s (253 MB/s), V1 11.1 s
   (931 MB/s), EROFS 6.9-9.2 s (1292-1714 MB/s).  Smaller pclusters win
   (V2 C4096 fastest); V5's level 19 buys size, not speed.  This is the
   mechanism EROFS is for, but it converts into only ~0.3 s of boot time.
5. **First-boot seeding is not helped enough.**  Marker: V0L 78.96 s mean
   (78.33 median), EROFS 73.4-74.4 s (-5.8 to -7.0%, Holm p 0.02, d -2.7 to
   -3.1), V1 +0.4%.  Service runtime (secondary): V0L 65.13 s, V1 +0.8%,
   V2 -4.8%, V3 -5.6%, V4 -6.2%, V5 -6.2%.  Both definitions fail the 15%
   gate; the runtime definition makes the EROFS effect slightly smaller.
   *Inference, not measured here:* the seeding gain being small may be
   because seeding is dominated by unpacking and writing rather than by
   compressed-block read amplification; this run captured no per-snap
   seeding timings or seeding read bytes, so that stays a hypothesis.
6. **Memory.**  SUnreclaim (202-212 MiB) and MemAvailable (6.85-6.88 GiB) are
   flat.  Cached after the cold read is not: V2 1148 MiB, V0L 1206, V1 1225,
   V3 1397, V4 1763, V5 1747 MiB -- the large-pcluster EROFS arms keep
   ~550 MiB more page cache than V0L/V1 after reading the same 11.87 GB of
   snap files, while 4 KiB pclusters keep the least.  "Memory: no
   difference" is wrong for Cached.
7. **Size and build:** V5 is smallest (83.3% of V0L); V1/V3/V4 are inside the
   110% budget; V2 is 151.0% and cannot qualify.  zstd,19 costs **21.6x**
   the mkfs time of level 9 at 16 workers (863.8 s vs 40.0 s) and 16x at 4
   workers (1169.4 s vs 73.7 s) for 10 points of size.

**Conclusion against the pre-registered rule:** no arm is a "migrate".
The boot-to-session improvement is large but is delivered by switching the
seed snaps from xz to zstd (squashfs or EROFS alike), not by EROFS, and it
is session startup rather than system boot.  The required first-boot
seeding improvement is not there.  If the goal is faster later boots at
equal size, V1 (squashfs zstd, 90.6% of V0L) gets essentially the whole win
with no format migration; EROFS's demonstrated advantage is the 4-6x faster
cold read of the mounted snap set.

## Correctness

Across all 90 valid boots: no failed units, no mount-pattern violation
(V0/V0L/V1 30 squashfs; V2-V5 2 squashfs + 28 erofs), and the connection set
equals each arm's smoke set in every boot (106 for every repacked arm, 133
for V0).  Every boot wrote 0 B to its NVMe master (QMP blockstats show the
writes on the RAM overlay node; all seven masters still carry their build
mtime).  First boots wrote 3.4-4.7 GB to the overlay, later boots ~40 MB.

## Anomalies / findings

1. **Host contention shaped the sample.**  Cotenants' VMs (benchmark, end-to-end and
   test VMs) kept other qemu at 125-448% of a host
   CPU in most windows on 2026-12-02; the runner auto-paused twice
   (08:11Z, 11:19Z).  All 9 MISSING sessions are from that day.
2. **The 2026-12-03 resumed run was clean:** 20 sessions, all COMPLETE,
   60 of 60 boots valid, 0 invalid, 0 new missing -- 3 h 46 min, no pause.
3. `c2/build-variant.sh` had a shell syntax error from the
   failed-conversion guard; `bash -n` failed and no variant could be built.
   Fixed during the sweep (no image had been assembled with it).
4. `results/c5/run-sweep.sh` first read the plan on stdin; a child consumed
   the remaining lines and it stopped after one session.  Fixed during
   the sweep
   (fd 3, harness only).
5. `analyse.py` counted the superseded `b2-V0L.attempt-*` directory.  Fixed
   in the analysis fix (excluded, sessions counted from `plan.tsv`); the clean
   set is V0L 5 first / 7 later and 162 rows, and the decision is unchanged.
6. V5's original flags are corrupt at zstd,19 + ztailpacking
   (`V5-blocked.md`, filed separately); the amended V5 is content-equal.
   The later erofs-utils fix reproduces V3/V4 byte-identically
   (`ztailpack-fix-check.md`), so those arms stay valid.

## Wall time and pauses

* 2026-12-02: 02:16Z-11:19Z, 15 sessions, **two auto-pauses** (08:11Z and
  11:19Z) caused by cotenants' VMs, then a stop for the day.
* 2026-12-03: 01:10Z resume - 04:56Z completion, **3 h 46 min**, 20 sessions,
  no pause.
* Total span 26 h 40 min including the overnight gap; 2 pauses in total.

## Files

* `PLAN.md` (pre-registration, committed before any data),
  `plan.tsv`, `run-sweep.sh`, `host-quiet.py`, `analyse.py`, `sizes.tsv`,
  `conns-smoke/`.
* `sessions/<block>-<arm>/`: this archive keeps `runs.csv`, `SUMMARY.txt`
  and the `COMPLETE`/`MISSING` marker.  The raw serial/probe/qemu logs,
  `boot.json` and `host-sampler.log` are part of the private development
  record and are not included.  `b2-V0L.attempt-*` is the superseded
  partial attempt (runs.csv only).
* `analysis-final.{txt,json}`: every metric per arm with bootstrap CIs,
  Welch/Holm results (boot and cluster level) and correctness checks.
  "final" = no further sessions, not full N.
* `VERIFICATION.md`: the independent check of this dataset.
* `PAUSED-REPORT-20261202.md`: the two stop notices and their diagnosis.

## Next steps if the registered N is required

Among the decision arms five first-boot samples are short of 5: V1 +1,
V3 +2, V4 +1, V5 +1 (V0L is at 5 and V2 at 5).  PLAN forbids retrying
recorded MISSING slots, so meeting the registered 5/10 N needs new sessions
(a decision to extend), not a rerun.  Given the required new-boot bounds
above, an extension would not change the migration decision.
