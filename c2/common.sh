# c2/common.sh -- shared paths and helpers for the C.2 variant builds.
#
# source this from every c2 script; it does not change directory.

C2_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# Generic, overridable locations.  Nothing below assumes a particular
# host or user name.
EROFS_SNAPS_WORK=${EROFS_SNAPS_WORK:-$HOME/erofs-snaps-work}
EROFS_SNAPS_RAM=${EROFS_SNAPS_RAM:-${TMPDIR:-/tmp}/erofs-snaps-ram}
EROFS_UTILS_REPO=${EROFS_UTILS_REPO:-$HOME/git/erofs-utils}
EROFS_UCD_REPO=${EROFS_UCD_REPO:-$HOME/git/ubuntu-core-desktop}
EROFS_SNAPD_REPO=${EROFS_SNAPD_REPO:-$HOME/git/snapd}
EROFS_UBUNTU_IMAGE_REPO=${EROFS_UBUNTU_IMAGE_REPO:-$HOME/git/ubuntu-image}
SNAP_EROFS_DIR="$(dirname "${C2_DIR}")"
C2_SCRATCH=${C2_SCRATCH:-$EROFS_SNAPS_WORK/c2}
C2_OUT=${C2_OUT:-$EROFS_SNAPS_WORK/c3}
# erofs-utils 1.9.4 built from $EROFS_UTILS_REPO 90824c9 with
# --enable-multithreading (host build, owned by a cotenant; read-only
# use, never rebuilt or modified here).
C2_EROFS_TOOLS=${C2_EROFS_TOOLS:-$EROFS_SNAPS_WORK/tools/erofs-fix}
# Provenance of that build (it is NOT the current HEAD of the shared
# $EROFS_UTILS_REPO checkout, which cotenants advance): the tools
# were built from the tarball of commit 90824c9.  SHA256 of the tarball is
# recorded so a rebuild can prove it used the same source.
C2_EROFS_COMMIT=${C2_EROFS_COMMIT:-90824c91dbb75046e91670b6abbac96de1e60a0a}
C2_EROFS_TARBALL_SHA256=${C2_EROFS_TARBALL_SHA256:-d1077d10d20395c4bfd4ca39605e6e8d6847ba3effdbb1c0fa10ce9520295ec5}
MKFS_EROFS=${MKFS_EROFS:-${C2_EROFS_TOOLS}/bin/mkfs.erofs}
FSCK_EROFS=${FSCK_EROFS:-${C2_EROFS_TOOLS}/bin/fsck.erofs}
DUMP_EROFS=${DUMP_EROFS:-${C2_EROFS_TOOLS}/bin/dump.erofs}

# Amendment 4 (low-write policy): conversions stream the squashfs payload as
# a tar archive straight into mkfs.erofs --tar=f / mksquashfs -tar, so a tree
# is never unpacked to disk.  sqfs2tar comes from squashfs-tools-ng, which is
# not installed on the host; provision-tar-tools.sh fetches the two .deb
# packages without root into C2_TAR_TOOLS (a RAM scratch for real builds).
C2_TAR_TOOLS=${C2_TAR_TOOLS:-${C2_RAM_ROOT:-${C2_SCRATCH}}/tar-tools}
sqfs2tar() {
	local tool
	# `command -v sqfs2tar` would find this very function; type -P only
	# searches PATH, which is what we want.
	tool=$(type -P sqfs2tar) || true
	if [[ -z ${tool} ]]; then
		tool=${C2_TAR_TOOLS}/usr/bin/sqfs2tar
		[[ -x ${tool} ]] ||
			die "no sqfs2tar: run c2/provision-tar-tools.sh ${C2_TAR_TOOLS} (squashfs-tools-ng is not installed on the host)"
		LD_LIBRARY_PATH="${C2_TAR_TOOLS}/usr/lib/x86_64-linux-gnu${LD_LIBRARY_PATH:+:${LD_LIBRARY_PATH}}" \
			"${tool}" "$@"
		return
	fi
	"${tool}" "$@"
}

# C.3 writes its images once, through this capped sparse copier.
C2_SPARSE_COPY=${C2_SPARSE_COPY:-${C2_DIR}/sparse-copy.py}
C2_COPY_RATE_MB=${C2_COPY_RATE_MB:-40}

# V0 baseline: the recorded Step 8 master image and the ubuntu-core-desktop
# tree it was built from.
C2_V0_MASTER=${C2_V0_MASTER:-$EROFS_SNAPS_WORK/c1/V0-master.img}
C2_UCD_REPO=${C2_UCD_REPO:-$EROFS_UCD_REPO}
C2_UCD_COMMIT=${C2_UCD_COMMIT:-0ff953b725fdf2e5ec76b2673733481e65dd5603}
# The rebuilt V0 image's own 26 seed blobs (C.2f, image sha256 bbd3da50...,
# plain `./go-build gnome` on ubuntu-core-desktop a60b29374d), extracted once
# by extract-seed.sh.  C.3 baselines on that image; C.2's older c2/seed set
# (from the C.1 image) is superseded.
C2_SEED=${C2_SEED:-$EROFS_SNAPS_WORK/c2f/seed-v0}
# The EROFS snapd snap used by C.2f and every C.3 arm: the store 2.76.3
# snapd snap repacked with binaries from the snapd-erofs `erofs-desktop26`
# tree (sha256 8730afbf..., 55,115,776 B; see c2/STATUS.md C.2e).
C2_SNAPD_SNAP=${C2_SNAPD_SNAP:-$EROFS_SNAPS_WORK/c2e/work/snapd-desktop26-erofs.snap}
# snapd worktree with the EROFS PoC (ours; used to build snap-bootstrap).
C2_SNAPD_REPO=${C2_SNAPD_REPO:-$EROFS_SNAPD_REPO}
# The patched snap-bootstrap that goes into the initramfs (built from
# C2_SNAPD_REPO HEAD by the C.2 agent).
C2_BOOTSTRAP=${C2_BOOTSTRAP:-${C2_SCRATCH}/work/snap-bootstrap}
# Kernel snap rebuilt with an EROFS-capable initramfs (rebuild-kernel-snap.sh).
C2_PC_KERNEL_SNAP=${C2_PC_KERNEL_SNAP:-${C2_SCRATCH}/pc-kernel-erofs-initrd.snap}

die() {
	echo "c2: $*" >&2
	exit 1
}

# Re-exec the calling script under fakeroot unless already inside a faked
# session.  build.sh does the same; conversion and packing need faked
# ownership (unsquashfs' chown, mkfs.erofs' stat must agree).
ensure_fakeroot() {
	if [[ -z ${FAKEROOTKEY:-} ]]; then
		exec fakeroot -- "$@"
	fi
}

now_ns() { date +%s%N; }

elapsed() { awk -v s="$1" -v e="$2" 'BEGIN{printf "%.2f", (e-s)/1000000000}'; }
