#!/bin/bash
# Build and fully gate one AH payload using erofs-utils 90824c9.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
source "$here/../arms.conf"
payload=${1:?usage: build-stepS-AH-fixed.sh PAYLOAD [alone|parallel]}
mode=${2:-parallel}
[[ $mode == alone || $mode == parallel ]] || exit 2
PAYLOAD_DIR=${PAYLOAD_DIR:-/mnt/nvme/payloads}
WORK=${WORK:-/mnt/data/ah-fixed}
NVME=${NVME:-/mnt/nvme}
LOG=${LOG:-$NVME/stepS/ah-fixed/logs/$payload-$mode}
ROWS=${ROWS:-$NVME/stepS/ah-fixed/rows}
TOOL_DIR=/usr/local/erofs-fix/bin
export PAYLOAD_SET=c

[[ -x ${ARM_TOOL[AH]} && -x $TOOL_DIR/fsck.erofs && -x $TOOL_DIR/dump.erofs ]] || {
	echo "fixed erofs-utils tools are missing" >&2; exit 2; }
snap=$(find "$PAYLOAD_DIR" -maxdepth 1 -type f \
	-name "${payload}_*.snap" -print -quit)
[[ -n $snap ]] || snap=$(find "$PAYLOAD_DIR" -maxdepth 1 -type f \
	-name "${payload}.snap" -print -quit)
[[ -n $snap ]] || { echo "no payload snap: $payload" >&2; exit 2; }

mkdir -p "$ROWS" "$LOG"
dir=$WORK/$payload-$mode
tree=$dir/tree ref=$dir/reference.manifest img=$dir/AH.img
extract=$dir/extracted mnt=$dir/mnt
mkdir -p "$dir" "$mnt"
cleanup() {
	umount "$mnt" 2>/dev/null || true
	rm -rf -- "$dir"
	sync
	fstrim -v /mnt/data 2>/dev/null || true
}
trap cleanup EXIT
rm -rf -- "$tree" "$extract" "$img"
unsquashfs -no-progress -d "$tree" "$snap" >"$LOG/unsquashfs.log" 2>&1
python3 "$here/../manifest.py" emit "$tree" "$ref" >"$LOG/reference.log"
secs=$("$here/../repack-snap.sh" AH "$tree" "$img")

# Kernel mount + full per-file SHA-256 and metadata fidelity.
if REF_MANIFEST=$ref "$here/../verify-payload.sh" "$tree" "$img" \
	>"$LOG/mount-fidelity.log" 2>&1; then mounted=PASS; else mounted=FAIL; fi
[[ $mounted == PASS ]] || { echo "$payload: mounted fidelity failed" >&2; exit 1; }

"$TOOL_DIR/fsck.erofs" "$img" >"$LOG/fsck.log" 2>&1
"$TOOL_DIR/fsck.erofs" --extract="$extract" --path=/ "$img" \
	>"$LOG/extract.log" 2>&1
python3 "$here/../manifest.py" emit "$extract" "$dir/extracted.manifest" \
	>"$LOG/extract-manifest.log"
python3 - "$tree" "$extract" <<'PY' >"$LOG/extract-sha256.log"
import hashlib
import os
import stat
import sys


def files(root):
    out = {}
    for base, _dirs, names in os.walk(root, followlinks=False):
        for name in names:
            path = os.path.join(base, name)
            if not stat.S_ISREG(os.lstat(path).st_mode):
                continue
            rel = os.path.relpath(path, root)
            digest = hashlib.sha256()
            with open(path, "rb") as fh:
                for block in iter(lambda: fh.read(1 << 20), b""):
                    digest.update(block)
            out[rel] = digest.hexdigest()
    return out


ref, got = files(sys.argv[1]), files(sys.argv[2])
missing = sorted(ref.keys() - got.keys())
extra = sorted(got.keys() - ref.keys())
changed = sorted(p for p in ref.keys() & got.keys() if ref[p] != got[p])
if missing or extra or changed:
    print(f"FAIL: missing={len(missing)} extra={len(extra)} sha256_changed={len(changed)}")
    for kind, paths in (("missing", missing), ("extra", extra),
                        ("changed", changed)):
        for path in paths[:20]:
            print(f"{kind}\t{path}")
    raise SystemExit(1)
print(f"PASS: {len(ref)} regular-file paths have identical SHA-256")
PY
"$TOOL_DIR/dump.erofs" -s "$img" >"$LOG/dump-summary.txt" 2>&1

sha=$(sha256sum "$img" | awk '{print $1}')
bytes=$(stat -c %s "$img")
if [[ $mode == parallel ]]; then
	# Preserve the original 1.9.1 AH.img bytes referenced by
	# images-AH191-failed.tsv; new fixed outputs have their own archive name.
	rel=work-c/$payload/img/AH-fixed.img
	dst=$NVME/$rel
	mkdir -p "$(dirname "$dst")"
	cp -f "$img" "$dst"
	dst_sha=$(sha256sum "$dst" | awk '{print $1}')
	[[ $dst_sha == "$sha" ]] || { echo "archive sha mismatch $payload" >&2; exit 1; }
else
	rel=stepS/ah-fixed/identity/$payload-alone.img
	dst=$NVME/$rel
	mkdir -p "$(dirname "$dst")"
	cp -f "$img" "$dst"
	[[ $(sha256sum "$dst" | awk '{print $1}') == "$sha" ]] || exit 1
fi
tool_version='erofs-utils 90824c9'
printf 'AH\t%s\t%s\t%s\tPASS\tok\t%s\t%s\tram\t%s\n' \
	"$payload" "$bytes" "$sha" "$secs" "$tool_version" "$rel" \
	| tee "$ROWS/$payload-$mode.tsv"
echo "required_kernel=$(grep -iE 'minimum.*kernel|required.*kernel|kernel.*(6\.|5\.)' \
	"$LOG/dump-summary.txt" | head -1 || true)" >"$LOG/required-kernel.txt"
