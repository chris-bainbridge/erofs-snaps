# V3/V4 rebuild with the fixed mkfs: blob-for-blob check

Date: 2026-12-02.  Question: does the ztailpacking/interlaced fix change any
V3 or V4 blob?  Answer: **no — every converted blob is byte-identical.**

## Toolchain and command

- master toolchain (the one the masters were built with, without the fix):
  erofs-utils `90824c9`, `$EROFS_SNAPS_WORK/tools/erofs-fix/`.
- fixed toolchain:
  `$EROFS_SNAPS_WORK/ztailpacking-evidence/tools/erofs-fixed-90824c9-inst/`,
  `mkfs.erofs (erofs-utils) 1.9.4-g7d7fc5b5` (both fix commits on the same
  `90824c9` base).
- sources: the V0 seed blobs (`$EROFS_SNAPS_WORK/c2f/seed-v0/`)
  plus the C.2e EROFS snapd snap, exactly as `c2/convert-snap.sh` selected
  them for the C.3b V3 and C.3a V4 builds.
- per blob, verbatim the recorded pipeline, under `fakeroot`:

```
sqfs2tar -r . <src.snap> | mkfs.erofs -T1700000000 --mkfs-time \
  -U 5a4d3b2c-1e0f-4a9b-8c7d-6e5f4a3b2c1d \
  -zzstd,9 -C65536   -Efragments,ztailpacking --workers=16 --tar=f out /dev/stdin   # V3
  -zzstd,9 -C262144  -Efragments,ztailpacking --workers=16 --tar=f out /dev/stdin   # V4
```

`sqfs2tar` 1.3.2-1build1 (the version `c2/provision-tar-tools.sh` pins),
conversions run with `nice -n19 ionice -c3`, one blob at a time in a RAM
scratch; each output was sha256'd and deleted before the next blob.  Master
blob digests were taken from the arms' `seed-audit.tsv` (which
`c2/verify-seed.sh` produced from the master seed partition and checked
against the converted inputs); the masters were not opened or written.
Peak cgroup `memory.current` was 4.63 GB; nothing was written to NVMe.

## Result

| arm | blobs | identical | differing |
|---|---|---|---|
| V3 (`86778eba`, 23 converted blobs) | 23 | **23** | 0 |
| V4 (`52fd6b3e`, 23 converted blobs) | 23 | **23** | 0 |

Identical blobs (new sha256 = master blob sha256):

- V3: accountsservice `20313fcc`, avahi `3e12d712`, bare `31f97893`,
  bluez `130b7887`, bolt `06990b01`, core24 `b4c788c4`, core26 `fc81b403`,
  fprintd `bda282c6`, geoclue `d840abcf`, gnome-46-2404 `bee41ac8`,
  gnome-desktop-runtime `c9862a59`, gtk-common-themes `ae49fc60`,
  mesa-2404 `fc6f5ae4`, network-manager `56209df8`, pipewire `60b32113`,
  provd `9f904337`, snap-store `d9286b09`, snapd `6e7d763d`,
  ubuntu-desktop-a11y `f3748f20`, ubuntu-desktop-init `bc5f420c`,
  ubuntu-desktop-session `ea284f44`, udisks2 `bb49167d`, upower `b670d682`.
- V4: accountsservice `52104f23`, avahi `c57eb7e3`, bare `8bcc9600`,
  bluez `01ea8236`, bolt `5158abd2`, core24 `a6995283`, core26 `c5fc21e3`,
  fprintd `34791a45`, geoclue `66392f18`, gnome-46-2404 `8292b060`,
  gnome-desktop-runtime `05dac308`, gtk-common-themes `2bef895b`,
  mesa-2404 `2951d52b`, network-manager `1f7b3add`, pipewire `9129f7f6`,
  provd `a6e77ebc`, snap-store `a90b0327`, snapd `261576f8`,
  ubuntu-desktop-a11y `09075af3`, ubuntu-desktop-init `124500cc`,
  ubuntu-desktop-session `a08a1535`, udisks2 `8e8396c2`, upower `d0de611a`.

No blob differed, so there was no differing blob to content-check.  This is
the expected shape: the fix only changes the output when a file's
incompressible tail takes the packed inode's raw-inline branch with
`INTERLACED_PCLUSTER` set (the `-Efragments,ztailpacking` trigger), and
none of the V3/V4 payload files reaches it at `zstd,9`.  That is exactly
the "clean by input luck" status the investigation recorded, now confirmed
against
the fixed writer: rebuilding V3/V4 keeps the masters' blob digests
unchanged, so the fix is a no-op for these two arms and does not invalidate
their content-equality evidence.
