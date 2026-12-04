# C.3b -- variant builds, mkfs cost, equality and SMOKE boots (2026-12-01/02)

Sub-step C.3b of Amendment 2/3/4/4a: build the sweep arms with the committed
C.3a low-write pipeline, record size and build cost, prove content/metadata
equality against V0, and smoke-boot every new arm.

Arms: **V0** (product reference, not rebuilt here), **V0L** (Amendment-3
decision baseline), **V1**, **V2**, **V3**, **V4** (built in C.3a,
`c3/V4`, sha256 `52fd6b3e...`), **V5**.  V5 is blocked by a tool defect; see
`V5-blocked.md`.

## Method (unchanged from C.3a except Amendment 4a)

* streaming conversion in a RAM-backed tmpfs scratch area:
  `sqfs2tar -r . <snap> | mkfs.erofs ... --tar=f <out> /dev/stdin` (EROFS) or
  `| mksquashfs - <out> -tar ...` (V0L, V1); nothing is unpacked to disk
  (`c2/convert-snap.sh`);
* `ubuntu-image` assembles the image in the same scratch; `fallocate -d`
  collapses its zero extents; the master is written to NVMe **once** with
  `c2/sparse-copy.py` (`ionice -c3`, 40 MB/s token bucket);
* conversion `--jobs 4 --workers 16` for every arm (same as C.3a's V4, whose
  sha256 `52fd6b3e...` this pipeline reproduces);
* boots: one fresh qcow2 overlay per first boot in a RAM scratch,
  **`cache=unsafe`** (Amendment 4a, the host rule for disposable RAM
  overlays, identical for every arm), NVMe master is read-only backing
  (`boot/bootrun.py`).

## Size and build cost

Seed bytes are the 26 seeded blobs (`seed-audit.tsv`, per-snap bytes there);
"excl pc-kernel" is the sum without the 388,227,072 B kernel snap, which stays
squashfs in every arm.  "% of V0L" uses the excl-pc-kernel basis.

| variant | arm | seed bytes | seed excl pc-kernel | % of V0L | master sha256 | copy-out to NVMe | conversion wall (job s) | build.sh wall |
|---|---|---|---|---|---|---|---|---|
| V0 | shipped, store blobs (19 xz, 3 lzo, 2 zstd) | 2,392,326,144 | 2,004,643,840 | 103.2% | `bbd3da50` (C.2f) | -- (not rebuilt) | -- | -- |
| V0L | per-blob shipped compression, 128K | 2,331,557,888 | 1,943,330,816 | 100.0% | `10112d64` | 2.37 GB | 74.2 s (180.0) | 21.4 s |
| V1 | squashfs zstd 128K | 2,149,732,352 | 1,761,505,280 | 90.6% | `0434fcac` | 2.19 GB | 72.5 s (175.1) | 18.4 s |
| V2 | erofs lz4hc,12 C4K, no fragments | 3,323,011,072 | 2,934,784,000 | 151.0% | `0f3e775a` | **3.38 GB** | 35.3 s (51.0) | 28.3 s |
| V3 | erofs zstd,9 C64K frag+ztail | 2,272,841,728 | 1,884,614,656 | 97.0% | `86778eba` | 2.31 GB | 88.5 s (255.4) | 31.7 s |
| V4 | erofs zstd,9 C256K frag+ztail | 2,199,281,664 | 1,811,054,592 | 93.2% | `52fd6b3e` (C.3a) | 2.24 GB | 118.1 s (318.7) | 30.9 s |
| V5 | erofs zstd,19 C256K frag (Amendment 5: no ztailpacking) | 2,007,773,184 | 1,619,546,112 | 83.3% | `9905b768` | 2.04 GB | 1399.1 s (4452.7) | 146.0 s |

V5 was rebuilt on 2026-12-02 with the Amendment-5 flag set
(`-zzstd,19 -C262144 -Efragments`, no ztailpacking); its 23 converted blobs
are all content-equal (23/23, plus the three reference manifests), and the
invalid ztailpacking master was deleted.  The superseded build's text
records are in `$EROFS_SNAPS_WORK/c3/old-records/V5-invalid-ztaipacking/`.

Reading of the table: the EROFS arms are smaller than V0L at equal or better
speed except the lz4hc arm, which is +51% and the only arm outside the
10% size budget.  V1 (squashfs zstd) is the smallest squashfs option (90.6%)
because it re-compresses the 19 xz blobs with zstd.  V0's own seed on the
same blob basis is 103.2% of V0L: V0L is *not* bigger than the shipped seed.

NVMe writes attributable to this C.3b run: 2.37 + 2.19 + 3.38 + 2.31 + 2.04 =
**12.29 GB** for five masters, plus **2.04 GB** for the V5 rebuild (one
sparse copy each; conversion and assembly are RAM-only).  Device-wide `/proc/diskstats` deltas over each build window
were 7.25 GB (V0L, co-tenant VMs), 3.39 GB (V2) and 2.31 GB (V3); only the
master's own copy is attributable.  **V2 exceeded the 2.3 GB/variant budget
and the 3 GB stop threshold** (3.38 GB): lz4hc at 4 KiB pclusters with no
fragments is the size-worst arm by construction; the write was rate-limited
at 39.8 MB/s and in flight when the threshold was crossed.  Recorded, not
hidden.

