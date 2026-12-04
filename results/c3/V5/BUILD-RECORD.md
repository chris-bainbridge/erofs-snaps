# V5 build record

built:     2026-12-02T02:43:37Z
variant:   V5 (erofs -zzstd,19 -C262144 -Efragments)
master:    $EROFS_SNAPS_WORK/c3/V5/V5-master.img
sha256:    9905b768942ffddf7e900d15703a397ca657621c48db82157e1b4b17717af312
size:      21491613696 B
allocated: 3992344 blocks x 512 B = 2044080128 B on NVMe (the bytes this build wrote)
scratch:   $EROFS_SNAPS_RAM (RAM scratch: converted blobs, build trees, ubuntu-image
           workdir and pc.img; master copied out once, sparse-preserving,
           at C2_COPY_RATE_MB=40 MB/s - Amendment 4)

## build path (UC Desktop go-build)

wrapper:   $EROFS_SNAPS_REPO/c2/build-erofs-image.sh (go-build's exact build.sh argument set)
           go-build itself cannot assemble an EROFS seed: its
           ubuntu-image workdir shim ends in exec /snap/bin/ubuntu-image,
           the stock EROFS-blind binary.  See c2/build-erofs-image.sh.
command:   PATH=$EROFS_SNAPS_REPO/c2/bin:$EROFS_SNAPS_WORK/tools/erofs-fix/bin:$EROFS_SNAPS_WORK/tools/erofs-fix/sbin:$PATH C2_VARIANT=V5 \
           UCD_BUILD_DIR=$EROFS_SNAPS_RAM/build \
           ./c2/build-erofs-image.sh --no-build-snaps --base-snap $EROFS_UCD_REPO/snaps/core26-desktop-variant.snap --gadget-snap $EROFS_UCD_REPO/snaps/pc-desktop.snap --snapd-snap $EROFS_SNAPS_RAM/inputs/snapd-V5.snap --allow-store-asserted-snaps --snap $EROFS_SNAPS_WORK/c2/pc-kernel-erofs-initrd.snap --snap $EROFS_SNAPS_RAM/inputs/avahi_890-V5.snap --snap $EROFS_SNAPS_RAM/inputs/bare_5-V5.snap --snap $EROFS_SNAPS_RAM/inputs/bluez_410-V5.snap --snap $EROFS_SNAPS_RAM/inputs/core24_2307-V5.snap --snap $EROFS_SNAPS_RAM/inputs/core26_750-V5.snap --snap $EROFS_SNAPS_RAM/inputs/gnome-46-2404_184-V5.snap --snap $EROFS_SNAPS_RAM/inputs/gtk-common-themes_1535-V5.snap --snap $EROFS_SNAPS_RAM/inputs/mesa-2404_1839-V5.snap --snap $EROFS_SNAPS_RAM/inputs/network-manager_1074-V5.snap --snap $EROFS_SNAPS_RAM/inputs/snap-store_1509-V5.snap --snap $EROFS_SNAPS_RAM/inputs/udisks2_126-V5.snap --snap $EROFS_SNAPS_RAM/inputs/upower_17-V5.snap --snap $EROFS_SNAPS_RAM/inputs/accountsservice_1-V5.snap --snap $EROFS_SNAPS_RAM/inputs/bolt_0.9.10-1-V5.snap --snap $EROFS_SNAPS_RAM/inputs/fprintd_1.94.5-4-V5.snap --snap $EROFS_SNAPS_RAM/inputs/geoclue_1-V5.snap --snap $EROFS_SNAPS_RAM/inputs/gnome-desktop-runtime_1-V5.snap --snap $EROFS_SNAPS_RAM/inputs/pipewire_1.6.2-1ubuntu1.2-V5.snap --snap $EROFS_SNAPS_RAM/inputs/provd_0.1.5+t26handover-V5.snap --snap $EROFS_SNAPS_RAM/inputs/ubuntu-desktop-a11y_20261121+git8649ca5-V5.snap --snap $EROFS_SNAPS_RAM/inputs/ubuntu-desktop-init_0+git.412b6d77d-V5.snap --snap $EROFS_SNAPS_RAM/inputs/ubuntu-desktop-session_20261121+git899b70e-V5.snap
tree:      $EROFS_UCD_REPO f1d47eb8a9e4a69281b1d6542d914b07335052d9
snaps/ cache: same files V0 used (see c2/V0-gobuild-provenance.txt)
build.sh wall time (go-build + ubuntu-image): 145.99 s

## seed snap sources

base:      $EROFS_UCD_REPO/snaps/core26-desktop-variant.snap (build.sh re-packs it; container: erofs)
gadget:    $EROFS_UCD_REPO/snaps/pc-desktop.snap (build.sh re-packs it; container: erofs)
snapd:     snapd-V5.snap f7a3ab73547cf249f697c9a4e1d779e886e43b3f897414773f7a6a5a84ea1374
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
36.26 accountsservice_1-V5
16.65 avahi_890-V5
0.01 bare_5-V5
16.06 bluez_410-V5
0.25 bolt_0.9.10-1-V5
224.55 core24_2307-V5
269.10 core26_750-V5
10.42 fprintd_1.94.5-4-V5
123.70 geoclue_1-V5
1367.33 gnome-46-2404_184-V5
477.57 gnome-desktop-runtime_1-V5
161.84 gtk-common-themes_1535-V5
667.72 mesa-2404_1839-V5
97.89 network-manager_1074-V5
114.57 pipewire_1.6.2-1ubuntu1.2-V5
135.15 provd_0.1.5+t26handover-V5
167.17 snapd-V5
166.28 snap-store_1509-V5
152.72 ubuntu-desktop-a11y_20261121+git8649ca5-V5
123.80 ubuntu-desktop-init_0+git.412b6d77d-V5
16.82 ubuntu-desktop-session_20261121+git899b70e-V5
101.17 udisks2_126-V5
5.62 upower_17-V5

conversion total: 4452.7 s of CPU-parallel work
