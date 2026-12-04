PAUSED 2026-12-02T11:19:28Z: 3 consecutive
sessions ended with a missing slot.  Last: b3-V0L
first-1: rows=2 last_valid=1 reasons=- session=99.272 coldread=42.375 conns=106.000; later-1: rows=1 last_valid=1 reasons=- session=20.230 coldread=40.747 conns=106.000; later-2: rows=4 last_valid=0 reasons=cotenant session=21.197 coldread=40.900 conns=106.000

Check cotenant_max_pct in the session runs.csv / host-sampler.log.
Restart with results/c5/run-sweep.sh after the host is quiet; finished slots are skipped.

## Diagnosis (both stop episodes)

First stop 08:11Z after b2-V1; resumed 08:30Z when the host went quiet.
Second stop 11:19Z after b3-V0L.

Every invalid boot in this sweep (72 of 104 boot rows) is
`valid_reasons=cotenant`; there was no cgroup or missing-sampler
invalidation.  Other-qemu CPU in the invalid windows was 131-448% of one
host CPU.  The contending VMs were cotenant benchmark and test VMs.  15 of 35 sessions ran (6 complete, 9 missing, 32 valid
boots); the sweep resumes from here with `bash results/c5/run-sweep.sh`.
