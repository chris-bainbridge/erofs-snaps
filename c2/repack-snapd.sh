#!/bin/bash
# repack-snapd.sh <src-snapd-snap> <go-bin-dir> <out.snap> [<erofs-tools-dir>]
#
# Replace the Go binaries inside an existing snapd snap with ones built from
# the snapd-erofs worktree, keeping everything else byte-identical.
#
# The source snap must be the *store* snapd snap built from the same commit
# the worktree is based on (the desktop/26 branch): then the snap differs
# from the stock one only by the rebuilt Go binaries, instead of carrying the
# whole 2.78-era snapcraft tree (snap-confine, the bundled apparmor_parser,
# the tool set) next to a 2.76.x daemon.
#
# <erofs-tools-dir>, when given, holds dump.erofs and fsck.erofs; they are
# installed into /usr/bin so the daemon can read and unpack EROFS blobs
# without erofs-utils on the host (snap/erofs looks in the snapd snap first).
#
# All filesystem work happens in one fakeroot session: unsquashfs must be
# able to write usr/lib/snapd/snap-confine's security.capability xattr and
# mksquashfs must read it back, which only works when both run faked (a
# plain-user unsquashfs drops the capability, and a later faked
# mksquashfs then fails on the lost xattr).
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
# shellcheck source=common.sh
source "${here}/common.sh"

if [[ $# -lt 3 || $# -gt 4 ]]; then echo "usage: repack-snapd.sh <src-snapd-snap> <go-bin-dir> <out.snap> [<erofs-tools-dir>]" >&2; exit 2; fi
src=$1 gobin=$2 out=$3 erofsdir=${4:-}
[[ -f ${src} ]] || die "no snapd snap ${src}"
for b in snapd snap-repair snap-update-ns snapctl snap-bootstrap; do
	[[ -x ${gobin}/${b} ]] || die "missing ${gobin}/${b}"
done

if [[ -z ${FAKEROOTKEY:-} ]]; then
	exec fakeroot -- "$0" "$@"
fi

work=$(dirname "${out}")/repack-$(basename "${out}" .snap)
rm -rf "${work}"
mkdir -p "${work}"
cd "${work}"
unsquashfs -q -d root "${src}" >build.log 2>&1
install -m755 "${gobin}"/snapd "${gobin}"/snap-repair "${gobin}"/snap-update-ns \
	"${gobin}"/snapctl "${gobin}"/snap-bootstrap root/usr/lib/snapd/
# EROFS support: snapd shells out to dump.erofs/fsck.erofs for compressed file
# data and tree extraction, and looks for them in the snapd snap before PATH.
if [[ -n ${erofsdir} ]]; then
	for t in dump.erofs fsck.erofs; do
		[[ -x ${erofsdir}/${t} ]] || die "missing erofs tool ${erofsdir}/${t}"
		install -m755 "${erofsdir}/${t}" "root/usr/bin/${t}"
	done
fi
# The 2.78 snap routes /usr/bin/snap and the tool entry points through a
# multicall snapd (symlinks to ../lib/snapd/snapd and snapd-tool-wrap).  A
# 2.76.x set supplies them as real binaries: replace the links when the
# binaries were built, or the client/tools would run the daemon.
if [[ -x ${gobin}/snap ]]; then
	rm -f root/usr/bin/snap
	install -m755 "${gobin}"/snap root/usr/bin/snap
fi
for t in snapd-apparmor snap-preseed snap-fde-keymgr snap-gpio-helper \
	snap-recovery-chooser snap-exec; do
	[[ -x ${gobin}/${t} ]] || continue
	rm -f "root/usr/lib/snapd/${t}"
	install -m755 "${gobin}/${t}" "root/usr/lib/snapd/${t}"
done
# Keep the snap's own info file (SNAPD_APPARMOR_REEXEC, asserts formats) and
# only bump the version string, so the only delta is the binary set.
sed -i "s/^VERSION=.*/VERSION=${C2_SNAPD_VERSION:-2.78+erofs-poc.c2}/" root/usr/lib/snapd/info
cat root/usr/lib/snapd/info
# Keep meta/snap.yaml's version in step with the info file: the snap is local
# and unasserted (revision x1), so this changes nothing but the label `snap
# list` and the seed print, which is what makes the smoke evidence say which
# daemon an image carries.
sed -i "s/^version: .*/version: ${C2_SNAPD_VERSION:-2.78+erofs-poc.c2}/" root/meta/snap.yaml
find root -type f -exec chown 0:0 {} +
rm -f "${out}"
mksquashfs root "${out}" -noappend -comp xz -no-fragments -no-progress \
	-xattrs -all-root -quiet >>build.log 2>&1
echo "snapd snap: ${out} ($(stat -c %s "${out}") B, sha256 $(sha256sum "${out}" | cut -d' ' -f1))"
echo "binaries:   $(sha256sum "${gobin}"/snapd | cut -d' ' -f1)"
cd /
rm -rf "${work}"
