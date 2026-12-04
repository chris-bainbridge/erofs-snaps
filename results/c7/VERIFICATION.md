# C.7 independent verification

Scope: read-only re-check of `results/c7` against Amendment 6 of
the EROFS-for-snaps investigation.  Method: an independent
Python script in a RAM scratch (`$EROFS_SNAPS_RAM/c7-verify`, freed after use),
reading `sessions/*/runs.csv`, the per-boot JSONs and `host-sampler.log`;
the two masters were re-hashed and their seed blobs re-read with mtools.
No file under `results/c7` was modified.

Verdict: **PASS on protocol and analysis reproducibility.**  No data-level
failure found.  Two evidence gaps and several guideline overstatements are
recorded below.

## 1. Plan, code and masters -- PASS

* `PLAN.md` appears only in the pre-registration commit (2026-12-03
  15:41:56); its mtime is 15:41:10.  The first data boot is 15:42:10 and the
  first data commit is 15:50:58, so the plan precedes all data by 14 s.
  `analyse.py`, `plan.tsv`, `sizes.tsv`, `seed-inventory.tsv`, both
  `BUILD-RECORD.md`/`seed-audit.tsv` and `probe-c7.sh` also appear only in
  that commit; no post-data edits.
* One change after the first session (15:51:17) modifies only
  `run-sweep.py` (`psi_from_raw`) and the `psi_some`/`psi_full` columns of
  `sessions/b1-IoT-zstd/runs.csv`.  All 34 data JSONs' raw PSI lines
  reproduce those CSV values exactly; PSI is not in `analyse.py`'s
  `METRICS`, so no metric, arm or validity rule changes.
* Masters re-hashed: IoT-xz `e6d21a4b...23b4` (mtime 15:03:25), IoT-zstd
  `0c938415...2a85` (mtime 15:34:03).  Both match `BUILD-RECORD.md`,
  `.sha256` and `PLAN.md`, and both mtimes precede the pre-registration
  commit.  The blobs
  actually seeded in both masters match `seed-audit.tsv` byte for byte.

## 2. Validity, replacement cap and n -- PASS

* Re-judged all 32 rows from the host-sampler logs under the co-tenant
  rule: 30 valid, 2 invalid, with the same reasons, `cotenant_max_pct` and
  sample counts as `runs.csv`.  The two invalid rows are b3-IoT-zstd first
  attempts 1 and 2 (max other-qemu 214.8% and 101.5%); attempt 3 is clean.
  This is a real co-tenant qemu at ~100% for ~2 min, not a threshold
  artifact: attempt 1's spike starts at t+58 s (after its boot metrics),
  attempt 2's runs throughout.
* Replacement used 2 of the allowed 3 (3 attempts); every first-boot
  attempt created a fresh overlay; 0 MISSING; **5 first + 10 later valid
  boots per arm**.
* Caveats: the implemented window is `[t0-2, t_end+2]` (the plan says
  `[t0-1, poweroff+1]`); `t_end` is after qemu exit, so the window also
  covers the 150 s probe wait and shutdown.  This is wider and more
  conservative, and changes no verdict (all 30 valid rows have max
  other-qemu 0.0).  The gate's 10 s mean hovered at the 100% threshold and
  let attempt 2 start 1 s after attempt 1; the per-boot rule caught it.
  cgroup max was 19.90 GiB `memory.current` (< 20 GiB) and 0.53 GiB anon
  (< 16 GiB); the current margin is only 0.10 GiB on the b5 zstd later
  boots.  Per-boot coldness is not archived with fincore/mincore (as in
  C.3); the cache-drop call is present and works (tested on the xz master:
  4.31 GB resident -> 0, `memory.current` 10.88 -> 6.56 GB), and the
  masters' mtime/sha are unchanged.

## 3. Metrics from raw data -- PASS

Recomputed with an independent script; matches `analysis.txt` to rounding.

| metric | IoT-xz | IoT-zstd | zstd vs xz | Welch p |
|---|---|---|---|---|
| first ssh-ready (s) | 19.672 | 18.254 | -7.21% | 0.01718 |
| first seeded (s) | 29.344 | 24.037 | -18.09% | 0.001587 |
| later ssh-ready (s) | 18.667 | 18.311 | -1.91% | 4.029e-06 |
| MemAvailable (kB) | 325,520 | 325,668 | +0.05% | 0.9035 |
| SUnreclaim (kB) | 37,128 | 36,464 | -1.79% | 0.3238 |
| Cached (kB) | 293,648 | 294,280 | +0.22% | 0.6304 |
| seed used (B) | 522,997,760 | 535,166,976 | +2.33% | n/a (constant) |

Cluster-level later-boot Welch (per-session mean of the two later boots,
n=5 sessions/arm): xz 18.653 s vs zstd 18.309 s, **p = 2.58e-04**.

Definitions checked:

* `ssh_ready_s` is host time from `t0` (just before qemu spawn) to the
  first successful run-mode check; the 1 s poll plus SSH handshake makes
  sub-second differences near the resolution (see 6).
