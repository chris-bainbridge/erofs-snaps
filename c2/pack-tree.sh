#!/bin/bash
# pack-tree.sh <tree> <out-image>
#
# Pack an already-customized snap tree into the current variant's container
# format and prove per-file metadata equality against the tree.  Called by
# the c2/bin/mksquashfs shim from inside ubuntu-core-desktop's build.sh (so
# it inherits that script's fakeroot session), for the base and gadget
# snaps only; every other seed snap is converted ahead of time by
# convert-snap.sh.
#
# Variant comes from $C2_VARIANT.  Writes <out>.cmd, <out>.manifest,
# <out>.verify next to the image.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
# shellcheck source=common.sh
source "${here}/common.sh"
# shellcheck source=variants.conf
source "${here}/variants.conf"

[[ $# -eq 2 ]] || { echo "usage: pack-tree.sh <tree> <out-image>" >&2; exit 2; }
tree=$(cd "$1" && pwd) out=$2
variant=${C2_VARIANT:?C2_VARIANT must be set}
variant_valid "${variant}" || die "unknown variant ${variant}"
[[ -n ${FAKEROOTKEY:-} ]] || die "pack-tree.sh must run inside build.sh's fakeroot session"
[[ -d ${tree} ]] || die "no tree ${tree}"

rm -f "${out}"

# The real mksquashfs, never "mksquashfs" from PATH: c2/bin/mksquashfs is the
# shim that *called* this script, so a PATH lookup would recurse for ever
# (the V0r hang of 2026-12-01: 6400 nested pack-tree wrappers).  The shim
# exports C2_REAL_MKSQUASHFS for exactly this.
real_mksquashfs=${C2_REAL_MKSQUASHFS:-/usr/bin/mksquashfs}

case ${V_FORMAT[$variant]} in
shipped)
	# V0 keeps build.sh's own mksquashfs invocation and flags verbatim.
	# shellcheck disable=SC2086
	cmd=("${real_mksquashfs}" . "${out}" -noappend ${V_SQUASHFS_V0_PARAMS})
	;;
squashfs)
	# shellcheck disable=SC2086
	cmd=("${real_mksquashfs}" . "${out}" -noappend -no-progress ${V_PARAMS[$variant]})
	;;
shipped-repack)
	# V0L: build.sh's customized base/gadget trees, packed with the same
	# compression and block size the *shipped* blobs use.  Detected from the
	# V0 seed's base/gadget blobs by build-variant.sh (both zstd/128K on
	# this seed) and passed in as C2_PACK_SQFS_PARAMS.
	[[ -n ${C2_PACK_SQFS_PARAMS:-} ]] || die "C2_PACK_SQFS_PARAMS must be set for ${variant}"
	# shellcheck disable=SC2086
	cmd=("${real_mksquashfs}" . "${out}" -noappend -no-progress ${C2_PACK_SQFS_PARAMS} ${V_SQFS_REPRO})
	;;
erofs)
	workers=${C2_WORKERS:-4}
	# shellcheck disable=SC2086
	cmd=("${MKFS_EROFS}" ${V_EROFS_REPRO} ${V_PARAMS[$variant]} --workers="${workers}" "${out}" .)
	;;
esac

printf 'cd %q && %q' "${tree}" "${cmd[0]}" >"${out}.cmd"
printf ' %q' "${cmd[@]:1}" >>"${out}.cmd"
echo >>"${out}.cmd"
( cd "${tree}" && "${cmd[@]}" )

python3 "${here}/manifest.py" "${tree}" >"${out}.manifest"
case ${V_FORMAT[$variant]} in
erofs) "${FSCK_EROFS}" --extract="${tree%/*}/.verify-extract" --path=/ --xattrs "${out}" ;;
*) unsquashfs -q -d "${tree%/*}/.verify-extract" "${out}" ;;
esac
python3 "${here}/manifest.py" "${tree%/*}/.verify-extract" >"${tree%/*}/.verify-extract.manifest"
if ! diff -u "${out}.manifest" "${tree%/*}/.verify-extract.manifest" >"${out}.verify"; then
	head -20 "${out}.verify" >&2
	die "${variant}: metadata mismatch after packing ${out}"
fi
rm -rf "${tree%/*}/.verify-extract" "${tree%/*}/.verify-extract.manifest"
