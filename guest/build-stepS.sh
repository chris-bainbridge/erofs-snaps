#!/bin/bash
# build-stepS.sh <payload> -- run as root in the prepared bench guest with
# TWO data disks attached:
#
#   /dev/vdb  RAM-resident ext4 (cache=writeback), mounted at /mnt/data
#             -> unpacked tree + images (deleted after the payload)
#   /dev/vdc  NVMe data disk, mounted at /mnt/nvme (source of truth)
#             -> payload snaps, archived images, rows and logs
#
# One payload at a time: unsquashfs the shipped snap into a tree on the
# ramdisk, build A0 (shipped copy) + A1 + A6 + A9(P from arms.conf) + AH,
# verify every image against that tree with verify-payload.sh, fsck the EROFS
# images, archive each verified image to the NVMe disk and re-verify its
# sha256 there, then delete the tree and images and trim the ramdisk.
#
# Set-c images are archived under work-c/<payload>/img/ (the NVMe `work/`
# tree holds the set (b) Step 6 images, which a session P still needs), and
# results/stepS/images.tsv records that path.
#
# TSV row per image on stdout and in /mnt/nvme/stepS/rows/<payload>.tsv:
#   arm payload bytes sha256 verify fsck build_seconds storage path
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
# shellcheck source=../arms.conf
source "$here/../arms.conf"

payload=${1:?usage: build-stepS.sh <payload>}
PAYLOAD_DIR=${PAYLOAD_DIR:-/mnt/nvme/payloads}
WORK=${WORK:-/mnt/data/work}
NVME=${NVME:-/mnt/nvme}
ARCHIVE_REL=${ARCHIVE_REL:-work-c}
ROWS=${ROWS:-$NVME/stepS/rows}
LOG=${LOG:-$NVME/stepS/logs/$payload}
ARMS=${ARMS:-"A1 A6 A9 AH"}
export PAYLOAD_SET=c

mkdir -p "$ROWS" "$LOG" "$WORK/$payload/img"
snap=$(ls "$PAYLOAD_DIR/${payload}"_*.snap 2>/dev/null || true)
[[ -n $snap ]] || snap=$(ls "$PAYLOAD_DIR/${payload}.snap" 2>/dev/null || true)
[[ -n $snap ]] || { echo "build-stepS: no snap for $payload" >&2; exit 2; }
snap_base=$(basename "$snap")

dir=$WORK/$payload
tree=$dir/tree
imgdir=$dir/img
ref=$dir/ref.manifest

echo "== $payload: unsquashfs $snap_base" >&2
rm -rf "$tree"
unsquashfs -no-progress -d "$tree" "$snap" >"$LOG/unsquashfs.log" 2>&1
python3 "$here/../manifest.py" emit "$tree" "$ref" >/dev/null

rowfile=$ROWS/$payload.tsv
: >"$rowfile"
row() { # arm bytes sha verify fsck secs path
	printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' \
		"$1" "$payload" "$2" "$3" "$4" "$5" "$6" ram "$7" | tee -a "$rowfile"
}

# ---- A0: the shipped snap itself (a copy on the ramdisk for verification)
a0=$imgdir/A0.img
cp --sparse=always "$snap" "$a0"
if REF_MANIFEST=$ref "$here/../verify-payload.sh" "$tree" "$a0" \
	>"$LOG/A0.verify.log" 2>&1; then vr=PASS; else vr=FAIL; fi
a0_sha=$(sha256sum "$a0" | cut -d' ' -f1)
row A0 "$(stat -c %s "$a0")" "$a0_sha" "$vr" n/a 0.000 \
	"payloads/$snap_base"
rm -f "$a0"

# ---- A1 A6 A9 AH, from the identical tree
for arm in $ARMS; do
	p=""
	[[ $arm == A9 ]] && p=$P_A9
	img=$imgdir/$arm.img
	secs=$("$here/../repack-snap.sh" "$arm" "$tree" "$img" "$p")
	[[ -f $img ]] || { echo "$arm: build produced no image" >&2; exit 1; }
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
	bytes=$(stat -c %s "$img")
	sha=$(sha256sum "$img" | cut -d' ' -f1)
	rel=$ARCHIVE_REL/$payload/img/$arm.img
	dst=$NVME/$rel
	mkdir -p "$(dirname "$dst")"
	cp -f "$img" "$dst"
	dst_sha=$(sha256sum "$dst" | cut -d' ' -f1)
	[[ $dst_sha == "$sha" ]] || {
		echo "$arm: archive sha256 mismatch ($sha -> $dst_sha)" >&2
		exit 1; }
	row "$arm" "$bytes" "$sha" "$vr" "$fsck" "$secs" "$rel"
	rm -f "$img"
done

# ---- cleanup: the ramdisk keeps nothing between payloads
rm -rf "$tree" "$imgdir" "$ref"
sync
fstrim -v /mnt/data 2>/dev/null || true
echo "== $payload done: $(wc -l <"$rowfile") rows" >&2