Boots wrote **0 B to NVMe**: every master's mtime is still its build time and
each boot's overlay lives in the RAM scratch; `boot.json` `blockstats` show the
writes going to the `virtio0` overlay node (3.5-4.7 GB on a first boot,
38-41 MB on a later boot).

## mkfs wall time, 4 vs 16 workers

Per-payload `mkfs` alone (payload streamed once to a tar in the RAM scratch,
produced image discarded; `c2/mkfs-sweep.sh`, raw data
`results/c3/mkfs.tsv`).  Host load1 was 3-9
during the sweep; times are single measurements.

| variant | workers | avahi_890 (1.1 MB) | gtk-common-themes_1535 (92 MB) | gnome-46-2404_184 (616 MB) |
|---|---|---|---|---|
| V0L | 4 | 0.09 s | 16.3 s | 12.3 s |
| V0L | 16 | 0.09 s | 16.5 s | 12.6 s |
| V1 | 4 | 0.07 s | 17.2 s | 13.0 s |
| V1 | 16 | 0.07 s | 17.8 s | 13.2 s |
| V2 | 4 | 0.02 s | 2.1 s | 15.6 s |
| V2 | 16 | 0.02 s | 1.4 s | 9.3 s |
| V3 | 4 | 0.26 s | 7.4 s | 67.2 s |
| V3 | 16 | 0.26 s | 4.4 s | 37.4 s |
| V4 | 4 | 0.57 s | 6.0 s | 73.7 s |
| V4 | 16 | 0.57 s | 3.7 s | 40.0 s |

(V0L and V1 are mksquashfs, whose `-processors` default already uses all
cores, so 4 vs 16 `workers` barely moves them; their 12-17 s is dominated by
lzo/zstd throughput on this host.  V5 was rebuilt with the amended flags
(see below): gnome-46-2404 is 1169.4 s at 4 workers and 863.8 s at 16
(level 19 at C256K fragments is expensive).  The V5 build's conversion cost is in the table
above: 1399 s wall / 4453 s of job time for the amended flags, i.e. ~12x
V4 - level 19 is expensive at C256K.)

## Content and metadata equality vs V0

`c2/check-equality.sh <V>` for every arm; two independent proofs per arm:

1. per-blob streaming diff, `<blob>.verify` must be empty.  A is
   `tar-manifest.py` over `sqfs2tar -r . <source>`, C is `manifest.py` over
   the produced image extracted with `fsck.erofs --extract` (or
   `unsquashfs -d` for the squashfs arms): owner, mode, uid/gid, mtime, rdev,
   symlink target, hardlink content, xattrs incl. `security.capability`.
2. the three reference payloads regenerated and diffed line by line; the
   manifests are recorded in the per-arm BUILD-RECORD; the raw equality
   archives are not included.

| variant | converted blobs with empty diff | snapd (606) | core26 (6,935) | gnome-46-2404 (23,641) |
|---|---|---|---|---|
| V0L | 23/23 | identical | identical | identical |
| V1 | 23/23 | identical | identical | identical |
| V2 | 23/23 | identical | identical | identical |
| V3 | 23/23 | identical | identical | identical |
| V4 | 23/23 (C.3a, streamed images sha256-identical to the unpack path) | identical | identical | identical |
| V5 | 23/23 (rebuilt with the Amendment-5 flags; the ztailpacking build was 22/23) | identical | identical | identical |

`seed-audit.tsv` also shows every seeded blob's sha256 equal to its
conversion input (`matches_input=yes`, 26/26) for all four new arms.

## SMOKE boots (label SMOKE, 1 first + 1 later per arm, one VM at a time)

MACs `52:54:00:00:00:01..04`, checked free before each session; overlays in
the RAM scratch, `cache=unsafe`, `--destroy` after the pair.  `--replace-cap 1`
(one attempt per scheduled boot) because cotenants' VMs were running:
every row is kept and its validity reported honestly.  These are
correctness/SMOKE diagnostics, not C.5 data.