* `seeded_s` is the guest's `ActiveEnterTimestampMonotonic` mapped through
  three (mono, epoch) pairs; it is not a poll time.
* `mem150` is sampled after the probe sleeps 150 s.  The probe starts
  after SSH (and after `snapd.seeded` on first boot), so the sample is at
  SSH + `probe_start_after_ssh_s` + ~150.5 s.  First boots land at
  174.9-182.5 s from qemu start, later boots at 168.5-169.1 s; xz first
  boots sample 3-7 s later than zstd first boots because xz seeds later.
  `delay_s` is hardcoded 150, not measured.  The probe does not load the
  SSH/seeded window; the `wait_seeded` polling does load the guest during
  first-boot seeding, identically across arms.
* The later-boot memory sample is at the same absolute time in both arms,
  so the later-only SUnreclaim difference is not a timing artifact.

## 4. Arms differ only in compression -- PASS, with evidence gaps

* Only the four non-kernel blobs differ: console-conf +5.91%, core26
  +9.77%, pc +4.65%, snapd +9.64%.  pc-kernel is byte-identical
  (`d543a726...` both arms).  The connection set is exactly one entry
  (`network:console-conf:network->-`) in both arms and in all 32 rows.
* Per-blob content equality vs the official blobs rests on the build-time
  streaming manifest check (empty `.verify`).  The `.verify` files lived in
  the RAM scratch and are not committed, and the official blobs are gone, so
  this cannot be re-run from the repo.  The check itself is sound (it
  compares path, type, mode, uid/gid, size, mtime, sha256 and xattrs of
  every path).  The zstd `BUILD-RECORD.md`'s "ok pc-kernel" line is vacuous
  (the file was copied, so no `.verify` exists in that build); equality is
  transitive from the xz arm's checked pc-kernel.
* The "signed grub cannot read zstd squashfs" failure is **not** in the
  committed smoke logs: they contain only successful boots and no
  failed-boot serial log.  The claim is consistent with GRUB's squash4
  support matrix (zlib/lzo/xz only; the zstd code in `grubx64.efi` belongs
  to the btrfs driver), but the specific "unknown filesystem" failure is
  asserted in prose only.

## 5. Sizes -- PASS, with a clarification

* +2.327% vs the xz arm (522,997,760 -> 535,166,976).  `seed used` is
  `df -B1` on later boots, constant per arm; both arms carry the same
  4,878,336 B filesystem/metadata overhead, and the difference is exactly
  the 12,169,216 B blob-sum difference.  The computation is consistent.
* The xz repack is itself 1.26% smaller than the official blobs
  (518,119,424 vs 524,754,944).  On the blob-sum basis zstd is +1.05% vs
  the official blobs, not +2.3%; the table says "vs xz", but the
  guideline's "2.3% larger" can be misread.
* The four changed blobs are +4.6% to +9.8%; the kernel (74.5% of the
  seed) is constant xz, which dilutes the total to +2.35%.

## 6. RESULTS.md guideline -- overstatements found

* **SUnreclaim.**  The pooled p=0.32 is arithmetically correct, but the
  later-boot values are completely separated (zstd max 36,552 < xz min
  36,564 kB), -1.43%, later-only Welch p=9.9e-06 (cluster p=3.0e-04).
  "Indistinguishable" is statistically overstated; the absolute effect is
  ~0.5 MB.  The pooled test mixes first boots (38.87k vs 38.75k, p=0.36)
  with later boots, inflating the variance.
* **Later-boot SSH.**  The 0.35 s difference is at or below the 1 s poll
  plus SSH-handshake resolution; p=4.0e-06 treats the quantised
  measurements as exact.  The direction is robust (complete separation;
  cluster p=2.6e-04), but the magnitude is not resolvable to 0.01 s.
* **"zstd is not worse".**  It is +2.3% larger vs the xz arm (+1.05% vs
  the official blob sum).  "Not worse" is too broad; the guideline later
  qualifies the size.
* **"the base and kernel dominate and are already xz-compressed".**  The
  base is zstd in the zstd arm (+9.8%); only the kernel is xz in both.
  The dilution is the constant kernel, not both being xz.
* **First-boot SSH -7.2%** (p=0.017, n=5) includes one xz outlier
  (21.194 s); the direction is robust (all xz > all zstd; median -7.1%
  without it), but the p is marginal.
* **Replacement selection.**  The valid b3 zstd first boot is attempt 3
  (seeded 23.00 s); the two invalid attempts were 24.21/24.73 s.  The
  median is robust (24.037 -> 24.042 if 23.00 is replaced by 24.21), but
  the first-boot mean is slightly favourable to zstd.  RESULTS says
  attempt 3 was clean, not that it was the fastest.

## Overall

The pre-registered protocol was followed and the raw data reproduce.  The
first-boot seeded and SSH wins are robust; the later-boot SSH direction is
robust but its magnitude is at the measurement resolution.  The main
corrective items are the SUnreclaim "indistinguishable" claim, the
"not worse" wording on size, and the two unarchived evidence files.
