#!/bin/bash
# build-one.sh <payload> <arm> <pcluster> -- build, verify and fsck one
# A9/A10 sweep image; write one TSV row to <work>/<payload>/log/<tag>.row.
# Runs as root in the guest.  Designed to be safe to run concurrently
# (distinct output paths per job).
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
# shellcheck source=../arms.conf
source "$here/../arms.conf"

payload=$1 arm=$2 p=$3
PAYLOAD_DIR=${PAYLOAD_DIR:-/mnt/data/payloads}
WORK=${WORK:-/mnt/data/work}
snap=$(ls "$PAYLOAD_DIR/${payload}"_*.snap)
dir=$WORK/$payload
tree=$dir/tree
ref=$dir/ref.manifest
mkdir -p "$dir/img" "$dir/log"
[[ -d $tree ]] || { echo "build-one: no tree $tree" >&2; exit 1; }
[[ -f $ref ]] || python3 "$here/../manifest.py" emit "$tree" "$ref" >/dev/null

tag=${arm}_P${p}
img=$dir/img/$tag.img
secs=$( "$here/../repack-snap.sh" "$arm" "$tree" "$img" "$p" )

dmesg -c >/dev/null 2>&1 || true
if REF_MANIFEST=$ref "$here/../verify-payload.sh" "$tree" "$img" \
	>"$dir/log/$tag.verify.log" 2>&1; then vr=PASS; else vr=FAIL; fi
dmesg -c >"$dir/log/$tag.dmesg" 2>&1 || true
fsck=ok
fsck.erofs "$img" >"$dir/log/$tag.fsck.log" 2>&1 || fsck=FAIL
bytes=$(stat -c %s "$img")
a0_bytes=$(stat -c %s "$snap")
pct=$(awk -v b="$bytes" -v a="$a0_bytes" 'BEGIN{printf "%.2f", 100*b/a}')
printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' \
	"$payload" "$arm" "$(case $arm in
	A9) echo "zstd,15,C=$p,fragments,dedupe,ztailpacking" ;;
	A10) echo "lzma,6,C=$p,fragments,dedupe,ztailpacking" ;;
	esac)" "$bytes" "$pct" "$secs" "$vr" "$fsck" \
	>"$dir/log/$tag.row.tmp"
mv "$dir/log/$tag.row.tmp" "$dir/log/$tag.row"
