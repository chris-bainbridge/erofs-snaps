# V4 build record

built:     2026-12-01T22:51:42Z
variant:   V4 (erofs -zzstd,9 -C262144 -Efragments,ztailpacking)
master:    $EROFS_SNAPS_WORK/c3/V4/V4-master.img
sha256:    52fd6b3ebf43e3cb94b7ec4eed0e228cf2944604d9e685bc7ee307d14681b9f9
size:      21491613696 B
allocated: 4372240 blocks x 512 B = 2238586880 B on NVMe (the bytes this build wrote)
scratch:   $EROFS_SNAPS_RAM/v4 (RAM scratch: converted blobs, build trees, ubuntu-image
           workdir and pc.img; master copied out once, sparse-preserving,
           at C2_COPY_RATE_MB=40 MB/s - Amendment 4)

## build path (UC Desktop go-build)

wrapper:   $EROFS_SNAPS_REPO/c2/build-erofs-image.sh (go-build's exact build.sh argument set)
           go-build itself cannot assemble an EROFS seed: its
           ubuntu-image workdir shim ends in exec /snap/bin/ubuntu-image,
           the stock EROFS-blind binary.  See c2/build-erofs-image.sh.
command:   PATH=$EROFS_SNAPS_REPO/c2/bin:$EROFS_SNAPS_WORK/tools/erofs-fix/bin:$EROFS_SNAPS_WORK/tools/erofs-fix/sbin:$PATH C2_VARIANT=V4 \
           UCD_BUILD_DIR=$EROFS_SNAPS_RAM/v4/build \
           ./c2/build-erofs-image.sh --no-build-snaps --base-snap $EROFS_UCD_REPO/snaps/core26-desktop-variant.snap --gadget-snap $EROFS_UCD_REPO/snaps/pc-desktop.snap --snapd-snap $EROFS_SNAPS_RAM/v4/inputs/snapd-V4.snap --allow-store-asserted-snaps --snap $EROFS_SNAPS_WORK/c2/pc-kernel-erofs-initrd.snap --snap $EROFS_SNAPS_RAM/v4/inputs/avahi_890-V4.snap --snap $EROFS_SNAPS_RAM/v4/inputs/bare_5-V4.snap --snap $EROFS_SNAPS_RAM/v4/inputs/bluez_410-V4.snap --snap $EROFS_SNAPS_RAM/v4/inputs/core24_2307-V4.snap --snap $EROFS_SNAPS_RAM/v4/inputs/core26_750-V4.snap --snap $EROFS_SNAPS_RAM/v4/inputs/gnome-46-2404_184-V4.snap --snap $EROFS_SNAPS_RAM/v4/inputs/gtk-common-themes_1535-V4.snap --snap $EROFS_SNAPS_RAM/v4/inputs/mesa-2404_1839-V4.snap --snap $EROFS_SNAPS_RAM/v4/inputs/network-manager_1074-V4.snap --snap $EROFS_SNAPS_RAM/v4/inputs/snap-store_1509-V4.snap --snap $EROFS_SNAPS_RAM/v4/inputs/udisks2_126-V4.snap --snap $EROFS_SNAPS_RAM/v4/inputs/upower_17-V4.snap --snap $EROFS_SNAPS_RAM/v4/inputs/accountsservice_1-V4.snap --snap $EROFS_SNAPS_RAM/v4/inputs/bolt_0.9.10-1-V4.snap --snap $EROFS_SNAPS_RAM/v4/inputs/fprintd_1.94.5-4-V4.snap --snap $EROFS_SNAPS_RAM/v4/inputs/geoclue_1-V4.snap --snap $EROFS_SNAPS_RAM/v4/inputs/gnome-desktop-runtime_1-V4.snap --snap $EROFS_SNAPS_RAM/v4/inputs/pipewire_1.6.2-1ubuntu1.2-V4.snap --snap $EROFS_SNAPS_RAM/v4/inputs/provd_0.1.5+t26handover-V4.snap --snap $EROFS_SNAPS_RAM/v4/inputs/ubuntu-desktop-a11y_20261121+git8649ca5-V4.snap --snap $EROFS_SNAPS_RAM/v4/inputs/ubuntu-desktop-init_0+git.412b6d77d-V4.snap --snap $EROFS_SNAPS_RAM/v4/inputs/ubuntu-desktop-session_20261121+git899b70e-V4.snap
tree:      $EROFS_UCD_REPO f1d47eb8a9e4a69281b1d6542d914b07335052d9
snaps/ cache: same files V0 used (see c2/V0-gobuild-provenance.txt)
build.sh wall time (go-build + ubuntu-image): 30.89 s

## seed snap sources

base:      $EROFS_UCD_REPO/snaps/core26-desktop-variant.snap (build.sh re-packs it; container: erofs)
gadget:    $EROFS_UCD_REPO/snaps/pc-desktop.snap (build.sh re-packs it; container: erofs)
snapd:     snapd-V4.snap 261576f8d618a7ef98d2b3ec67847ba48b75e382e0cc92c86dfd04fe9ee7bfcb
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
3.02 accountsservice_1-V4
0.82 avahi_890-V4
0.01 bare_5-V4
0.87 bluez_410-V4
0.21 bolt_0.9.10-1-V4
21.76 core24_2307-V4
19.08 core26_750-V4
1.29 fprintd_1.94.5-4-V4
8.27 geoclue_1-V4
82.38 gnome-46-2404_184-V4
46.60 gnome-desktop-runtime_1-V4
8.64 gtk-common-themes_1535-V4
32.96 mesa-2404_1839-V4
5.25 network-manager_1074-V4
5.82 pipewire_1.6.2-1ubuntu1.2-V4
19.86 provd_0.1.5+t26handover-V4
16.81 snapd-V4
8.69 snap-store_1509-V4
18.30 ubuntu-desktop-a11y_20261121+git8649ca5-V4
10.19 ubuntu-desktop-init_0+git.412b6d77d-V4
1.74 ubuntu-desktop-session_20261121+git899b70e-V4
5.53 udisks2_126-V4
0.61 upower_17-V4

conversion total: 318.7 s of CPU-parallel work
