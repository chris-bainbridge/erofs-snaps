#!/bin/bash
# check-equality.sh <VARIANT> -- prove a variant's converted blobs are
# content- and metadata-equal to the V0 blobs they were converted from.
#
# Amendment 4: nothing is unpacked to disk.  Two independent proofs:
#
#   1. every converted blob the build produced has an EMPTY <blob>.verify
#      file.  convert-snap.sh writes that file as the diff between
#        A  tar-manifest.py over `sqfs2tar -r . <source>` (the streaming
#           source: owner, mode, uid/gid, mtime, rdev, symlink target,
#           hardlink content, xattrs incl. security.capability) and
#        C  manifest.py of the produced image, extracted with
#           `fsck.erofs --extract` (EROFS arms) or `unsquashfs -d`
#           (squashfs arms) into the RAM scratch.
#      An empty diff means the images carry exactly what the source had.
#   2. for the three reference payloads (snapd, core26, gnome-46-2404) the
#      A and C manifests are regenerated here, saved (xz -9) and diffed
#      line by line, so the evidence survives the scratch.
#
# usage: check-equality.sh <VARIANT>
#   needs C2_RAM_ROOT (the build scratch, holding inputs/) and the variant
#   build to have run in this scratch.
#
# prints one TSV line per reference payload and a summary; writes
# $C2_OUT/equality/<VARIANT>-*.manifest.xz.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
# shellcheck source=common.sh
source "${here}/common.sh"
# shellcheck source=variants.conf
source "${here}/variants.conf"

[[ $# -eq 1 ]] || { echo "usage: check-equality.sh <VARIANT>" >&2; exit 2; }
variant=$1
variant_valid "${variant}" || die "unknown variant ${variant}"
ram=${C2_RAM_ROOT:-}
[[ -n ${ram} && -d ${ram}/inputs ]] || die "C2_RAM_ROOT must hold the build's inputs/"
inputs=${ram}/inputs
outdir=${C2_OUT}/equality
mkdir -p "${outdir}"

# The extraction must reproduce faked ownership, so everything below runs
# inside one fakeroot session.
if [[ -z ${FAKEROOTKEY:-} ]]; then
	exec fakeroot -- "$0" "$@"
fi

# extract-image <image> <dir>: format-agnostic extraction (magic, not name)
extract_image() {
	local img=$1 dir=$2
	rm -rf "${dir}"
	magic=$(od -An -c -N4 "${img}" 2>/dev/null | tr -d ' \n')
	if [[ ${magic} == hsqs ]]; then
		unsquashfs -no-progress -d "${dir}" "${img}" >/dev/null 2>&1
	else
		"${FSCK_EROFS}" --extract="${dir}" --xattrs --force "${img}" >/dev/null 2>&1
	fi
}

# 1. all converted blobs: the per-blob streaming equality proof
n_total=0 n_empty=0
declare -a bad=()
for v in "${inputs}"/*-"${variant}".snap.verify; do
	[[ -f ${v} ]] || continue
	n_total=$((n_total + 1))
	if [[ -s ${v} ]]; then bad+=("$(basename "${v}")"); else n_empty=$((n_empty + 1)); fi
done
printf 'blobs\t%d\nblobs_equal\t%d\n' "${n_total}" "${n_empty}"
for b in "${bad[@]:-}"; do [[ -n ${b} ]] && printf 'DIFF\t%s\n' "${b}"; done

# 2. the three reference payloads, A and C regenerated and kept
refs=(
	"snapd|${C2_SNAPD_SNAP}"
	"core26|${C2_SEED}/snaps/core26_750.snap"
	"gnome-46-2404|${C2_SEED}/snaps/gnome-46-2404_184.snap"
)
work=${ram}/eq
rm -rf "${work}"
mkdir -p "${work}"
for ref in "${refs[@]}"; do
	name=${ref%%|*}; src=${ref##*|}
	img=${inputs}/snapd-${variant}.snap
	[[ ${name} != snapd ]] && img=$(ls "${inputs}/${name}"_*-"${variant}".snap 2>/dev/null | head -1 || true)
	[[ -n ${img} && -f ${img} ]] || die "no converted blob for ${name} in ${inputs}"
	sqfs2tar -r . "${src}" | "${here}/tar-manifest.py" >"${work}/${name}-A.manifest"
	extract_image "${img}" "${work}/${name}-ext"
	python3 "${here}/manifest.py" "${work}/${name}-ext" >"${work}/${name}-C.manifest"
	rm -rf "${work}/${name}-ext"
	if diff -q "${work}/${name}-A.manifest" "${work}/${name}-C.manifest" >/dev/null; then
		res=identical
	else
		res=DIFF
	fi
	entries=$(wc -l <"${work}/${name}-A.manifest")
	xz -9 -T0 -c "${work}/${name}-A.manifest" >"${outdir}/${variant}-${name}-A.manifest.xz"
	xz -9 -T0 -c "${work}/${name}-C.manifest" >"${outdir}/${variant}-${name}-C.manifest.xz"
	rm -f "${work}/${name}-A.manifest" "${work}/${name}-C.manifest"
	printf '%s\t%s\t%s\t%d\n' "ref" "${name}" "${res}" "${entries}"
done
rmdir "${work}" 2>/dev/null || true
