# EROFS for snaps — investigation archive

This is a curated, publishable copy of an investigation into using EROFS as
the container format for Ubuntu Core / Ubuntu Core Desktop snaps, instead of
squashfs.  It contains the harness scripts, the source patches for every
modified project, and the final result summaries.  It is deliberately small:
no binary snaps, no VM images and no raw serial logs.

## Findings (summary)

* Later-boot session time on Ubuntu Core Desktop is **25.9–28.6 % faster**
  with EROFS (zstd + fragments, with or without ztailpacking) than the
  squashfs baseline: ~14.5 s vs ~19.9 s to session-ready.
* First-boot seeding is **not** 15 % faster in any EROFS arm (best −7.0 %),
  so no arm meets the pre-registered migration bar; the result is a
  partial-N sweep and the decision is "do not migrate yet".
* Seed size: EROFS zstd 256K without ztailpacking is 83.3 % of the
  squashfs baseline; EROFS lz4hc is 151 % and is the only arm outside the
  10 % size budget.
* zstd 256K without ztailpacking costs ~1.4 ks to build the seed (vs ~75 s
  for the baseline), which is the main practical objection.
* `-Efragments,ztailpacking` corrupted inline tails at some levels.  The
  mkfs fix is included here and was reported upstream as
  `erofs/erofs-utils#64`.
* Headless Ubuntu Core 26 (IoT, 1 vCPU / 512 MB): squashfs zstd is 18.1 %
  faster to `snapd.seeded` and 7.2 % faster to SSH than xz, at +2.3 % seed
  size.
* `pc-kernel` must stay squashfs in every arm: the signed grub in install
  mode loop-mounts the kernel snap with the squashfs driver and cannot read
  zstd (`error: unknown filesystem`).
* Content and metadata equality against the shipped squashfs blobs was
  proven per blob; no correctness regression was seen in any valid boot.
* Host contention (cotenant VMs) invalidated many boots; the harness keeps
  those rows, replaces them up to a pre-registered cap, and records MISSING
  when the cap is reached.

## Layout

    c2/          image build: variant assembly, snap conversion, repack,
                 kernel-snap rebuild, erofs-utils tool provisioning
    boot/        one measured boot: qemu launch, serial capture, guest probe,
                 validity rules, host-contention gate integration
    bench/       host gate, guest benchmark driver, analysis helpers
    guest/       in-guest build scripts for the compression arms
    repro/       standalone erofs-utils tail-corruption reproducer
    vm/          small qemu launch/QMP helpers used by the bench scripts
    tests/       unit tests for the boot rules and qemu block parser
    hints/       mkfs.erofs compression-hint files used by the bench arms
    patches/     hand-written / uncommitted diffs (not from a local commit)
    sources/     format-patch series per upstream project, plus SOURCES.md
                 (upstream URL, base commit, branch purpose, licence, and
                 whether the public fork branch is published)
    results/c3/  variant build records, sizes and equality summaries
    results/c5/  the pre-registered Ubuntu Core Desktop boot sweep: plan,
                 results, verification, analysis output, per-boot CSVs
    results/c7/  the headless Ubuntu Core 26 (IoT) check: plan, results,
                 verification, analysis output, per-boot CSVs
    docs/        kernel/build provenance notes
    RETEST.md    how to rebuild and re-run everything on a generic host

Binary inputs (store snaps, the rebuilt kernel snap, the EROFS snapd snaps)
are **not** included.  See `RETEST.md` for what must be supplied or rebuilt.

## Licence

The patches under `sources/` are modifications of their upstream projects
and fall under those projects' licences (GPL-3.0 for snapd and ubuntu-image;
GPL-2.0+ OR MIT for erofs-utils `lib/` and `include/`, MIT otherwise).  See
`sources/SOURCES.md`.
