#!/bin/bash
# extract-seed.sh -- extract the V0 image's own 26 seed blobs, plus the
# model, from the recorded Step 8 master image into the C.2 input cache.
#
# The seed blobs are read with mtools from the ubuntu-seed FAT partition,
# so no root and no loop mount is needed.  Every blob is re-hashed and the
# result compared with the sizes recorded in the Step 8 build record
# (results/step8/build-record/seed-manifest.tsv) so a truncated or
# mis-parsed extraction fails loudly.
#
# The blobs are the canonical conversion inputs for every variant: they
# are exactly the files the V0 image seeds.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
# shellcheck source=common.sh
source "${here}/common.sh"

master=${1:-${C2_V0_MASTER}}
dest=${2:-${C2_SEED}}
manifest=${SEED_MANIFEST:-${SNAP_EROFS_DIR}/results/step8/build-record/seed-manifest.tsv}

[[ -f ${master} ]] || die "no master image ${master} (see results/step8/README.md)"
# SEED_MANIFEST=<empty file> skips the size cross-check (used for a baseline
# that has no recorded manifest yet; the C.2e go-build baseline is recorded in
# results/step8/build-record/seed-manifest-v0-gobuild.tsv).
[[ -f ${manifest} ]] || die "no seed manifest ${manifest}"

# ubuntu-seed is partition 2 of this gadget's GPT; find its start sector
# rather than hardcoding it.
start=$(sgdisk -p "${master}" 2>&1 | awk '$7 == "ubuntu-seed" {print $2}')
[[ -n ${start} ]] || die "cannot find the ubuntu-seed partition in ${master}"
offset=$(( start * 512 ))

mkdir -p "${dest}/snaps" "${dest}/systems"
rm -f "${dest}/snaps/"*.snap "${dest}/systems/"*.snap
mcopy -n -i "${master}@@${offset}" -s ::/snaps/* "${dest}/snaps/"
mcopy -n -i "${master}@@${offset}" -s ::/systems/*/snaps/* "${dest}/systems/"
mcopy -n -i "${master}@@${offset}" ::/systems/*/options.yaml "${dest}/options.yaml"

# Cross-check against the recorded sizes.
while IFS=$'\t' read -r name size _rest; do
	[[ ${name} == snap ]] && continue
	f=""
	for d in "${dest}/snaps" "${dest}/systems"; do
		for c in "${d}/${name}"*.snap; do
			[[ -f ${c} ]] && f=${c}
		done
	done
	[[ -n ${f} ]] || die "seed blob ${name} missing from ${dest}"
	actual=$(stat -c %s "${f}")
	[[ ${actual} == "${size}" ]] || die "size mismatch for ${name}: ${actual} != ${size}"
done <"${manifest}"

echo "extracted $(ls -1 "${dest}/snaps/"*.snap "${dest}/systems/"*.snap | wc -l) blobs into ${dest}"
sha256sum "${dest}/snaps/"*.snap "${dest}/systems/"*.snap | sed "s#${dest}/##" >"${dest}/SHA256SUMS"
cat "${dest}/SHA256SUMS"
