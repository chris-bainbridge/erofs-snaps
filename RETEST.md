# Retest / rebuild on a generic host

This describes how to rebuild and re-run the EROFS-for-snaps work from this
archive.  It assumes a Linux host with QEMU/KVM, Go, a C toolchain, and
enough RAM to hold one build tree plus one VM.  Nothing is installed
system-wide: every build tree, conversion output and VM disk belongs under
`$EROFS_SNAPS_RAM` (a RAM-backed tmpfs) and only finished sparse images are
copied to normal disk, at a capped rate.

## 0. Environment

All scripts read these variables; there are no machine-specific defaults.

| variable | meaning |
|---|---|
| `EROFS_SNAPS_WORK` | normal-disk work root (default `$HOME/erofs-snaps-work`) |
| `EROFS_SNAPS_RAM` | RAM-backed tmpfs for builds, overlays and scratch (default `${TMPDIR:-/tmp}/erofs-snaps-ram`) |
| `EROFS_SSH_KEY` | private key whose public half the test image authorises for root SSH |
| `EROFS_ACCOUNT_KEY` | model account key used by `ubuntu-image` / `go-build` |
| `EROFS_SNAPS_USER` | test account name baked into the image (default `testuser`) |
| `EROFS_SNAPS_PASSWORD` | test account password (required, no default) |
| `EROFS_SNAPS_ROOT_PASSWORD` | root password (required, no default) |
| `EROFS_UTILS_REPO` | erofs-utils checkout (default `$HOME/git/erofs-utils`) |
| `EROFS_UCD_REPO` | ubuntu-core-desktop checkout (default `$HOME/git/ubuntu-core-desktop`) |
| `EROFS_SNAPD_REPO` | snapd checkout (default `$HOME/git/snapd`) |
| `EROFS_UBUNTU_IMAGE_REPO` | ubuntu-image checkout (default `$HOME/git/ubuntu-image`) |
| `EROFS_SNAPS_HOST_IP` | host address the bench guest uses for the gate server (default `10.0.2.2`, the QEMU user-net gateway; set it to your bridge address if you use one) |

Create the RAM area before starting, for example:

    mkdir -p "$EROFS_SNAPS_RAM"
    mount -t tmpfs -o size=32G tmpfs "$EROFS_SNAPS_RAM"   # or use an existing tmpfs

Do not build or unpack trees on a slow disk.  One VM at a time; check that
its MAC is not already in a running `qemu-system` command line.

## 1. Restore the source trees

The source changes are `git format-patch` series under
`sources/<project>/patches/<branch>/`.  Apply each series to its recorded
base commit (see `sources/SOURCES.md` for URLs, bases, purposes and
licences).  Commit ids after `git am` can differ from the recorded heads
because the committer identity/time differ; the patch content is
authoritative.

