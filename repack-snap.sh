#!/bin/bash
# repack-snap.sh <arm> <tree> <out-image> [pcluster]
#
# Run as root in the guest.  Builds one arm from an already-unpacked tree
# (the identical tree produced by "unsquashfs -d tree <shipped.snap>") and
# prints the build wall time in seconds on stdout.  The exact command line
# is recorded in <out-image>.cmd, the build log in <out-image>.build.log.
# All flags live in arms.conf.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
# shellcheck source=arms.conf
source "$here/arms.conf"

[[ $# -ge 3 && $# -le 4 ]] || { echo "usage: repack-snap.sh <arm> <tree> <out-image> [pcluster]" >&2; exit 2; }
arm=$1 tree=$2 img=$3 p=${4:-}
[[ -n ${ARM_KIND[$arm]:-} ]] || { echo "repack-snap: unknown arm $arm" >&2; exit 2; }
[[ -d $tree ]] || { echo "repack-snap: no tree $tree" >&2; exit 2; }
# Arms that exist for one payload set only (AH: set (c), Step 6 amendment 1).
if [[ -n ${ARM_SETS[$arm]:-} && ${PAYLOAD_SET:-b} != "${ARM_SETS[$arm]}" ]]; then
	echo "repack-snap: $arm is a set (${ARM_SETS[$arm]}) arm; PAYLOAD_SET must be ${ARM_SETS[$arm]}" >&2
	exit 2
fi
kind=${ARM_KIND[$arm]}
[[ $kind != shipped ]] || { echo "repack-snap: A0 is the shipped .snap, not a build" >&2; exit 2; }
if [[ $arm == A9 || $arm == A10 ]]; then
	[[ -n $p ]] || { echo "repack-snap: $arm needs a pcluster size" >&2; exit 2; }
fi
if [[ -n ${ARM_TOOL[$arm]:-} ]]; then
	[[ -x ${ARM_TOOL[$arm]} ]] || {
		echo "repack-snap: $arm needs ${ARM_TOOL[$arm]} (guest/build-hintfix-mkfs.sh)" >&2
		exit 2
	}
fi

mkdir -p "$(dirname "$img")"
rm -f "$img"
hints=${ARM_HINTS[$arm]:-}
export IMG=$img P=$p EROFS_REPRO
export HINTS=$here/hints/${hints:-mixed.hints}
export TOOL=${ARM_TOOL[$arm]:-/usr/bin/mkfs.erofs}

rendered=${ARM_TEMPLATE[$arm]}
rendered=${rendered//\$IMG/$img}
rendered=${rendered//\$P/$p}
rendered=${rendered//\$HINTS/$HINTS}
rendered=${rendered//\$TOOL/$TOOL}
rendered=${rendered//\$EROFS_REPRO/$EROFS_REPRO}
printf 'cd %q && %s\n' "$tree" "$rendered" > "$img.cmd"

start=$(date +%s%N)
if ! ( cd "$tree" && bash -c "${ARM_TEMPLATE[$arm]}" ) >"$img.build.log" 2>&1; then
	echo "repack-snap: $arm build failed, see $img.build.log" >&2
	tail -20 "$img.build.log" >&2
	exit 1
fi
end=$(date +%s%N)
awk -v s="$start" -v e="$end" 'BEGIN{printf "%.3f\n", (e-s)/1000000000}'
