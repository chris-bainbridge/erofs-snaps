# V0L build record

built:     2026-12-01T23:30:52Z
variant:   V0L (shipped-repack )
master:    $EROFS_SNAPS_WORK/c3/V0L/V0L-master.img
sha256:    10112d643ca203f183f81e6e4255c494a71c7acc5f04846110f7e9bf44bd8053
size:      21491613696 B
allocated: 4634632 blocks x 512 B = 2372931584 B on NVMe (the bytes this build wrote)
scratch:   $EROFS_SNAPS_RAM (RAM scratch: converted blobs, build trees, ubuntu-image
           workdir and pc.img; master copied out once, sparse-preserving,
           at C2_COPY_RATE_MB=40 MB/s - Amendment 4)

## build path (UC Desktop go-build)

wrapper:   $EROFS_SNAPS_REPO/c2/build-erofs-image.sh (go-build's exact build.sh argument set)
           go-build itself cannot assemble an EROFS seed: its
           ubuntu-image workdir shim ends in exec /snap/bin/ubuntu-image,
           the stock EROFS-blind binary.  See c2/build-erofs-image.sh.
command:   PATH=$EROFS_SNAPS_REPO/c2/bin:$EROFS_SNAPS_WORK/tools/erofs-fix/bin:$EROFS_SNAPS_WORK/tools/erofs-fix/sbin:$PATH C2_VARIANT=V0L \
           UCD_BUILD_DIR=$EROFS_SNAPS_RAM/build \
           ./c2/build-erofs-image.sh --no-build-snaps --base-snap $EROFS_UCD_REPO/snaps/core26-desktop-variant.snap --gadget-snap $EROFS_UCD_REPO/snaps/pc-desktop.snap --snapd-snap $EROFS_SNAPS_RAM/inputs/snapd-V0L.snap --allow-store-asserted-snaps --snap $EROFS_SNAPS_WORK/c2/pc-kernel-erofs-initrd.snap --snap $EROFS_SNAPS_RAM/inputs/avahi_890-V0L.snap --snap $EROFS_SNAPS_RAM/inputs/bare_5-V0L.snap --snap $EROFS_SNAPS_RAM/inputs/bluez_410-V0L.snap --snap $EROFS_SNAPS_RAM/inputs/core24_2307-V0L.snap --snap $EROFS_SNAPS_RAM/inputs/core26_750-V0L.snap --snap $EROFS_SNAPS_RAM/inputs/gnome-46-2404_184-V0L.snap --snap $EROFS_SNAPS_RAM/inputs/gtk-common-themes_1535-V0L.snap --snap $EROFS_SNAPS_RAM/inputs/mesa-2404_1839-V0L.snap --snap $EROFS_SNAPS_RAM/inputs/network-manager_1074-V0L.snap --snap $EROFS_SNAPS_RAM/inputs/snap-store_1509-V0L.snap --snap $EROFS_SNAPS_RAM/inputs/udisks2_126-V0L.snap --snap $EROFS_SNAPS_RAM/inputs/upower_17-V0L.snap --snap $EROFS_SNAPS_RAM/inputs/accountsservice_1-V0L.snap --snap $EROFS_SNAPS_RAM/inputs/bolt_0.9.10-1-V0L.snap --snap $EROFS_SNAPS_RAM/inputs/fprintd_1.94.5-4-V0L.snap --snap $EROFS_SNAPS_RAM/inputs/geoclue_1-V0L.snap --snap $EROFS_SNAPS_RAM/inputs/gnome-desktop-runtime_1-V0L.snap --snap $EROFS_SNAPS_RAM/inputs/pipewire_1.6.2-1ubuntu1.2-V0L.snap --snap $EROFS_SNAPS_RAM/inputs/provd_0.1.5+t26handover-V0L.snap --snap $EROFS_SNAPS_RAM/inputs/ubuntu-desktop-a11y_20261121+git8649ca5-V0L.snap --snap $EROFS_SNAPS_RAM/inputs/ubuntu-desktop-init_0+git.412b6d77d-V0L.snap --snap $EROFS_SNAPS_RAM/inputs/ubuntu-desktop-session_20261121+git899b70e-V0L.snap
tree:      $EROFS_UCD_REPO f1d47eb8a9e4a69281b1d6542d914b07335052d9
snaps/ cache: same files V0 used (see c2/V0-gobuild-provenance.txt)
build.sh wall time (go-build + ubuntu-image): 21.43 s

## seed snap sources

base:      $EROFS_UCD_REPO/snaps/core26-desktop-variant.snap (build.sh re-packs it; container: shipped-repack)
gadget:    $EROFS_UCD_REPO/snaps/pc-desktop.snap (build.sh re-packs it; container: shipped-repack)
snapd:     snapd-V0L.snap d18c6a64d6e32a8dd624f81554b26fe2006a1d1ce76046dd3a9ec25f3101f39e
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
0.52 accountsservice_1-V0L
0.15 avahi_890-V0L
0.03 bare_5-V0L
0.16 bluez_410-V0L
0.06 bolt_0.9.10-1-V0L
11.69 core24_2307-V0L
8.86 core26_750-V0L
0.13 fprintd_1.94.5-4-V0L
1.18 geoclue_1-V0L
30.35 gnome-46-2404_184-V0L
35.68 gnome-desktop-runtime_1-V0L
59.71 gtk-common-themes_1535-V0L
8.52 mesa-2404_1839-V0L
1.56 network-manager_1074-V0L
2.19 pipewire_1.6.2-1ubuntu1.2-V0L
1.26 provd_0.1.5+t26handover-V0L
2.91 snapd-V0L
1.38 snap-store_1509-V0L
10.18 ubuntu-desktop-a11y_20261121+git8649ca5-V0L
2.36 ubuntu-desktop-init_0+git.412b6d77d-V0L
0.19 ubuntu-desktop-session_20261121+git899b70e-V0L
0.87 udisks2_126-V0L
0.10 upower_17-V0L

conversion total: 180.0 s of CPU-parallel work

## squashfs parameters used per blob (V0L: as shipped)

accountsservice_1-V0L              sqfs2tar -r . $EROFS_SNAPS_WORK/c2f/seed-v0/systems/accountsservice_1.snap | mksquashfs - $EROFS_SNAPS_RAM/inputs/accountsservice_1-V0L.snap -tar -noappend -no-progress -comp xz -b 131072 -mkfs-time 1700000000
avahi_890-V0L                      sqfs2tar -r . $EROFS_SNAPS_WORK/c2f/seed-v0/snaps/avahi_890.snap | mksquashfs - $EROFS_SNAPS_RAM/inputs/avahi_890-V0L.snap -tar -noappend -no-progress -comp xz -b 131072 -mkfs-time 1700000000
bare_5-V0L                         sqfs2tar -r . $EROFS_SNAPS_WORK/c2f/seed-v0/snaps/bare_5.snap | mksquashfs - $EROFS_SNAPS_RAM/inputs/bare_5-V0L.snap -tar -noappend -no-progress -comp xz -b 131072 -mkfs-time 1700000000
bluez_410-V0L                      sqfs2tar -r . $EROFS_SNAPS_WORK/c2f/seed-v0/snaps/bluez_410.snap | mksquashfs - $EROFS_SNAPS_RAM/inputs/bluez_410-V0L.snap -tar -noappend -no-progress -comp xz -b 131072 -mkfs-time 1700000000
bolt_0.9.10-1-V0L                  sqfs2tar -r . $EROFS_SNAPS_WORK/c2f/seed-v0/systems/bolt_0.9.10-1.snap | mksquashfs - $EROFS_SNAPS_RAM/inputs/bolt_0.9.10-1-V0L.snap -tar -noappend -no-progress -comp xz -b 131072 -mkfs-time 1700000000
core24_2307-V0L                    sqfs2tar -r . $EROFS_SNAPS_WORK/c2f/seed-v0/snaps/core24_2307.snap | mksquashfs - $EROFS_SNAPS_RAM/inputs/core24_2307-V0L.snap -tar -noappend -no-progress -comp xz -b 131072 -mkfs-time 1700000000
core26_750-V0L                     sqfs2tar -r . $EROFS_SNAPS_WORK/c2f/seed-v0/snaps/core26_750.snap | mksquashfs - $EROFS_SNAPS_RAM/inputs/core26_750-V0L.snap -tar -noappend -no-progress -comp xz -b 131072 -mkfs-time 1700000000
fprintd_1.94.5-4-V0L               sqfs2tar -r . $EROFS_SNAPS_WORK/c2f/seed-v0/systems/fprintd_1.94.5-4.snap | mksquashfs - $EROFS_SNAPS_RAM/inputs/fprintd_1.94.5-4-V0L.snap -tar -noappend -no-progress -comp xz -b 131072 -mkfs-time 1700000000
geoclue_1-V0L                      sqfs2tar -r . $EROFS_SNAPS_WORK/c2f/seed-v0/systems/geoclue_1.snap | mksquashfs - $EROFS_SNAPS_RAM/inputs/geoclue_1-V0L.snap -tar -noappend -no-progress -comp xz -b 131072 -mkfs-time 1700000000
gnome-46-2404_184-V0L              sqfs2tar -r . $EROFS_SNAPS_WORK/c2f/seed-v0/snaps/gnome-46-2404_184.snap | mksquashfs - $EROFS_SNAPS_RAM/inputs/gnome-46-2404_184-V0L.snap -tar -noappend -no-progress -comp lzo -b 131072 -mkfs-time 1700000000
gnome-desktop-runtime_1-V0L        sqfs2tar -r . $EROFS_SNAPS_WORK/c2f/seed-v0/systems/gnome-desktop-runtime_1.snap | mksquashfs - $EROFS_SNAPS_RAM/inputs/gnome-desktop-runtime_1-V0L.snap -tar -noappend -no-progress -comp xz -b 131072 -mkfs-time 1700000000
gtk-common-themes_1535-V0L         sqfs2tar -r . $EROFS_SNAPS_WORK/c2f/seed-v0/snaps/gtk-common-themes_1535.snap | mksquashfs - $EROFS_SNAPS_RAM/inputs/gtk-common-themes_1535-V0L.snap -tar -noappend -no-progress -comp lzo -b 131072 -mkfs-time 1700000000
mesa-2404_1839-V0L                 sqfs2tar -r . $EROFS_SNAPS_WORK/c2f/seed-v0/snaps/mesa-2404_1839.snap | mksquashfs - $EROFS_SNAPS_RAM/inputs/mesa-2404_1839-V0L.snap -tar -noappend -no-progress -comp lzo -b 131072 -mkfs-time 1700000000
network-manager_1074-V0L           sqfs2tar -r . $EROFS_SNAPS_WORK/c2f/seed-v0/snaps/network-manager_1074.snap | mksquashfs - $EROFS_SNAPS_RAM/inputs/network-manager_1074-V0L.snap -tar -noappend -no-progress -comp xz -b 131072 -mkfs-time 1700000000
pipewire_1.6.2-1ubuntu1.2-V0L      sqfs2tar -r . $EROFS_SNAPS_WORK/c2f/seed-v0/systems/pipewire_1.6.2-1ubuntu1.2.snap | mksquashfs - $EROFS_SNAPS_RAM/inputs/pipewire_1.6.2-1ubuntu1.2-V0L.snap -tar -noappend -no-progress -comp xz -b 131072 -mkfs-time 1700000000
provd_0.1.5+t26handover-V0L        sqfs2tar -r . $EROFS_SNAPS_WORK/c2f/seed-v0/systems/provd_0.1.5+t26handover.snap | mksquashfs - $EROFS_SNAPS_RAM/inputs/provd_0.1.5+t26handover-V0L.snap -tar -noappend -no-progress -comp xz -b 131072 -mkfs-time 1700000000
snapd-V0L                          sqfs2tar -r . $EROFS_SNAPS_WORK/c2e/work/snapd-desktop26-erofs.snap | mksquashfs - $EROFS_SNAPS_RAM/inputs/snapd-V0L.snap -tar -noappend -no-progress -comp xz -b 131072 -mkfs-time 1700000000
snap-store_1509-V0L                sqfs2tar -r . $EROFS_SNAPS_WORK/c2f/seed-v0/snaps/snap-store_1509.snap | mksquashfs - $EROFS_SNAPS_RAM/inputs/snap-store_1509-V0L.snap -tar -noappend -no-progress -comp xz -b 131072 -mkfs-time 1700000000
ubuntu-desktop-a11y_20261121+git8649ca5-V0L sqfs2tar -r . $EROFS_SNAPS_WORK/c2f/seed-v0/systems/ubuntu-desktop-a11y_20261121+git8649ca5.snap | mksquashfs - $EROFS_SNAPS_RAM/inputs/ubuntu-desktop-a11y_20261121+git8649ca5-V0L.snap -tar -noappend -no-progress -comp xz -b 131072 -mkfs-time 1700000000
ubuntu-desktop-init_0+git.412b6d77d-V0L sqfs2tar -r . $EROFS_SNAPS_WORK/c2f/seed-v0/systems/ubuntu-desktop-init_0+git.412b6d77d.snap | mksquashfs - $EROFS_SNAPS_RAM/inputs/ubuntu-desktop-init_0+git.412b6d77d-V0L.snap -tar -noappend -no-progress -comp xz -b 131072 -mkfs-time 1700000000
ubuntu-desktop-session_20261121+git899b70e-V0L sqfs2tar -r . $EROFS_SNAPS_WORK/c2f/seed-v0/systems/ubuntu-desktop-session_20261121+git899b70e.snap | mksquashfs - $EROFS_SNAPS_RAM/inputs/ubuntu-desktop-session_20261121+git899b70e-V0L.snap -tar -noappend -no-progress -comp xz -b 131072 -mkfs-time 1700000000
udisks2_126-V0L                    sqfs2tar -r . $EROFS_SNAPS_WORK/c2f/seed-v0/snaps/udisks2_126.snap | mksquashfs - $EROFS_SNAPS_RAM/inputs/udisks2_126-V0L.snap -tar -noappend -no-progress -comp xz -b 131072 -mkfs-time 1700000000
upower_17-V0L                      sqfs2tar -r . $EROFS_SNAPS_WORK/c2f/seed-v0/snaps/upower_17.snap | mksquashfs - $EROFS_SNAPS_RAM/inputs/upower_17-V0L.snap -tar -noappend -no-progress -comp xz -b 131072 -mkfs-time 1700000000
base/gadget: -comp zstd -b 131072 (build.sh re-packs those two)
note: a squashfs image does not record its compressor level, so
      each blob is repacked at the tool default for its
      compressor (-mkfs-time is fixed, so rebuilds are identical).
