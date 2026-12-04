#!/bin/bash
# mkfs-sweep.sh -- Amendment-2 mkfs wall-time matrix (C.3b).
#
# For each variant and each of the three reference payloads (avahi = small,
# gtk-common-themes = medium, gnome-46-2404 = large), time mkfs alone at 4
# and 16 workers.  The payload is materialised once as a tar stream in the
# RAM scratch (Amendment 4: nothing is unpacked to disk) and the produced
# image is discarded after it is timed.
#
# usage: mkfs-sweep.sh <ram-root> [variant ...]
#
# appends "<variant>\t<blob>\t<workers>\t<seconds>\t<bytes>\t<command>" to
# $C2_OUT/time/mkfs.tsv (the format c2/c3-table.py reads).
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
# shellcheck source=common.sh
source "${here}/common.sh"
# shellcheck source=variants.conf
source "${here}/variants.conf"

[[ $# -ge 1 ]] || { echo "usage: mkfs-sweep.sh <ram-root> [variant ...]" >&2; exit 2; }
ram=$1; shift
[[ -d ${ram} ]] || die "no RAM scratch ${ram}"
if [[ $# -gt 0 ]]; then variants=("$@"); else variants=(V0L V1 V2 V3 V4 V5); fi

tardir=${ram}/mkfs-tars
mkdir -p "${tardir}" "${C2_OUT}/time"
tsv=${C2_OUT}/time/mkfs.tsv
: >"${tsv}"

blobs=(
	"avahi_890|${C2_SEED}/snaps/avahi_890.snap"
	"gtk-common-themes_1535|${C2_SEED}/snaps/gtk-common-themes_1535.snap"
	"gnome-46-2404_184|${C2_SEED}/snaps/gnome-46-2404_184.snap"
)

for b in "${blobs[@]}"; do
	name=${b%%|*}; src=${b##*|}
	tar=${tardir}/${name}.tar
	if [[ ! -s ${tar} ]]; then
		echo "prep ${name} -> ${tar}" >&2
		"${here}/time-mkfs.sh" prep "${src}" "${tar}"
	fi
done

for v in "${variants[@]}"; do
	for b in "${blobs[@]}"; do
		name=${b%%|*}; src=${b##*|}
		for w in 4 16; do
			line=$("${here}/time-mkfs.sh" run "${v}" "${src}" "${tardir}/${name}.tar" "${w}")
			printf '%s\n' "${line}" | tee -a "${tsv}"
		done
	done
done
rm -rf "${tardir}"
echo "wrote ${tsv}" >&2