snapd, `erofs-desktop26` (the deliverable branch):

    git init "$EROFS_SNAPD_REPO"
    cd "$EROFS_SNAPD_REPO"
    git remote add origin https://github.com/canonical/snapd.git
    git remote add ucdsnapd https://github.com/canonical/ubuntu-core-desktop-snapd.git
    git fetch ucdsnapd desktop/26
    git checkout -b erofs-desktop26 FETCH_HEAD
    git am /path/to/erofs-snaps/sources/snapd/patches/erofs-desktop26/*.patch

For the other snapd branches use the same pattern with the base and patch
directory from `SOURCES.md` (`erofs-poc` is based on canonical
`origin/master` `86e1005`; `erofs-min-store` on `ucdsnapd/desktop/26`
`55d47edf`).

ubuntu-image (the public fork branch already contains these commits):

    git clone https://github.com/chris-bainbridge/ubuntu-image.git "$EROFS_UBUNTU_IMAGE_REPO"
    cd "$EROFS_UBUNTU_IMAGE_REPO"
    git checkout e33f9f4
    git am /path/to/erofs-snaps/sources/ubuntu-image/patches/fix-propagate-helper-stderr/*.patch

erofs-utils, the source the host tools were built from (base `bf89f13`):

    git clone https://github.com/erofs/erofs-utils.git "$EROFS_UTILS_REPO"
    cd "$EROFS_UTILS_REPO"
    git checkout -b used bf89f13
    git am /path/to/erofs-snaps/sources/erofs-utils/patches/fix-dedupe-secondary-alg/*.patch

For a `mkfs.erofs` with the tail-corruption fix, apply
`sources/erofs-utils/patches/fix-interlaced-ztailpacking/` to `bf89f13`
instead, or `sources/erofs-utils/patches/fix-interlaced-ztailpacking-90824c9/`
on top of the `used` branch.

## 2. Toolchain

All tool installs go under `$EROFS_SNAPS_RAM`; nothing is installed
system-wide.

### erofs-utils (host mkfs/fsck/dump)

    cd "$EROFS_UTILS_REPO"
    ./autogen.sh
    ./configure --prefix="$EROFS_SNAPS_RAM/tools/erofs-fix" --enable-lz4 --enable-lzma
    make -j"$(nproc)" && make install

`c2/common.sh` expects `C2_EROFS_TOOLS` to contain
`bin/{mkfs,fsck,dump}.erofs`.

### squashfs-tools-ng (`sqfs2tar`)

    ./c2/provision-tar-tools.sh "$EROFS_SNAPS_RAM/tar-tools"
    export C2_TAR_TOOLS="$EROFS_SNAPS_RAM/tar-tools"

The script downloads the two `.deb` files with unprivileged
`apt-get download` and unpacks them; no root.

### ubuntu-image

    cd "$EROFS_SNAPD_REPO"
    git checkout <erofs-poc head>
    cd "$EROFS_UBUNTU_IMAGE_REPO"
    go mod edit -replace github.com/snapcore/snapd="$EROFS_SNAPD_REPO"
    go build -mod=mod -o "$EROFS_SNAPS_RAM/tools/ubuntu-image" ./cmd/ubuntu-image

`c2/build-ubuntu-image.sh` automates this (`C2_SNAPD_REPO`,
`C2_UBUNTU_IMAGE_REPO` are overridable) and writes a `.provenance` file.
Put the binary on `PATH` as `c2/bin/ubuntu-image` or pass `C2_UBUNTU_IMAGE`.

### snapd binaries and the snapd snap

    cd "$EROFS_SNAPD_REPO"
    git checkout <erofs-desktop26 head>
    cd /path/to/erofs-snaps
    C2_SNAPD_REPO="$EROFS_SNAPD_REPO" ./c2/build-snapd-bins.sh "$EROFS_SNAPS_RAM/gobin/bin"

    ./c2/repack-snapd.sh \
        <store-snapd-carrier.snap> \
        "$EROFS_SNAPS_RAM/gobin/bin" \
        "$EROFS_SNAPS_RAM/snapd-erofs.snap" \
        "$EROFS_SNAPS_RAM/tools/erofs-fix/bin"

The carrier snap (store snapd `2.76.3+g55d47ed`) is not included.  Any
current store snapd snap of the same series can be used as the carrier if
its binaries are replaced as above.

### kernel snap

Needs `fakeroot`, `sbsigntool` (`sbattach`), `objcopy`, `zstd`, `cpio`.

    ./c2/rebuild-kernel-snap.sh \
        --kernel-snap <store-pc-kernel-3935.snap> \
        --bootstrap "$EROFS_SNAPS_RAM/gobin/bin/snap-bootstrap" \
        --out "$EROFS_SNAPS_RAM/pc-kernel-erofs-initrd.snap"

The rebuilt kernel has its Canonical Secure Boot signature stripped, so boot
the VM with Secure Boot off.  The store `pc-kernel` rev 3935 source snap is
not included; the rebuilt snap is not either.

### seed snaps

The C.3-C.5 builds need the V0 seed blobs (23 snaps plus base and gadget) and
the V0 master.  They are store artifacts and are not included.  Rebuild them
with the ubuntu-core-desktop project's own `go-build`:

    cd "$EROFS_UCD_REPO" && ./go-build gnome
    # then c2/extract-seed.sh from that image, see its header

Store revisions may disappear; that is why the scripts and result records
are archived even though the blobs are not.

## 3. Build one variant

    export C2_RAM_ROOT="$EROFS_SNAPS_RAM/build"
    export C2_OUT="$EROFS_SNAPS_WORK/out"
    export C2_SEED="$EROFS_SNAPS_RAM/seed-v0"
    export C2_SNAPD_SNAP="$EROFS_SNAPS_RAM/snapd-erofs.snap"
    export C2_PC_KERNEL_SNAP="$EROFS_SNAPS_RAM/pc-kernel-erofs-initrd.snap"
    export C2_EROFS_TOOLS="$EROFS_SNAPS_RAM/tools/erofs-fix"
    export C2_TAR_TOOLS="$EROFS_SNAPS_RAM/tar-tools"
    export C2_COPY_RATE_MB=40
    export PATH="$PWD/c2/bin:$C2_EROFS_TOOLS/bin:$PATH"

    ./c2/build-variant.sh V4 --jobs 4 --workers 16

Output: `$C2_OUT/V4/V4-master.img`, `BUILD-RECORD.md`, `seed-audit.tsv`,
per-blob conversion proofs.  V4 is the EROFS zstd/256K arm.  The arm list
and parameters are in `c2/variants.conf`; V5 is the Amendment-5 arm
(`-zzstd,19 -C262144 -Efragments`, no ztailpacking).

`build-variant.sh` requires `$C2_RAM_ROOT` and stops if the master already
exists (`--force` to rebuild).  The master is the only normal-disk write; it
is copied sparse at `C2_COPY_RATE_MB` (40 MB/s).

## 4. Boot sweep

One VM at a time: free MAC check, host contention gate, 4 vCPU / 8 GiB,
qcow2 overlay in RAM with `cache=unsafe`, master opened read-only.  Pass the
key the image authorises.

Single smoke session:

    ./boot/run-boots.sh \
        --master "$C2_OUT/V4/V4-master.img" \
        --variant V4 \
        --out "$EROFS_SNAPS_RAM/boots/test" \
        --first 1 --later 2 \
        --label TEST \
        --overlay-dir "$EROFS_SNAPS_RAM/overlays" \
        --ssh-key "$EROFS_SSH_KEY" \
        --destroy

The full pre-registered sweep:

    C5_REPO=$PWD \
    C5_MASTER_ROOT="$EROFS_SNAPS_WORK/out" \
    C5_V0_MASTER="$EROFS_SNAPS_WORK/out/V0/V0-gobuild.img" \
    C5_SSH_KEY="$EROFS_SSH_KEY" \
    C5_OVERLAY_ROOT="$EROFS_SNAPS_RAM/overlays" \
    ./results/c5/run-sweep.sh

`run-sweep.sh` is resumable: sessions whose `STATUS` is COMPLETE or MISSING
are skipped.  It reads the fixed `results/c5/plan.tsv` and records MISSING
after the replacement cap.  To reproduce the archived result, restore all
seven masters (V0, V0L, V1-V5) and run it without a `C5_PLAN` override.

Analysis:

    python3 results/c5/analyse.py --json "$EROFS_SNAPS_RAM/analysis.json" --markdown

It reads `results/c5/sessions/*/runs.csv`, `sizes.tsv` and
`conns-smoke/<arm>.txt`; see `results/c5/PLAN.md` for the pre-registered
decision rule and `results/c5/RESULTS.md` for the outcome.

## 5. Headless Ubuntu Core 26 (IoT) check

The C.7 arms are built from the official `ubuntu-core-26-amd64.img` seed
blobs.  Put the five blobs under `$C7_SEED/snaps`, a signed dangerous model
and a `system-user` assertion under `$C7_MODEL_DIR`, then:

    export C7_SEED="$EROFS_SNAPS_RAM/c7/seed-official"
    export C7_RAM_ROOT="$EROFS_SNAPS_RAM/c7"
    export C7_MODEL_DIR=/path/to/model
    export C7_SSH_KEY="$EROFS_SSH_KEY"
    export C7_MASTER_ROOT="$EROFS_SNAPS_WORK/c7"

    ./results/c7/build-arm.sh IoT-xz
    ./results/c7/build-arm.sh IoT-zstd
    python3 results/c7/run-sweep.py
    python3 results/c7/analyse.py

`run-sweep.py` is resumable and reads `results/c7/plan.tsv`.  See
`results/c7/PLAN.md` and `results/c7/RESULTS.md`.

## 6. Hard-coded paths and overrides

Most `c2/` paths are `C2_*` variables in `c2/common.sh`.  A re-run needs:

| script | variable | default |
|---|---|---|
| `c2/common.sh` | `C2_SCRATCH` | `$EROFS_SNAPS_WORK/c2` |
| | `C2_OUT` | `$EROFS_SNAPS_WORK/c3` |
| | `C2_SEED` | `$EROFS_SNAPS_WORK/c2f/seed-v0` |
| | `C2_SNAPD_SNAP` | `$EROFS_SNAPS_WORK/c2e/work/snapd-desktop26-erofs.snap` |
| | `C2_PC_KERNEL_SNAP` | `$C2_SCRATCH/pc-kernel-erofs-initrd.snap` |
| | `C2_EROFS_TOOLS` | `$EROFS_SNAPS_WORK/tools/erofs-fix` |
| | `C2_TAR_TOOLS` | `$C2_RAM_ROOT/tar-tools` or `$C2_SCRATCH/tar-tools` |
| | `C2_UCD_REPO` | `$EROFS_UCD_REPO` |
| | `C2_SNAPD_REPO` | `$EROFS_SNAPD_REPO` |
| | `C2_V0_MASTER` | `$EROFS_SNAPS_WORK/c1/V0-master.img` |
| `c2/build-variant.sh` | `C2_RAM_ROOT` (required), `C2_V0_OUT`, `C2_V0_GOBUILD_IMG` | `$EROFS_SNAPS_WORK/c1` |
| `c2/build-erofs-image.sh` | `C2_MODEL_ACCOUNT_KEY` | `$EROFS_ACCOUNT_KEY` (required) |
| `c2/build-ubuntu-image.sh` | `C2_UBUNTU_IMAGE_REPO` | `$EROFS_UBUNTU_IMAGE_REPO` |
| `results/c5/run-sweep.sh` | `C5_REPO`, `C5_PLAN`, `C5_SESSIONS`, `C5_SSH_KEY`, `C5_OVERLAY_ROOT`, `C5_MASTER_ROOT`, `C5_V0_MASTER`, `C5_LOG` | repo-relative / `EROFS_*` |
| `boot/bootrun.py` | `BOOT_SSH_KEY` (or `--ssh-key`) | none (required) |
| `boot/run-boots.sh` | `--ssh-key`, `--cpuset`, `--mac`, `--overlay-dir` | image-specific |
| `results/c7/run-sweep.py` | `C7_MASTER_ROOT`, `C7_OVERLAY_DIR`, `C7_SSH_KEY`, `C7_CPUSET` | `EROFS_*` |
| `results/c7/build-arm.sh` | `C7_SEED`, `C7_RAM_ROOT`, `C7_OUT`, `C7_MODEL_DIR` | `EROFS_*` |

## 7. Reproduction caveats

- **mksquashfs version.**  The V0L and V1 seed snaps were squashfs and cannot
  be reproduced byte-identically on a host with a different `mksquashfs`.
  EROFS arms V2-V5 reproduce exactly (verified for their snapd snaps).
- **Secure Boot.**  The rebuilt `pc-kernel` has a stripped signature and only
  boots with Secure Boot off.
- **Store revisions.**  `pc-kernel` rev 3935 and the seed snaps are store
  artifacts and are not included.
- **erofs-utils bug.**  `-Efragments` + `-Eztailpacking` corrupts inline
  tails at some levels; V5 deliberately omits ztailpacking.  The fix is in
  `sources/erofs-utils/` and was reported upstream as
  `erofs/erofs-utils#64`.
- **pc-kernel format.**  The kernel snap stays squashfs: signed grub in
  install mode cannot read a zstd squashfs kernel snap.

## 8. I/O, memory and VM rules (must keep for comparable data)

- Put every build tree, conversion output, overlay and ubuntu-image workdir
  in the RAM scratch area (`$EROFS_SNAPS_RAM`, `C2_RAM_ROOT`,
  `--overlay-dir`).  A slow QLC disk drops to ~50 MB/s under sustained
  writes and stalls the desktop.
- One sparse master copy out per build, `C2_COPY_RATE_MB=40`, `ionice -c3`,
  `nice -n19`.  The masters are ~2-4 GB allocated each.
- One VM at a time; check the MAC is not in any running `qemu-system`
  command line; use a fresh qcow2 overlay (`cache=unsafe`) over a read-only
  master; never boot the master directly.
- Host contention guard: `bench/host-gate.py` must report ok (load1 < 16,
  busy < 0.50, other qemu < 100%); cotenant boots are invalid, not data.
- Memory: run at most 4 conversion jobs x 16 mkfs workers and do not copy
  while building.
- Do not leave VMs, containers or build trees running after a session; stop
  and destroy them, then free the RAM area.
