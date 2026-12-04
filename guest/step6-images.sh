#!/bin/bash
# step6-images.sh -- emit results/step6/images.tsv for the full 12-arm matrix.
#
# Runs as root in the prepared bench guest, after guest/build-arms.sh (arms)
# and guest/build-arms.sh frozen.  For every payload and arm it re-runs the
# fidelity checker against that payload's unpacked tree and the format's
# integrity check, then prints one TSV row:
#
#   arm  payload  bytes  sha256  verify  fsck
#
# A0 is the shipped .snap (never rebuilt): verify only, fsck "n/a".
# Squashfs arms: fsck column is `n/a` when `unsquashfs -s` reads the
# superblock, `FAIL` otherwise (the same convention as build-arms.sh).
# EROFS arms: `ok` when fsck.erofs is clean, `FAIL` otherwise.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
# shellcheck source=../arms.conf
source "$here/../arms.conf"

PAYLOAD_DIR=${PAYLOAD_DIR:-/mnt/data/payloads}
WORK=${WORK:-/mnt/data/work}
PAYLOADS=${PAYLOADS:-"firefox gnome-core26 gtk-common-themes mesa-2604"}
ARMS=${ARMS:-"A0 A1 A1b A2 A3 A4 A5 A6 A7 A8 A9 A10"}

# image for one arm: A0 is the shipped snap, A9/A10 carry their frozen P.
img_of() { # payload arm
	local snap
	snap=$(ls "$PAYLOAD_DIR/$1"_*.snap)
	if [[ $2 == A0 ]]; then
		echo "$snap"
	elif [[ $2 == A9 || $2 == A10 ]]; then
		local p
		if [[ $2 == A9 ]]; then p=$P_A9; else p=$P_A10; fi
		echo "$WORK/$1/img/$2_P$p.img"
	else
		echo "$WORK/$1/img/$2.img"
	fi
}

printf 'arm\tpayload\tbytes\tsha256\tverify\tfsck\n'
for arm in $ARMS; do
	for name in $PAYLOADS; do
		tree=$WORK/$name/tree
		ref=$WORK/$name/ref.manifest
		logdir=$WORK/$name/log
		[[ -d $tree ]] || { echo "step6-images: no tree $tree" >&2; exit 1; }
		[[ -f $ref ]] || python3 "$here/../manifest.py" emit "$tree" "$ref" >/dev/null
		img=$(img_of "$name" "$arm")
		[[ -f $img ]] || { echo "step6-images: missing $img" >&2; exit 1; }
		mkdir -p "$logdir/step6"
		if REF_MANIFEST=$ref "$here/../verify-payload.sh" "$tree" "$img" \
			>"$logdir/step6/${arm}.verify.log" 2>&1; then
			vr=PASS
		else
			vr=FAIL
		fi
		case ${ARM_KIND[$arm]} in
		shipped) fsck=n/a ;;
		squashfs)
			if unsquashfs -s "$img" >"$logdir/step6/${arm}.sb.log" 2>&1; then
				fsck=n/a
			else
				fsck=FAIL
			fi
			;;
		erofs)
			if fsck.erofs "$img" >"$logdir/step6/${arm}.fsck.log" 2>&1; then
				fsck=ok
			else
				fsck=FAIL
			fi
			;;
		esac
		printf '%s\t%s\t%s\t%s\t%s\t%s\n' "$arm" "$name" \
			"$(stat -c %s "$img")" "$(sha256sum "$img" | cut -d' ' -f1)" \
			"$vr" "$fsck"
	done
done
