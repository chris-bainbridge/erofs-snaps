#!/bin/bash
# build-set-c.sh <payload> [--keep] -- run in the guest as root.
#
# Builds every frozen arm (A1..A10, A9/A10 at the frozen P from arms.conf)
# for one payload of set (c) from one unpacked tree, verifies each image
# against that tree, and prints one TSV row per image:
#   payload arm params bytes pct_vs_A0 build_seconds verify fsck
#
# A0 is the shipped .snap, verified against the tree.  Trees and images are
# deleted after the row is written unless --keep is given, which keeps disk
# use bounded when several payloads are processed in parallel.
#
# dmesg is NOT cleared (parallel jobs would race); instead the kernel log is
# scanned for erofs/squashfs warnings after this payload's arms are done.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
# shellcheck source=../arms.conf
source "$here/../arms.conf"

payload=${1:?usage: build-set-c.sh <payload> [--keep]}
keep=${2:-}
PAYLOAD_DIR=${PAYLOAD_DIR:-/mnt/data/payloads}
WORK=${WORK:-/mnt/data/work}
ARMS=${ARMS:-"A1 A1b A2 A3 A4 A5 A6 A7 A8 A9 A10 AH"}
# arm AH (tiered hints) is a set (c) arm: repack-snap.sh enforces this
export PAYLOAD_SET=c

snap=$(ls "$PAYLOAD_DIR/${payload}"_*.snap 2>/dev/null || true)
[[ -n $snap ]] || snap=$(ls "$PAYLOAD_DIR/${payload}.snap" 2>/dev/null || true)
[[ -n $snap ]] || { echo "build-set-c: no snap for $payload in $PAYLOAD_DIR" >&2; exit 2; }
base=$(basename "$snap" .snap)
dir=$WORK/$payload
tree=$dir/tree
mkdir -p "$dir/img" "$dir/log"
if [[ ! -d $tree ]]; then
	echo "unsquashing $base ..." >&2
	unsquashfs -no-progress -d "$tree" "$snap" >"$dir/log/unsquashfs.log" 2>&1
fi
ref=$dir/ref.manifest
[[ -f $ref ]] || python3 "$here/../manifest.py" emit "$tree" "$ref" >/dev/null

params_of() { # arm pcluster
	case $1 in
	A1|A1b) echo "zstd,15,b=131072" ;;
	A2) echo "zstd,15,b=4096" ;;
	A3) echo "zstd,15,b=16384" ;;
	A4) echo "zstd,15,C=4096" ;;
	A5) echo "zstd,15,C=16384" ;;
	A6) echo "lz4hc,12,C=4096" ;;
	A7) echo "mixed:zstd,15+lz4hc,12,C=4096" ;;
	A8) echo "none" ;;
	A9) echo "zstd,15,C=$2,fragments,dedupe,ztailpacking" ;;
	A10) echo "lzma,6,C=$2,fragments,dedupe,ztailpacking" ;;
	AH) echo "tiered:lz4hc,12+zstd,15,C=65536,hints=tiered.hints" ;;
	esac
}

a0_bytes=$(stat -c %s "$snap")
printf 'A0 build/verify: %s (%s bytes)\n' "$base" "$a0_bytes" >&2
if REF_MANIFEST=$ref "$here/../verify-payload.sh" "$tree" "$snap" \
	>"$dir/log/A0.verify.log" 2>&1; then
	vr=PASS
else
	vr=FAIL
fi
printf '%s\tA0\tshipped\t%s\t100.00\t0.000\t%s\t-\n' \
	"$payload" "$a0_bytes" "$vr"

for arm in $ARMS; do
	p=""
	[[ $arm == A9 ]] && p=$P_A9
	[[ $arm == A10 ]] && p=$P_A10
	img=$dir/img/$arm.img
	secs=$( "$here/../repack-snap.sh" "$arm" "$tree" "$img" "$p" )
	if REF_MANIFEST=$ref "$here/../verify-payload.sh" "$tree" "$img" \
		>"$dir/log/$arm.verify.log" 2>&1; then vr=PASS; else vr=FAIL; fi
	case ${ARM_KIND[$arm]} in
	erofs)
		fsck=ok
		fsck.erofs "$img" >"$dir/log/$arm.fsck.log" 2>&1 || fsck=FAIL
		;;
	squashfs)
		fsck=n/a
		unsquashfs -s "$img" >"$dir/log/$arm.sb.log" 2>&1 || fsck=FAIL
		;;
	esac
	bytes=$(stat -c %s "$img")
	pct=$(awk -v b="$bytes" -v a="$a0_bytes" 'BEGIN{printf "%.2f", 100*b/a}')
	printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' \
		"$payload" "$arm" "$(params_of "$arm" "$p")" "$bytes" "$pct" \
		"$secs" "$vr" "$fsck"
	rm -f "$img"
done

{
	echo "# dmesg erofs/squashfs lines after payload $payload ($(date -u +%FT%TZ))"
	dmesg | grep -iE 'erofs|squashfs' || true
} >"$dir/log/dmesg-setc.txt"

if [[ $keep != --keep ]]; then
	# keep the (small) logs as evidence; drop the tree and any stray image
	rm -rf "$tree" "$dir/img"
fi
