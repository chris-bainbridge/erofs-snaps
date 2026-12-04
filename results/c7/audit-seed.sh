#!/bin/bash
# audit-seed.sh <arm> -- audit the actual seed blobs inside an arm master.
#
# Extracts every blob from the image's ubuntu-seed FAT partition (no root,
# mtools), records size/sha256/compression/block size, and compares the
# sha256 with the repacked input the arm was assembled from.  pc-kernel is
# the shared xz repack in both arms (bootloader constraint); everything else
# is the arm's own recipe.
set -euo pipefail
EROFS_SNAPS_WORK=${EROFS_SNAPS_WORK:-$HOME/erofs-snaps-work}
EROFS_SNAPS_RAM=${EROFS_SNAPS_RAM:-${TMPDIR:-/tmp}/erofs-snaps-ram}
here=$(cd "$(dirname "$0")" && pwd)
arm=${1:?usage: audit-seed.sh <IoT-xz|IoT-zstd>}
repo=$(cd "${here}/../.." && pwd)
master=${C7_MASTER:-$EROFS_SNAPS_WORK/c7/${arm}/${arm}-master.img}
inputs=${C7_INPUTS:-$EROFS_SNAPS_RAM/c7/work-${arm}/inputs}
out=${C7_AUDIT_OUT:-${here}/${arm}/seed-audit.tsv}
start=$(sgdisk -p "${master}" 2>&1 | awk '$7 == "ubuntu-seed" {print $2}')
[[ -n ${start} ]] || { echo "no ubuntu-seed partition" >&2; exit 1; }
off=$(( start * 512 ))
label=$(mdir -b -i "${master}@@${off}" ::/systems 2>/dev/null |
	awk 'NF {n=$1; sub(/\/$/, "", n); sub(/.*\//, "", n); if (n != "") {print n; exit}}')
[[ -n ${label} ]] || { echo "no system label" >&2; exit 1; }
mkdir -p "${C7_TMP:-$EROFS_SNAPS_RAM/c7/tmp}"
tmp=$(mktemp -d "${C7_TMP:-$EROFS_SNAPS_RAM/c7/tmp}/c7audit.XXXXXX")
trap 'rm -rf "$tmp"' EXIT
mcopy -n -i "${master}@@${off}" "::/systems/${label}/snaps/"*.snap "${tmp}/"

printf 'snap\tfile\tsize\tsha256\tcompression\tblock_size\tinput_sha256\tmatch\n' >"${out}"
rc=0
for f in "${tmp}"/*.snap; do
	name=$(basename "${f}" .snap)
	name=${name%_*}
	# input file is name_<revision>.snap from the official seed
	inp=$(ls "${inputs}/${name}_"*.snap 2>/dev/null | head -1)
	[[ -n ${inp} ]] || { echo "no input for ${name}" >&2; rc=1; continue; }
	info=$(unsquashfs -s "${f}" 2>/dev/null)
	comp=$(printf '%s\n' "${info}" | awk '/^Compression /{print $2}')
	blk=$(printf '%s\n' "${info}" | awk '/^Block size /{print $3}')
	sha=$(sha256sum "${f}" | cut -d' ' -f1)
	isha=$(sha256sum "${inp}" | cut -d' ' -f1)
	if [[ ${sha} == "${isha}" ]]; then match=yes; else match=NO; rc=1; fi
	printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' \
		"${name}" "$(basename "${f}")" "$(stat -c %s "${f}")" \
		"${sha}" "${comp}" "${blk}" "${isha}" "${match}" >>"${out}"
done
cat "${out}"
exit "${rc}"
