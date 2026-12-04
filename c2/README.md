# c2 -- EROFS seed enablement for Ubuntu Core Desktop (Step 9 / Amendment 2)

Turns the Step 8 baseline image (V0: 26 squashfs seed snaps) into a
variant image where every seed snap except `pc-kernel` is EROFS (or, for
V1, squashfs-zstd), with the same content, and boots it.

    c2/extract-seed.sh                 # once: V0 image -> c2 input blobs
    c2/build-ubuntu-image.sh           # once: patched ubuntu-image on PATH
    c2/rebuild-kernel-snap.sh          # once: EROFS-capable pc-kernel initramfs
    c2/repack-snapd.sh SRC GOBIN OUT   # once: snapd snap with the C.2 binaries
    c2/build-variant.sh V4             # convert + build + audit one variant

Variants are defined in `c2/variants.conf` (V0-V5, Amendment 2), plus
**V0r**, the fairness baseline: V0's shipped container formats with the
same rebuilt `pc-kernel` and repacked `snapd` the EROFS variants use (both
are modified for EROFS, so a comparison against the stock V0 would mix
container format with kernel/snapd changes). V0r replaces V0 as the sweep
baseline.

## What each layer needs, and how it is satisfied here

    layer                     need                                  how
    ------------------------  ------------------------------------  --------------------------------
    grub (signed, install)    loop-mount the kernel snap only       pc-kernel stays squashfs
    kernel initramfs          erofs.ko + EROFS-capable bootstrap    rebuild-kernel-snap.sh
    snap-bootstrap            mount each blob by its own fstype     snapd-erofs 1f33bb1010 (already)
    snapd daemon              install/seed/read EROFS blobs         snapd-erofs 5fca2c858c, repacked
                                                                    by repack-snapd.sh
    ubuntu-image              open EROFS blobs (snapfile.Open)      build-ubuntu-image.sh (go replace)
    seed                      blobs + options.yaml + assertions     every snap passed as local --snap
    base + gadget             build.sh's customization then pack     c2/bin/mksquashfs shim

The snapd snap starts from the Step 5 build (which already bundles
erofs-utils) and replaces only its four Go binaries with ones built from
the snapd-erofs worktree at its current HEAD, keeping everything else byte
identical (`repack-snapd.sh`, one fakeroot session so snap-confine's
`security.capability` xattr survives). HEAD adds one change the *image*
needs: `configstate: allow configuring homedirs on Ubuntu Core (PoC)`
(5fca2c858c). Without it, `gdm-homedirs.service` fails at first boot,
`gdm.service` fails on that dependency, and no GNOME session starts --
observed on the first V4 SMOKE boot with the plain Step 5 snapd snap. The
core-26 restriction is deliberate in upstream snapd; the PoC lifts it so
the UC Desktop image's GDM homedirs config can be applied.

`pc-kernel` stays squashfs because the distro-signed grub loop-mounts it
from `ubuntu-seed` in install mode (`grub-recovery.cfg`), and GRUB 2.14's
EROFS driver has no compression support (re-checked in this step).

## Kernel initramfs (rebuild-kernel-snap.sh)

The stock `pc-kernel_3935` snap was built with `CONFIG_EROFS_FS=m` plus
`_ZIP_ZSTD`, `_ZIP_LZMA`, `_ZIP_DEFLATE` and `_BACKED_BY_FILE`, but its
initramfs (the `.initrd` section of the systemd-stub UKI `kernel.efi`)
does not contain `erofs.ko` -- squashfs is built in (`CONFIG_SQUASHFS=y`),
which is why only squashfs worked from the initramfs. The script rebuilds
the UKI's `.initrd` with the module, the patched `snap-bootstrap`, the
erofs tools and a modules-load/drop-in that modprobes `erofs` before
`snap-initramfs-mounts.service` mounts anything, then repacks the snap as
squashfs with the stock flags. Everything else in the UKI (`.linux`,
`.osrel`, `.uname`, stub code) is byte-identical; only `.initrd` changes.
`kernel.efi` also keeps the stock mode `0600` (objcopy writes 0775; the
script chmods it back, fixed in c2 366a24c).

Production path: the same edit belongs in the kernel snap build
(`ubuntu-core-initramfs`, whose skeleton already lists `erofs` in
`modules/main/extra-modules.conf` and already installs `dump.erofs` /
`fsck.erofs` -- both from our snapd-erofs patch), so the UKI is signed
after the change. Our locally rebuilt UKI has **no Secure Boot
signature** (`sbattach --remove`): the stock one is signed by "Canonical
Ltd. Secure Boot Signing (2022 v1)", and modifying it invalidates that.
The smoke VM boots with OVMF without Secure Boot, which is the only
respect in which the experiment deviates from a shipped image.

The PE header needs one more fix after `.initrd` grows:
`objcopy --update-section` does not recompute `SizeOfImage`, and UEFI
`LoadImage` rejects an image whose sections reach past it (`grub`'s
"cannot load image"). `rebuild-kernel-snap.sh` therefore sets
`SizeOfImage` to the aligned end of the last section and pads the file to
the last section's raw end.

## V0r -- the fairness baseline

Both inputs below are modified by every EROFS variant, so the sweep needs
V0's shipped container formats carrying the *same* two snaps:

    input       difference from the stock V0 snap
    ----------  ----------------------------------------------------------
    pc-kernel   kernel.efi only: .initrd rebuilt (erofs.ko + patched
                snap-bootstrap + dump/fsck.erofs + modprobe drop-in),
                Secure Boot signature stripped; .linux/.osrel/.uname/stub
                code and every module byte-identical
    snapd       the four Go binaries (snapd, snap-repair, snap-update-ns,
                snapctl) from snapd-erofs HEAD, usr/lib/snapd/info VERSION
                bumped; every other file byte-identical *to the Step 5
                snapd snap this is repacked from*; container stays
                squashfs xz.  Note that the Step 5 snap is itself a
                snapcraft build of snapd-erofs (2.78+erofs-poc, bundled
                erofs-utils), so against the *store* snapd 2.76.3 the blob
                differs in 335 paths, not in four files: the sweep baseline
                V0r therefore also carries a newer snapd.  See
                `compare-v0.txt`.

`build-variant.sh V0r` builds it with the stock seed blobs and build.sh's
stock base/gadget packing, so V0r differs from V0 in exactly those two
blobs. `compare-v0.sh` proves the pc-kernel delta is the initramfs alone.

## Assertions

Every seed snap is passed to `ubuntu-image` as a local `--snap`, exactly
as build.sh already does for the customized base, gadget and snapd. The
dangerous model (`--validation=ignore`) accepts unasserted local snaps,
so the seed carries no snap assertions at all and no re-signing is
needed. `verify-seed.sh` prints the seed's `options.yaml` (every snap
`unasserted: ...`) and proves every seeded blob is byte-identical to a
converted input.

## Content equality

`convert-snap.sh` (per seed snap) and `pack-tree.sh` (base and gadget)
both unpack the source, repack it, unpack the result again with the
*other* implementation (`fsck.erofs --extract` for EROFS, `unsquashfs`
for squashfs) and compare per-file manifests (`manifest.py`: path, type,
mode, uid, gid, size, mtime, rdev, sha256, symlink target, xattrs) inside
one `fakeroot` session. Any difference aborts the build.
