#!/bin/bash
# build-arms.sh <arms|sweep> -- run in the guest as root.
#
#   arms  : build/verify every arm listed in $ARMS (default: all except
#           A9/A10, which depend on the pcluster sweep) for every payload
#           in $PAYLOADS, plus A0 (shipped, verify-only).
#   sweep : build/verify A9 and A10 for every P in $P_SWEEP.
#   frozen: build/verify A9 and A10 at the frozen pclusters (P_A9/P_A10
#           in arms.conf), i.e. the exact images the Step 6 matrix uses.
#
# Emits one TSV row per image on stdout:
#   payload arm params bytes pct_vs_A0 build_seconds verify fsck
#
# Trees are produced once with "unsquashfs -d <tree> <shipped.snap>" (as
# root, so ownership/xattrs/mtimes are restored) and every arm is built
# from that same tree.  Images live on the ext4 data disk.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
# shellcheck source=../arms.conf
source "$here/../arms.conf"
export PAYLOAD_SET=b

mode=${1:?usage: build-arms.sh <arms|sweep|frozen>}
PAYLOAD_DIR=${PAYLOAD_DIR:-/mnt/data/payloads}
WORK=${WORK:-/mnt/data/work}
PAYLOADS=${PAYLOADS:-"firefox gnome-core26 gtk-common-themes mesa-2604"}
case $mode in
arms) ARMS=${ARMS:-"A1 A1b A2 A3 A4 A5 A6 A7 A8"} ;;
sweep) ARMS=${ARMS:-"A9 A10"} ;;
frozen) ARMS=${ARMS:-"A9 A10"} ;;
*) echo "unknown mode $mode" >&2; exit 2 ;;
esac

# pclusters to build for a pcluster-parameterised arm (A9/A10): the whole
# sweep, the frozen single value, or none (not a pcluster arm).
arm_ps() {
	case $mode in
	sweep) echo "$P_SWEEP" ;;
	frozen) if [[ $1 == A9 ]]; then echo "$P_A9"; else echo "$P_A10"; fi ;;
	*) echo "" ;;
	esac
}

printf 'payload\tarm\tparams\tbytes\tpct_vs_A0\tbuild_seconds\tverify\tfsck\n'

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
	esac
}

for name in $PAYLOADS; do
	snap=$(ls "$PAYLOAD_DIR/${name}"_*.snap)
	base=$(basename "$snap" .snap)
	dir=$WORK/$name
	tree=$dir/tree
	mkdir -p "$dir/img" "$dir/log"
	if [[ ! -d $tree ]]; then
		echo "unsquashing $base ..." >&2
		unsquashfs -no-progress -d "$tree" "$snap" >"$dir/log/unsquashfs.log" 2>&1
	fi
	ref=$dir/ref.manifest
	[[ -f $ref ]] || python3 "$here/../manifest.py" emit "$tree" "$ref" >/dev/null

	a0_bytes=$(stat -c %s "$snap")
	printf 'A0 build/verify: %s (%s bytes)\n' "$base" "$a0_bytes" >&2
	dmesg -c >/dev/null 2>&1 || true
	if REF_MANIFEST=$ref "$here/../verify-payload.sh" "$tree" "$snap" \
		>"$dir/log/A0.verify.log" 2>&1; then
		vr=PASS
	else
		vr=FAIL
	fi
	dmesg -c >"$dir/log/A0.dmesg" 2>&1 || true
	printf '%s\tA0\tshipped\t%s\t100.00\t0.000\t%s\t-\n' \
		"$name" "$a0_bytes" "$vr"

	plist=""
	for arm in $ARMS; do
		if [[ $arm == A9 || $arm == A10 ]]; then
			plist=$(arm_ps "$arm")
			for p in $plist; do
				img=$dir/img/${arm}_P${p}.img
				secs=$( "$here/../repack-snap.sh" "$arm" "$tree" "$img" "$p" )
				tag=${arm}_P${p}
				dmesg -c >/dev/null 2>&1 || true
				if REF_MANIFEST=$ref "$here/../verify-payload.sh" "$tree" "$img" \
					>"$dir/log/$tag.verify.log" 2>&1; then vr=PASS; else vr=FAIL; fi
				dmesg -c >"$dir/log/$tag.dmesg" 2>&1 || true
				fsck=ok
				fsck.erofs "$img" >"$dir/log/$tag.fsck.log" 2>&1 || fsck=FAIL
				bytes=$(stat -c %s "$img")
				pct=$(awk -v b="$bytes" -v a="$a0_bytes" 'BEGIN{printf "%.2f", 100*b/a}')
				printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' \
					"$name" "$arm" "$(params_of "$arm" "$p")" "$bytes" "$pct" "$secs" "$vr" "$fsck"
			done
			continue
		fi
		img=$dir/img/$arm.img
		secs=$( "$here/../repack-snap.sh" "$arm" "$tree" "$img" )
		dmesg -c >/dev/null 2>&1 || true
		if REF_MANIFEST=$ref "$here/../verify-payload.sh" "$tree" "$img" \
			>"$dir/log/$arm.verify.log" 2>&1; then vr=PASS; else vr=FAIL; fi
		dmesg -c >"$dir/log/$arm.dmesg" 2>&1 || true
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
			"$name" "$arm" "$(params_of "$arm" "")" "$bytes" "$pct" "$secs" "$vr" "$fsck"
	done
done
