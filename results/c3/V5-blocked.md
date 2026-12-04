# V5 BLOCKED: erofs-utils zstd,19 + ztailpacking zero-fills a tail-packed file

Status: V5 as pre-registered (erofs zstd,19 -C262144
-Efragments,ztailpacking) **cannot be built content-faithfully with the
pinned toolchain** (erofs-utils 90824c9 / 1.9.4, and also the plain 1.9 build
in `$EROFS_SNAPS_WORK/tools/erofs-utils`).  Its master image was
assembled on 2026-12-02 before the failure was noticed (see "why the build
did not stop") and is kept as `V5-master-INVALID.img`; **it was not booted and
must not be used**.

## The defect

Converting `ubuntu-desktop-init_0+git.412b6d77d.snap` with the V5 flags
produced an image in which

    usr/share/util-linux/logcheck/ignore.d.server/util-linux

(155 B, regular file) comes back from `fsck.erofs --extract` as the source's
first 102 bytes followed by 53 NUL bytes: same size, same mode/uid/gid/mtime,
different sha256.

    source (unsquashfs -cat)   3d25dc26469558ee0720665c24a7e68bb7231771b1ce72384f834285648783e9
    V5 image extract           1e2d219192982ce4dbfddd0779b9386fad49aa9bad115bdadbe1e10beb66bead
    155 bytes, cmp -l: 53 differing bytes (offsets 103..155), all -> 0

The full streaming metadata diff is `V5-blocked/…-V5.snap.verify`; the exact
command is `V5-blocked/…-V5.snap.cmd`, the blob's sha256 in
`V5-blocked/blob.sha256`.

## Isolation matrix (same payload, full A/C manifest diff each time)

| flags | path | result |
|---|---|---|
| -zzstd,19 -C262144 -Efragments,ztailpacking, `--tar=f`, w=4 | streaming | **corrupt** |
| same, w=1 and w=16 | streaming | **corrupt** (not a race) |
| same, unpacked tree instead of `--tar=f` | dir | **corrupt** (not the streaming path) |
| -zzstd,19, plain 1.9 build instead of 90824c9 | streaming | **corrupt** (not the fix branch) |
| -zzstd,9  -C262144 -Efragments,ztailpacking | streaming | identical |
| -zzstd,17 -C262144 -Efragments,ztailpacking | streaming | identical |
| -zzstd,15 -C262144 -Efragments,ztailpacking | streaming | identical |
| -zzstd,19 -C262144 -Efragments (no ztailpacking) | streaming | identical |
| -zzstd,19 -C262144 (no fragments) | streaming | identical |

So the trigger is the combination **zstd level 19 + ztailpacking**, not the
tar-streaming conversion path, not multithreading, not the erofs-utils fix
branch.  Level 9 (V3, V4) is unaffected, which is why the earlier arms pass.

Not yet determined: whether the image *bytes* are wrong or only
`fsck.erofs`'s extraction of that tail-packed fragment is (a guest kernel
mount would settle it).  Either way it breaks the correctness invariant as
measured by the harness, and snapd's EROFS container reads image content with
`fsck.erofs`, so it matters for the PoC independent of the kernel.

## Why the build did not stop

`build-variant.sh` runs each conversion as
`sec=$(convert-snap.sh …) ; echo "$sec …"`.  `convert-snap.sh` did exit
non-zero on the mismatch, but the wrapping command substitution's status was
replaced by the following `echo`, so the pipeline exited 0 and ubuntu-image
ran on the partial set.  Fixed in the same commit as this record:

* the substitution is now `sec=$(…) || exit 1`, so one failed blob fails the
  conversion step and the build;
* a defence-in-depth check after conversion aborts if any
  `<blob>.verify` of this variant is non-empty.

V0L, V1, V2 and V3 were re-checked with `c2/check-equality.sh`: 23/23 blobs
with an empty diff each, so no other variant assembled so far is affected.

## Options (manager decision, not taken here)

1. Report V5 as blocked and sweep V0L, V1, V2, V3 (rank 4 arms) — what this
   C.3b run does.
2. Rebuild V5 as `-zzstd,19 -C262144 -Efragments` (drop ztailpacking).  That
   exact flag set was verified content-identical above; it is a one-flag
   deviation from Amendment 2 and needs to be recorded as such before data.
3. Fix erofs-utils first (owned by a cotenant); out of scope here.
