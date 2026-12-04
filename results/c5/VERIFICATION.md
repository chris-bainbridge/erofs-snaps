# C.5 independent verification (2026-12-03)

Scope: re-derive the C.5 result from the raw files, not from RESULTS.md.
Validity was recomputed for every boot from its `host-sampler.log` with the
pre-registered window (`t0-1 s .. t0+duration+1 s`, another qemu >100% of one
host CPU invalidates); statistics use an independently written Welch / Holm /
Cohen-d implementation.  The committed `analyse.py` was also re-run against
the committed data: `analysis-final.{txt,json}` reproduce byte-identically,
so nothing was hand-edited.  Read-only otherwise; this file is the only
addition.

| # | check | result |
|---|---|---|
| 1 | pre-registration precedes data; no rule change after data | **PASS** (one harness-only runner fix, disclosed) |
| 2 | validity recomputation, replacement cap, invalid/valid use | **PASS** on the rule; **FAIL (minor)** on session accounting |
| 3 | independent statistics vs RESULTS | **PASS** (decision robust); p precision overstated; seeding metric is time-to-marker |
| 4 | sizes vs C.3, decision per arm, "best-case -9.8%" | **PASS** on sizes/decision; **FAIL** on the "16x" mkfs claim |
| 5 | misleading content in RESULTS.md | **FAIL** (several omissions/errors, decision unaffected) |

## 1. Pre-registration and commits

* The pre-registration commit (2026-12-02 03:36:56Z) adds PLAN.md,
  analyse.py, plan.tsv, sizes.tsv, conns-smoke/ and run-sweep.sh.  The
  earliest measured boot began at 03:39:32Z and the first data commit is at
  04:13:49Z.  PASS.
* `git log -- results/c5/PLAN.md` and `-- results/c5/analyse.py` contain only
  that commit; a diff from it to HEAD for PLAN.md, analyse.py, plan.tsv,
  sizes.tsv is empty.  No rule or analysis change after data.  PASS.
* One post-data harness change (04:23:18Z) reads plan.tsv on fd 3
  after the stdin bug.  It changes only how the runner consumes the plan, no
  rule, image or analysis; RESULTS discloses it.  The first session (b1-V5)
  ran under the buggy runner, but the bug stopped the loop, it did not alter
  any boot.  PASS.
* `boot/`, `bench/` have no commits after the pre-registration commit.  PASS.

## 2. Validity and replacement

Recomputed from raw `boot.json` + `host-sampler.log` for all 164 rows: **0
validity mismatches**.

* 92 rows valid (co-tenant max 0.0-94.4%), 72 invalid (125.2-447.7%).  Every
  invalid row has `valid_reasons=cotenant`; no cgroup, no-sample or boot-fail
  invalidation.  No valid boot is marked invalid and no invalid boot is used.
* Every valid row has the expected mount pattern (V0/V0L/V1 30 squashfs;
  V2-V5 2 squashfs + 28 erofs), the correct full connection set (133 V0, 106
  the rest), and no failed units.
* Replacement cap: maximum 4 attempts on any scheduled slot; 16 slots reached
  the cap; no slot exceeded it.  The 9 MISSING sessions each have the failing
  slot at the 4th attempt, and none was retried.  PASS.

**Finding (session accounting).**  `analyse.py` loads every directory under
`sessions/`, including the superseded
`b2-V0L.attempt-20261202T093556Z`.  PLAN says a partial session is re-run
"from scratch" and kept as an attempt; its two valid rows (first-1
session 94.174 s / seeded 78.567 s, later-1 20.221 s) are nevertheless
counted.  Consequences:

* V0L has **6 first boots / 8 later boots**, which exceeds the registered 5
  first boots; the clean set is **5 / 7**.
* The pre-registered 35 sessions give **162 rows, 90 valid, 72 invalid**, not
  164/92/72.
* V0L has **3** genuinely MISSING sessions (b1, b2, b3), not the 4 in
  RESULTS; the validity table sums to 10 missing sessions while the text says
  9, because the attempt is counted as a missing session.