| arm | boot | valid | seeded | graphical | session ready | failed units | mounts | conns | AVCs | co-tenant max | seed used |
|---|---|---|---|---|---|---|---|---|---|---|---|
| V0L | first | **1** | 80.2 s | 88.2 s | **97.0 s** | none | 30 squashfs | 106 | 162 | 4% | 2,336,440,832 B |
| V0L | later | **1** | 11.9 s | 16.9 s | **20.4 s** | none | 30 squashfs | 106 | 151 | 0% | 2,336,440,832 B |
| V1 | first | 0 (`cotenant` 657%) | 75.9 s | 83.3 s | 86.7 s | none | 30 squashfs | 106 | 162 | 657% | 2,154,615,296 B |
| V1 | later | **1** | 10.7 s | 17.0 s | 14.8 s | none | 30 squashfs | 106 | 157 | 35% | 2,154,615,296 B |
| V2 | first | 0 (`cotenant` 125%) | 73.2 s | 80.5 s | 83.6 s | none | 2 squashfs + 28 erofs | 106 | 158 | 125% | 3,327,894,016 B |
| V2 | later | 0 (`cotenant` 103%) | 10.8 s | 17.5 s | 14.7 s | none | 2 squashfs + 28 erofs | 106 | 162 | 103% | 3,327,894,016 B |
| V3 | first | **1** | 74.9 s | 82.7 s | **85.8 s** | none | 2 squashfs + 28 erofs | 106 | 160 | 0% | 2,277,724,672 B |
| V3 | later | **1** | 10.7 s | 17.3 s | **14.9 s** | none | 2 squashfs + 28 erofs | 106 | 157 | 0% | 2,277,724,672 B |
| V5 rebuilt | first | 0 (`cotenant` 378%) | 74.6 s | 82.2 s | 85.6 s | none | 2 squashfs + 28 erofs | 106 | 160 | 378% | 2,007,773,184 B |
| V5 rebuilt | later | 0 (`cotenant` 337%) | 10.1 s | 16.7 s | **13.9 s** | none | 2 squashfs + 28 erofs | 106 | 155 | 337% | 2,007,773,184 B |

All eight boots reached a GNOME session with no failed units; the `cotenant`
rows are kept, not replaced (cap 1), and their timings are inflated by the
cotenants' VMs.  The mount pattern is the C.2f one: V0L/V1 are 30
squashfs, the EROFS arms are 28 erofs + 2 squashfs (pc-kernel).

Cold read of every mounted snap (after `drop_caches`, from the RAM overlay):
V0L 42.3 s / 41.2 s, V1 12.1 s / 10.9 s, V2 6.8 s / 7.0 s, V3 8.9 s / 9.0 s
for 11.87 GB (10.30 GB on the later boots).  V0L is slow because its blobs
keep their shipped xz compression (19 of 26), which is exactly what the arm
is for; V1/V2/V3 are 3-6x faster at equal content.

### Connection-set equality (Amendment 3) -- PASS

`snap connections` was captured whole (not just the count) by the probe as
`name:plug->slot` and sorted; `conns/` holds one file per boot:

```
V0L first  = V0L later = V1 first  = V1 later
           = V2 first  = V2 later  = V3 first  = V3 later     (106 each, diff empty)
```

So every repacked arm seeds the identical connection set (106), as required;
V0/V0r (store-asserted blobs, 133) are product references and are not part of
the comparison.  The rebuilt V5 also reports 106 (both smoke boots), so all
six repacked arms now have the same set.

### Memory during the builds

`memory.current` peaked at 8.2 GB (V0L) and 12.8 GB (V1) at sample points and
touched `memory.high` (25.77 GB of the 24 GiB cgroup limit) on V2 and V3
during copy-out: RAM inputs + `pc.img` + the destination's dirty page cache
+ master page cache.  `memory.events max=0`, no OOM in any build; sampled
traces were recorded as `V2/memory-V2.log` and `V3/memory-V3.log` (not
included in this archive).  One
variant at a time, scratch cleared between variants, page cache dropped before
each build.

## Reproduce

```
export C2_RAM_ROOT=${EROFS_SNAPS_RAM:?set EROFS_SNAPS_RAM to a RAM-backed tmpfs directory}
c2/provision-tar-tools.sh "$C2_RAM_ROOT/tar-tools"
for v in V0L V1 V2 V3; do
    C2_RAM_ROOT=$C2_RAM_ROOT c2/build-variant.sh $v --jobs 4 --workers 16
    C2_RAM_ROOT=$C2_RAM_ROOT c2/check-equality.sh $v
    rm -rf "$C2_RAM_ROOT"/{inputs,build}          # free the RAM between arms
done
C2_RAM_ROOT=$C2_RAM_ROOT c2/mkfs-sweep.sh "$C2_RAM_ROOT" V0L V1 V2 V3 V4
boot/run-boots.sh --variant V0L \
    --master $EROFS_SNAPS_WORK/c3/V0L/V0L-master.img \
    --out results/c3/smoke-v0l --first 1 --later 1 --label SMOKE \
    --mac 52:54:00:00:00:01 --ssh-key "$EROFS_SSH_KEY" \
    --replace-cap 1 --destroy --overlay-dir "$EROFS_SNAPS_RAM/overlays-v0l"
```

Included per-arm evidence: `V0L/ V1/ V2/ V3/ V4/ V5/` (BUILD-RECORD.md,
seed-audit.tsv, summary.txt), `mkfs.tsv` and `V5-blocked.md`.  The raw
build logs, conversion timings, smoke boot logs, connection dumps and
equality archives were part of the private development record and are not
included.
