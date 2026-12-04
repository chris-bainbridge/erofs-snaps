#!/bin/bash
# verify-seed.sh <image> <input-snaps-dir> [<input-snaps-dir> ...]
#
# Audit the seed partition of a built variant image:
#   - every seeded blob is byte-identical (sha256) to one of the variant's
#     own converted input blobs;
#   - every blob's container format is detected from its first bytes and
#     reported (squashfs/erofs), so "which snaps are EROFS" is read from
#     the image, not assumed;
#   - sizes are summed per format and with / without pc-kernel;
#   - options.yaml is printed so the caller can see that every snap is
#     recorded as unasserted (no assertion hash can contradict the blob).
#
# The 26.04 seed format has no seed.yaml with per-snap size/sha3-384
# entries (checked on the V0 image: systems/<date>/ carries only
# options.yaml, assertions/, model and the blobs; snapd re-reads each blob
# at seed time), so the equality proof is sha256 blob-to-input plus the
# format read out of the image.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
# shellcheck source=common.sh
source "${here}/common.sh"

[[ $# -ge 2 ]] || { echo "usage: verify-seed.sh <image> <input-snaps-dir>..." >&2; exit 2; }
image=$1; shift
[[ -f ${image} ]] || die "no image ${image}"
work=${C2_SCRATCH}/work/verify-seed
rm -rf "${work}"
mkdir -p "${work}/blobs"

start=$(sgdisk -p "${image}" 2>&1 | awk '$7 == "ubuntu-seed" {print $2}')
[[ -n ${start} ]] || die "cannot find the ubuntu-seed partition in ${image}"
offset=$(( start * 512 ))

# Shared snaps (only when ubuntu-image de-duplicates blobs used by more than
# one system; an all-local seed puts everything in the system directory).
if mdir -b -i "${image}@@${offset}" ::/snaps 2>/dev/null | grep -q '\.snap$'; then
	mcopy -n -i "${image}@@${offset}" -s ::/snaps/*.snap "${work}/blobs/"
fi
# per-system snaps: mcopy one directory at a time (mtools has no recursive
# wildcard across directory levels).
sysdir=$(mdir -b -i "${image}@@${offset}" ::/systems | head -1 | awk -F/ '{print $(NF-1)}')
[[ -n ${sysdir} ]] || die "no system directory in the seed"
mcopy -n -i "${image}@@${offset}" -s "::/systems/${sysdir}/snaps/"*.snap "${work}/blobs/"
mcopy -n -i "${image}@@${offset}" "::/systems/${sysdir}/options.yaml" "${work}/options.yaml"

printf 'name\tsize_bytes\tformat\tsha256\tmatches_input\n'
python3 - "$work/blobs" "$@" <<'EOF'
import hashlib, os, sys

blobs, inputs = sys.argv[1], sys.argv[2:]
index = {}
for d in inputs:
    for e in os.listdir(d):
        if e.endswith(".snap"):
            p = os.path.join(d, e)
            index[hashlib.sha256(open(p, "rb").read()).hexdigest()] = p

rows, bad = [], 0
for e in sorted(os.listdir(blobs)):
    if not e.endswith(".snap"):
        continue
    p = os.path.join(blobs, e)
    data = open(p, "rb").read()
    digest = hashlib.sha256(data).hexdigest()
    if data[1024:1028] == b"\xe2\xe1\xf5\xe0":
        fmt = "erofs"
    elif data[:4] == b"hsqs":
        fmt = "squashfs"
    else:
        fmt = "unknown"
    name = e.rsplit("_", 1)[0] if "_" in e else e[:-5]
    match = "yes" if digest in index else "NO"
    if match != "yes":
        bad += 1
    rows.append((name, len(data), fmt, digest, match))
    print("%s\t%d\t%s\t%s\t%s" % (name, len(data), fmt, digest, match))

total = sum(r[1] for r in rows)
nokernel = sum(r[1] for r in rows if r[0] != "pc-kernel")
for fmt in ("squashfs", "erofs", "unknown"):
    sel = [r for r in rows if r[2] == fmt]
    print("# %-8s %2d blobs %14d B" % (fmt, len(sel), sum(r[1] for r in sel)), file=sys.stderr)
    for r in sel:
        print("#   %s %d" % (r[0], r[1]), file=sys.stderr)
print("# total %d B; without pc-kernel %d B" % (total, nokernel), file=sys.stderr)
if bad:
    print("ERROR: %d seeded blobs do not match any converted input" % bad, file=sys.stderr)
    sys.exit(1)
EOF

echo "# options.yaml" >&2
sed 's/^/#   /' "${work}/options.yaml" >&2
rm -rf "${work}/blobs"
