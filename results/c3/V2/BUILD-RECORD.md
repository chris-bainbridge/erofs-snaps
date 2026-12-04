# V2 build record

built:     2026-12-01T23:42:27Z
variant:   V2 (erofs -zlz4hc,12 -C4096)
master:    $EROFS_SNAPS_WORK/c3/V2/V2-master.img
sha256:    0f3e775a7113a06a56dfc7c7ee968cec41990a41ce3987e3b301248ad7382773
size:      21491613696 B
allocated: 6600552 blocks x 512 B = 3379482624 B on NVMe (the bytes this build wrote)
scratch:   $EROFS_SNAPS_RAM (RAM scratch: converted blobs, build trees, ubuntu-image
           workdir and pc.img; master copied out once, sparse-preserving,
           at C2_COPY_RATE_MB=40 MB/s - Amendment 4)

## build path (UC Desktop go-build)

wrapper:   $EROFS_SNAPS_REPO/c2/build-erofs-image.sh (go-build's exact build.sh argument set)
           go-build itself cannot assemble an EROFS seed: its
           ubuntu-image workdir shim ends in exec /snap/bin/ubuntu-image,
           the stock EROFS-blind binary.  See c2/build-erofs-image.sh.
command:   PATH=$EROFS_SNAPS_REPO/c2/bin:$EROFS_SNAPS_WORK/tools/erofs-fix/bin:$EROFS_SNAPS_WORK/tools/erofs-fix/sbin:$PATH C2_VARIANT=V2 \
           UCD_BUILD_DIR=$EROFS_SNAPS_RAM/build \
           ./c2/build-erofs-image.sh --no-build-snaps --base-snap $EROFS_UCD_REPO/snaps/core26-desktop-variant.snap --gadget-snap $EROFS_UCD_REPO/snaps/pc-desktop.snap --snapd-snap $EROFS_SNAPS_RAM/inputs/snapd-V2.snap --allow-store-asserted-snaps --snap $EROFS_SNAPS_WORK/c2/pc-kernel-erofs-initrd.snap --snap $EROFS_SNAPS_RAM/inputs/avahi_890-V2.snap --snap $EROFS_SNAPS_RAM/inputs/bare_5-V2.snap --snap $EROFS_SNAPS_RAM/inputs/bluez_410-V2.snap --snap $EROFS_SNAPS_RAM/inputs/core24_2307-V2.snap --snap $EROFS_SNAPS_RAM/inputs/core26_750-V2.snap --snap $EROFS_SNAPS_RAM/inputs/gnome-46-2404_184-V2.snap --snap $EROFS_SNAPS_RAM/inputs/gtk-common-themes_1535-V2.snap --snap $EROFS_SNAPS_RAM/inputs/mesa-2404_1839-V2.snap --snap $EROFS_SNAPS_RAM/inputs/network-manager_1074-V2.snap --snap $EROFS_SNAPS_RAM/inputs/snap-store_1509-V2.snap --snap $EROFS_SNAPS_RAM/inputs/udisks2_126-V2.snap --snap $EROFS_SNAPS_RAM/inputs/upower_17-V2.snap --snap $EROFS_SNAPS_RAM/inputs/accountsservice_1-V2.snap --snap $EROFS_SNAPS_RAM/inputs/bolt_0.9.10-1-V2.snap --snap $EROFS_SNAPS_RAM/inputs/fprintd_1.94.5-4-V2.snap --snap $EROFS_SNAPS_RAM/inputs/geoclue_1-V2.snap --snap $EROFS_SNAPS_RAM/inputs/gnome-desktop-runtime_1-V2.snap --snap $EROFS_SNAPS_RAM/inputs/pipewire_1.6.2-1ubuntu1.2-V2.snap --snap $EROFS_SNAPS_RAM/inputs/provd_0.1.5+t26handover-V2.snap --snap $EROFS_SNAPS_RAM/inputs/ubuntu-desktop-a11y_20261121+git8649ca5-V2.snap --snap $EROFS_SNAPS_RAM/inputs/ubuntu-desktop-init_0+git.412b6d77d-V2.snap --snap $EROFS_SNAPS_RAM/inputs/ubuntu-desktop-session_20261121+git899b70e-V2.snap
tree:      $EROFS_UCD_REPO f1d47eb8a9e4a69281b1d6542d914b07335052d9
snaps/ cache: same files V0 used (see c2/V0-gobuild-provenance.txt)
build.sh wall time (go-build + ubuntu-image): 28.32 s

## seed snap sources

base:      $EROFS_UCD_REPO/snaps/core26-desktop-variant.snap (build.sh re-packs it; container: erofs)
gadget:    $EROFS_UCD_REPO/snaps/pc-desktop.snap (build.sh re-packs it; container: erofs)
snapd:     snapd-V2.snap 864e35da4e6bed7769214772e2130a0d7c35f4bd7ba763c225432db669deac16
pc-kernel: 118ad16eab9fa15268d6027a4948421780cebc9b1db1566209ceb407c76a660d (388227072 B, squashfs, EROFS initramfs)
snapd Go binaries:
           (no PROVENANCE next to the binaries)
snapd tree: bae80d1985db06ea7fa0130ad710a6a3b0dde7bd (erofs-desktop26)
ubuntu-image: $EROFS_SNAPS_REPO/c2/bin/ubuntu-image 97403be2f91684c13f072695c2b5aa25b52b98a6280d26926d0b375d86306cc0
           ubuntu-image: 766ae1c2877314c2bcf3a68ca93f24836c6fe3b0 (3.10.10-5-g766ae1c)
           snapd:        1f33bb10105789a8716092391dd589e7e26f1c73 (erofs-poc)
           go:           go version go1.26.8 linux/amd64
           binary:       $EROFS_SNAPS_REPO/c2/bin/ubuntu-image 97403be2f91684c13f072695c2b5aa25b52b98a6280d26926d0b375d86306cc0
mkfs:      mkfs.erofs (erofs-utils) 1.9.4
erofs-utils: 90824c91dbb75046e91670b6abbac96de1e60a0a (tarball d1077d10d20395c4bfd4ca39605e6e8d6847ba3effdbb1c0fa10ce9520295ec5)

## conversions

job_seconds snap
0.80 accountsservice_1-V2
0.09 avahi_890-V2
0.01 bare_5-V2
0.13 bluez_410-V2
0.04 bolt_0.9.10-1-V2
3.90 core24_2307-V2
3.64 core26_750-V2
0.10 fprintd_1.94.5-4-V2
1.20 geoclue_1-V2
9.47 gnome-46-2404_184-V2
13.18 gnome-desktop-runtime_1-V2
1.31 gtk-common-themes_1535-V2
5.86 mesa-2404_1839-V2
0.50 network-manager_1074-V2
0.67 pipewire_1.6.2-1ubuntu1.2-V2
0.97 provd_0.1.5+t26handover-V2
2.74 snapd-V2
1.11 snap-store_1509-V2
3.21 ubuntu-desktop-a11y_20261121+git8649ca5-V2
1.39 ubuntu-desktop-init_0+git.412b6d77d-V2
0.20 ubuntu-desktop-session_20261121+git899b70e-V2
0.42 udisks2_126-V2
0.04 upower_17-V2

conversion total: 51.0 s of CPU-parallel work
