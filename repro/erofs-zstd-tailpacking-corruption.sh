#!/bin/bash
# Minimal reproducer: erofs-utils (-zzstd,19 -C262144 -Efragments,ztailpacking)
# writes a tail-packed file whose inline tail is stored UNCOMPRESSED while the
# EOF lcluster's head is a compressed (zstd) extent.  EROFS can only decode the
# inline tail with the head's algorithm, so readers return wrong bytes for the
# file that lives in that tail.
#
# Tree: two files.  "a-part" is 12288 bytes of deterministic text; it becomes
# the compressed bulk of the packed (fragment) inode.  "zzz-last" is 155 bytes
# of deterministic high-entropy data; it ends up in the packed inode's EOF
# lcluster, after the compressed part, where mkfs inlines it verbatim (no
# compression gain on 155 incompressible bytes).
#
# Usage:  repro/erofs-zstd-tailpacking-corruption.sh [workdir]
#   env:  MKFS / FSCK / DUMP   tool paths (default: from PATH)
#         LEVEL               zstd level          (default 19)
#         PCLUSTERSIZE        -C                  (default 262144)
#         EXTRA               extra mkfs options; use EXTRA=-Efragments to drop
#                             ztailpacking, or EXTRA=-zzstd,9 to change level
#         WORKERS             mkfs workers        (default 1)
#
# Exit status: 0 = corrupt file reproduced (bug present), 1 = image correct.
# Reported for erofs-utils 90824c9 (1.9.4) and dev bf89f139 on 2026-12-02.
set -u

mkfs=${MKFS:-mkfs.erofs}
fsck=${FSCK:-fsck.erofs}
dump=${DUMP:-dump.erofs}
level=${LEVEL:-19}
csize=${PCLUSTERSIZE:-262144}
extra=${EXTRA:--Efragments,ztailpacking}
workers=${WORKERS:-1}

dir=${1:-}
if [[ -z ${dir} ]]; then
	dir=$(mktemp -d "${TMPDIR:-/tmp}/erofs-tail.XXXXXX")
	trap 'rm -rf "${dir}"' EXIT
fi
mkdir -p "${dir}/tree" "${dir}/out"

python3 - "${dir}/tree" <<'PY'
import os, random, sys
tree = sys.argv[1]
r = random.Random(1)
alpha = "abcdefghijklm nopqrstuvwxyz      \n:.-[]()0123456789"
bulk = "".join(r.choice(alpha) for _ in range(12288)).encode()
r = random.Random(1001)
tail = bytes(r.randrange(256) for _ in range(155))
for name, data in (("a-part", bulk), ("zzz-last", tail)):
    p = os.path.join(tree, name)
    with open(p, "wb") as f:
        f.write(data)
    os.utime(p, (1700000000, 1700000000))
PY

img=${dir}/out/repro.img
# shellcheck disable=SC2086
"${mkfs}" "-zzstd,${level}" "-C${csize}" ${extra} --workers="${workers}" "${img}" \
	"${dir}/tree" || { echo "mkfs failed" >&2; exit 2; }

ext=${dir}/out/ext
rm -rf "${ext}"
"${fsck}" "--extract=${ext}" --path=/ "${img}" >/dev/null 2>&1
rc=$?

bad=0
for f in "${dir}"/tree/*; do
	name=$(basename "${f}")
	want=$(sha256sum < "${f}" | cut -d' ' -f1)
	[[ -f ${ext}/${name} ]] && got=$(sha256sum < "${ext}/${name}" | cut -d' ' -f1) || got=MISSING
	printf '%-10s %8s B  %s %s\n' "${name}" "$(stat -c%s "${f}")" \
		"${want:0:16}" "${got:0:16}"
	[[ ${want} == "${got}" ]] || bad=$((bad + 1))
done

echo "image:     ${img} ($(stat -c%s "${img}") B), fsck exit ${rc}"
if [[ -n ${dump} ]] && command -v "${dump}" >/dev/null; then
	nid=$(python3 -c '
import sys
d = open(sys.argv[1], "rb").read(2048)
print(int.from_bytes(d[1120:1128], "little"))' "${img}")
	echo "packed inode ${nid} extents (a non-block-aligned last physical"
	echo "offset with plen == the raw byte count is the uncompressed tail):"
	"${dump}" -e "--nid=${nid}" "${img}" 2>/dev/null | tail -4
fi

if [[ ${bad} -ne 0 ]]; then
	echo "RESULT: CORRUPT (${bad} file(s) differ) -- bug reproduced"
	exit 0
fi
echo "RESULT: OK (all files match)"
exit 1
