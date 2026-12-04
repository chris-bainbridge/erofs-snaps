#!/bin/bash
# build-ref-nvme.sh <payload> <arm>... -- Step 7 build-time reference.
#
# Runs as root in the bench guest with the NVMe data disk only (cache=none,
# no ramdisk), builds the named arms from one unpacked tree on the NVMe disk
# and prints one TSV row per image:
#
#   arm payload bytes sha256 verify fsck build_seconds storage path
#
# `storage` is nvme and the image is deleted after the row: the point is the
# build time comparison with the RAM-resident builds and the sha256 equality
# of the resulting images, not another archive.  B.2 builds firefox A9 and
# gtk-common-themes A9+AH this way.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
# shellcheck source=../arms.conf
source "$here/../arms.conf"
export PAYLOAD_SET=c

payload=${1:?usage: build-ref-nvme.sh <payload> <arm>...}
shift
ARMS=${*:-A9}
PAYLOAD_DIR=${PAYLOAD_DIR:-/mnt/nvme/payloads}
WORK=${WORK:-/mnt/nvme/work-ref}
NVME=${NVME:-/mnt/nvme}
LOG=$NVME/stepS/logs/ref-$payload
mkdir -p "$LOG" "$WORK/$payload"

snap=$(ls "$PAYLOAD_DIR/${payload}"_*.snap 2>/dev/null || true)
[[ -n $snap ]] || snap=$(ls "$PAYLOAD_DIR/${payload}.snap" 2>/dev/null || true)
[[ -n $snap ]] || { echo "build-ref-nvme: no snap for $payload" >&2; exit 2; }

tree=$WORK/$payload/tree
imgdir=$WORK/$payload/img
ref=$WORK/$payload/ref.manifest
echo "== ref $payload: unsquashfs $(basename "$snap") on NVMe" >&2
rm -rf "$tree"
unsquashfs -no-progress -d "$tree" "$snap" >"$LOG/unsquashfs.log" 2>&1
python3 "$here/../manifest.py" emit "$tree" "$ref" >/dev/null

for arm in $ARMS; do
	p=""
	[[ $arm == A9 ]] && p=$P_A9
	img=$imgdir/$arm.img
	mkdir -p "$imgdir"
	secs=$("$here/../repack-snap.sh" "$arm" "$tree" "$img" "$p")
	cp -f "$img.cmd" "$LOG/$arm.cmd" 2>/dev/null || true
	cp -f "$img.build.log" "$LOG/$arm.build.log" 2>/dev/null || true
	if REF_MANIFEST=$ref "$here/../verify-payload.sh" "$tree" "$img" \
		>"$LOG/$arm.verify.log" 2>&1; then vr=PASS; else vr=FAIL; fi
	case ${ARM_KIND[$arm]} in
	erofs)
		fsck=ok
		fsck.erofs "$img" >"$LOG/$arm.fsck.log" 2>&1 || fsck=FAIL
		;;
	squashfs)
		fsck=n/a
		unsquashfs -s "$img" >"$LOG/$arm.sb.log" 2>&1 || fsck=FAIL
		;;
	esac
	printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\tnvme\t%s\n' \
		"$arm" "$payload" "$(stat -c %s "$img")" \
		"$(sha256sum "$img" | cut -d' ' -f1)" "$vr" "$fsck" "$secs" \
		"$WORK/$payload/img/$arm.img"
	rm -f "$img"
done
rm -rf "$tree" "$imgdir" "$ref"