* The 15-session partial result in the original investigation (32 valid)
  already counted the
  attempt; `analysis-partial.*` is the earlier 9-session pause (14 valid) and
  did not.

The decision is unchanged (see section 3), but the numbers should either be
recomputed without the attempt or the attempt must be counted as an extra
session (and the registered N overrun stated).

## 3. Statistics (recomputed)

The shipped analysis reproduces exactly.  The table compares it with the
clean set (attempt directory excluded); V0L means are 19.948 s later /
78.893 s seeded as shipped, 19.909 / 78.958 clean.

| arm | later mean | vs V0L | Holm p | d | seeded mean | vs V0L | Holm p | d |
|---|---|---|---|---|---|---|---|---|
| shipped | | | | | | | | |
| V1 | 14.480 | -27.4% | 3.1e-15 | -22.8 | 79.284 | +0.5% | 0.892 | +0.1 |
| V2 | 14.218 | -28.7% | 7.3e-17 | -19.7 | 74.390 | -5.7% | 0.00505 | -2.8 |
| V3 | 14.257 | -28.5% | 3.1e-15 | -23.1 | 73.744 | -6.5% | 0.00505 | -2.9 |
| V4 | 14.325 | -28.2% | 1.7e-15 | -20.9 | 73.904 | -6.3% | 0.00505 | -3.0 |
| V5 | 14.760 | -26.0% | 3.1e-15 | -14.4 | 73.429 | -6.9% | 0.00347 | -3.3 |
| clean (V0L 5/7) | | | | | | | | |
| V1 | 14.480 | -27.3% | 1.4e-13 | -23.0 | 79.284 | +0.4% | 0.912 | +0.1 |
| V2 | 14.218 | -28.6% | 3.5e-15 | -19.6 | 74.390 | -5.8% | 0.020 | -2.7 |
| V3 | 14.257 | -28.4% | 1.2e-13 | -23.3 | 73.744 | -6.6% | 0.020 | -2.7 |
| V4 | 14.325 | -28.0% | 3.0e-14 | -20.9 | 73.904 | -6.4% | 0.020 | -2.9 |
| V5 | 14.760 | -25.9% | 2.1e-14 | -14.2 | 73.429 | -7.0% | 0.020 | -3.1 |

The HA-table medians match `analysis-final.txt` exactly.  The clean seeded
Holm p rises to 0.020 because removing the near-mean baseline sample
increases V0L's variance; it is still >0.001, so the seeding criterion fails
either way.

**Pseudo-replication.**  PLAN pre-registers N=10 later boots and applies Welch
at boot level, so treating the two later boots per overlay as independent is
*consistent with PLAN*.  It is still pseudo-replication: the independent unit
is the session.  A cluster-level Welch test on per-session later means (4-5
sessions per arm) gives Holm p 1.8e-7 to 3.6e-10, all <0.001, so the
later-boot conclusion survives.  The reported p~1e-15 and d~-23 describe the
boot-level test and overstate precision.

**Seeding definition.**  `seeded_s` is the qemu-relative time of
`snapd.seeded.service` `ActiveEnterTimestamp` (time *to* seeded), not the
service's active duration, although PLAN/Amendment 2 call it the
"`snapd.seeded` duration".  Applied consistently; using the service runtime
would make the effect even smaller (-4.4% to -5.7% for V2-V5; V1 +1.5%).
No decision change.  The first-boot *session-ready* metric (the other
Amendment-2 co-primary) is -10.6% to -11.3% for V2-V5 (V1 -4.9%),
best-case bound -14.5%; still below 15%, but closer.

**"Best-case seeding CI -9.8%".**  Arithmetic reproduces exactly (V3 lower
mean bound 72.69 / V0L upper 80.58).  With the clean set it is -10.2%.
Combining two 95% bounds is not a 95% interval, and V3's n=3 bootstrap is
coarse, so the stronger statement is: at the registered N=5, reaching -15%
would need a new seeded boot of <=18 s (V1), <=40 s (V4), <=42 s (V5), or
two averaging <=57 s (V3), against an observed range of 72.5-86.9 s.  The
claim "more first boots cannot flip the decision" is therefore true, just
not for the reason the text gives.

