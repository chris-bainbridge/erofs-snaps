#!/bin/bash
# verify-payload.sh <reference-tree> <candidate-tree-or-image>
#
# Run as root in the guest.  Builds a canonical manifest for the reference
# tree and for the candidate (a tree, or a squashfs/erofs image which is
# mounted read-only for the comparison) and diffs them.  Exit 0 only if
# every path matches in type, mode, uid, gid, size, mtime (seconds),
# symlink target, file sha256, device numbers, all xattrs, hardlink groups,
# and the meta/snap.yaml digest.
set -euo pipefail

here=$(cd "$(dirname "$0")" && pwd)
manifest=$here/manifest.py
[[ -f $manifest ]] || { echo "verify-payload: manifest.py not found next to script" >&2; exit 2; }
[[ $EUID -eq 0 ]] || { echo "verify-payload: must run as root in the guest" >&2; exit 2; }
[[ $# -eq 2 ]] || { echo "usage: verify-payload.sh <reference-tree> <candidate-tree-or-image>" >&2; exit 2; }
ref=$1
cand=$2
tmp=$(mktemp -d ${TMPDIR:-/tmp}/verify-payload.XXXXXX)
mnt=$tmp/mnt
mkdir -p "$mnt"
mounted=0

cleanup() {
	if [[ $mounted -eq 1 ]]; then
		umount "$mnt" 2>/dev/null || umount -l "$mnt" 2>/dev/null || true
	fi
	rm -rf "$tmp"
}
trap cleanup EXIT

ref_manifest=$tmp/ref.manifest
if [[ -n ${REF_MANIFEST:-} && -f ${REF_MANIFEST} ]]; then
	ref_manifest=$REF_MANIFEST
else
	python3 "$manifest" emit "$ref" "$ref_manifest" >/dev/null
fi

if [[ -d $cand ]]; then
	cand_manifest=$tmp/cand.manifest
	python3 "$manifest" emit "$cand" "$cand_manifest" >/dev/null
else
	[[ -f $cand ]] || { echo "verify-payload: no such tree or image: $cand" >&2; exit 2; }
	magic=$(od -An -tx1 -N4 "$cand" | tr -d ' \n')
	if [[ $magic == 68737173 ]]; then
		mount -t squashfs -o loop,ro "$cand" "$mnt"
	else
		# EROFS superblock magic 0xE0F5E1E2 at offset 1024, little endian.
		eoff=$(od -An -tx1 -j1024 -N4 "$cand" | tr -d ' \n')
		[[ $eoff == e2e1f5e0 ]] || { echo "verify-payload: $cand is neither squashfs nor erofs" >&2; exit 2; }
		mount -t erofs -o ro,loop "$cand" "$mnt"
	fi
	mounted=1
	cand_manifest=$tmp/cand.manifest
	python3 "$manifest" emit "$mnt" "$cand_manifest" >/dev/null
fi

python3 "$manifest" compare "$ref_manifest" "$cand_manifest"
