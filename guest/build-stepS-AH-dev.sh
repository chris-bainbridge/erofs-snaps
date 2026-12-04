#!/bin/bash
# Build the amendment-1b AH image for one set-(c) payload as guest root.
# RAM disk: /mnt/data; NVMe archive and source payloads: /mnt/nvme.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
source "$here/../arms.conf"

[[ $EUID -eq 0 ]] || { echo "must run as root" >&2; exit 2; }
payload=${1:?usage: build-stepS-AH-dev.sh <payload>}
PAYLOAD_DIR=${PAYLOAD_DIR:-/mnt/nvme/payloads}
WORK=${WORK:-/mnt/data/work}
NVME=${NVME:-/mnt/nvme}
LOG=${LOG:-$NVME/stepS/ah-dev-logs/$payload}
ROWS=${ROWS:-$NVME/stepS/ah-dev-rows}
export PAYLOAD_SET=c

dev=/usr/local/erofs-dev/bin
mkfs=${ARM_TOOL[AH]}
[[ -x $mkfs && -x $dev/fsck.erofs && -x $dev/dump.erofs ]] || {
	echo "development erofs-utils tools are not installed" >&2; exit 2; }
[[ -x /usr/bin/fsck.erofs ]] || {
	echo "packaged 1.9.1 fsck.erofs is unavailable" >&2; exit 2; }

mkdir -p "$ROWS" "$LOG" "$WORK/$payload/img"
snap=$(ls "$PAYLOAD_DIR/${payload}"_*.snap 2>/dev/null || true)
[[ -n $snap ]] || snap=$(ls "$PAYLOAD_DIR/${payload}.snap" 2>/dev/null || true)
[[ -n $snap ]] || { echo "no snap for $payload" >&2; exit 2; }
snap_base=$(basename "$snap")
dir=$WORK/$payload
tree=$dir/tree
imgdir=$dir/img
img=$imgdir/AH-dev.img
ref=$dir/ref.manifest
rowfile=$ROWS/$payload.tsv

cleanup() {
	rm -rf -- "$tree" "$imgdir" "$ref"
	sync
	fstrim -v /mnt/data 2>/dev/null || true
}
trap cleanup EXIT

echo "== $payload: unsquashfs $snap_base" >&2
rm -rf -- "$tree"
unsquashfs -no-progress -d "$tree" "$snap" >"$LOG/unsquashfs.log" 2>&1
python3 "$here/../manifest.py" emit "$tree" "$ref" >/dev/null

secs=$("$here/../repack-snap.sh" AH "$tree" "$img")
[[ -f $img ]] || { echo "AH build produced no image" >&2; exit 1; }
cp -f "$img.cmd" "$LOG/AH.cmd"
cp -f "$img.build.log" "$LOG/AH.build.log"

# The fidelity checker mounts with the guest kernel: this is the required
# kernel-readability check, not a userspace extraction surrogate.
if REF_MANIFEST=$ref "$here/../verify-payload.sh" "$tree" "$img" \
	>"$LOG/AH.verify.log" 2>&1; then vr=PASS; else vr=FAIL; fi

dev_fsck=ok
old_fsck=ok
"$dev/fsck.erofs" "$img" >"$LOG/AH.fsck-dev.log" 2>&1 || dev_fsck=FAIL
/usr/bin/fsck.erofs "$img" >"$LOG/AH.fsck-1.9.1.log" 2>&1 || old_fsck=FAIL
[[ $dev_fsck == ok && $old_fsck == ok ]] && fsck=ok || fsck=FAIL

"$dev/dump.erofs" -s "$img" >"$LOG/AH.dump.log" 2>&1 || {
	echo "dump.erofs -s failed for $payload" >&2; exit 1; }

bytes=$(stat -c %s "$img")
sha=$(sha256sum "$img" | cut -d' ' -f1)
rel=work-c/$payload/img/AH-dev.img
dst=$NVME/$rel
mkdir -p "$(dirname "$dst")"
cp -f "$img" "$dst"
dst_sha=$(sha256sum "$dst" | cut -d' ' -f1)
[[ $dst_sha == "$sha" ]] || {
	echo "archive sha256 mismatch: $sha -> $dst_sha" >&2; exit 1; }

tool_version=$("$mkfs" -V 2>&1 | tr '\n' ' ' | sed 's/[[:space:]]*$//')
printf 'AH\t%s\t%s\t%s\t%s\t%s\t%s\t%s\tram\t%s\n' \
	"$payload" "$bytes" "$sha" "$vr" "$fsck" "$secs" \
	"$tool_version" "$rel" | tee "$rowfile"
echo "fsck dev=$dev_fsck 1.9.1=$old_fsck; archive sha256=$dst_sha" >&2