## 4. Sizes and decision rule

* `sizes.tsv` matches `results/c3/README.md` numerically; the pc-kernel
  blob is the same 388,227,072 B squashfs in every arm.  Percentages of V0L
  recompute exactly: V1 90.6, V2 151.0, V3 97.0, V4 93.2, V5 83.3.
  First-boot `seed_used_bytes` are +4,882,944 B over the build sizes for the
  six repacked arms (V0: +4,928,512 B), so using them changes no percentage
  by more than 0.1 point.
* Decision per arm is applied correctly: all five fail the seeding gate
  (+0.5% to -6.9%, Holm p >0.001, d +0.1 to -3.3); V2 additionally fails
  size at 151.0%.  "No migrate" is right.
* **Error:** "zstd,19 costs ~16x the mkfs time of level 9 (863.8 s vs 40.0 s
  at 16 workers)".  863.8 / 40.0 = **21.6x**; 16x is the 4-worker ratio
  (1169.4 / 73.7 = 15.9x).  The sentence cites the 16-worker numbers.

## 5. Misleading content in RESULTS.md

1. **`graphical.target` is missing.**  PLAN requires it "reported alongside";
   the HA table and the Reading omit it.  It is flat: V0L 16.99 s, V1 16.91,
   V2 17.26, V3 17.15, V4 17.19, V5 17.32 (V5 +2.0%, uncorrected p=0.02;
   others not significant).  On every later boot of V1-V5 the user session
   starts ~2.9 s *before* graphical.target; on every V0/V0L boot it starts
   ~2.8-3.0 s *after*.  The ~5.5 s "boot" win is entirely gnome-shell/user-
   session startup, not system boot.  "Later boot to session ~27% faster" is
   correct for the pre-registered marker, but the report should say that
   system boot to graphical.target did not improve.
2. **Resumed-run claim is false.**  "The 2026-12-03 resumed run ... lost only
   one additional missing slot": that run did 20 sessions, all COMPLETE, 60/60
   valid boots, zero invalid and zero missing.  All 9 MISSING sessions
   (including b3-V0L at 11:19Z) are from 2026-12-02.
3. **N-label sentence:** "V1/V4/V5 have 4/10" — V4 is 4/8.  "V0L 6/8" — the
   registered maximum is 5 first boots; clean value is 5/7.
4. **Counts:** 164/92/72 include the superseded attempt; the pre-registered
   set is 162/90/72.  The validity table's V0L "missing 4" is wrong (3), and
   the table sums to 10 missing sessions against the stated 9.
5. **Invalid range:** 125.2-447.7%, not 131-448%.
6. **V1 "+0.5%" is mean-driven:** one valid b4-V1 first boot at seeded 86.9 s
   (no detected contention) raises the mean; the median is 76.9 s (-2.0% vs
   V0L).  It still fails 15%, but the sentence overstates "no seeding effect".
7. **Memory:** the table labels MiB as MB.  Cached differs materially (V0L
   1206 MiB vs V4 1763 / V5 1747 MiB) and is not discussed; the original investigation's C.5
   partial result ("memory: no difference") was wrong for Cached.
8. **"Three times away":** 15% vs the 6.9% best effect is 2.2x, not 3x.
9. **Labelling:** the document says "sweep complete" and the analysis files
   are `analysis-final.*`, while the pre-registered N was not met and the
   document itself says "N label: partial".  "Final" means no further
   sessions, not full N; this should be stated next to the filenames.
10. The mechanistic claim "seeding is limited by unpacking and writing" is an
    inference: RESULTS presents no per-snap seeding timings or bytes-read
    during seeding, only total `seeded_s`.

## Bottom line

The decision is sound and robust to every discrepancy found: the later-boot
session win (~26-29%) is real and delivered by leaving xz/lzo (V1 squashfs
zstd gets it too), the first-boot seeding gain is only ~6-7% (nowhere near
15%), and no arm meets the migration bar.  The report nevertheless needs
correction: drop or explicitly account for the superseded attempt, fix the
session/N counts and the resumed-run sentence, report graphical.target, and
correct the 16x mkfs arithmetic.  None of these changes the verdict.
