#!/bin/bash
# unassert-seed.sh <master.img>
#
# Make the seed of a built UC Desktop image hold *local* snaps only, exactly
# like the C.1 V0 baseline (V0's seed has an empty assertions/extra-snaps and
# every seed snap listed as "unasserted").  ubuntu-image resolves a locally
# passed --snap against the store when the blob matches a published revision:
# accountsservice, geoclue and gnome-desktop-runtime are published now, so a
# build performed today writes them (and their snap-declaration/snap-revision
# assertions) as *store* snaps with real revisions, while the C.1 V0 image
# (built before they were published) has them as x1 local snaps.
#
# That difference is not cosmetic: an asserted store snap is checked against
# the built-in base declaration at install time, which has
# "polkit: allow-installation: false", and the fetched accountsservice
# declaration carries no plug rules, so seeding is denied and the image can
# never finish seeding.  With the blob seeded as a local snap snapd only
# checks the slot rules (the --dangerous path), which is what V0 does.
#
# The rewrite is idempotent: a seed that already lists only unasserted snaps
# is left unchanged.
set -euo pipefail

[[ $# -eq 1 ]] || { echo "usage: unassert-seed.sh <master.img>" >&2; exit 2; }
img=$1
[[ -f ${img} ]] || { echo "no image ${img}" >&2; exit 2; }

work=$(mktemp -d "${TMPDIR:-/tmp}/unassert.XXXXXX")
trap 'rm -rf "${work}"' EXIT

seed_line=$(sfdisk -d "${img}" | grep 'name="ubuntu-seed"') || true
[[ -n ${seed_line} ]] || { echo "no ubuntu-seed partition in ${img}" >&2; exit 2; }
start=$(sed -n 's/.*start= *\([0-9]*\).*/\1/p' <<<"${seed_line}")
size=$(sed -n 's/.*size= *\([0-9]*\).*/\1/p' <<<"${seed_line}")
[[ -n ${start:-} && -n ${size:-} ]] || { echo "cannot find ubuntu-seed" >&2; exit 2; }

dd if="${img}" of="${work}/seed.img" bs=1M skip=$((start / 2048)) \
	count=$((size / 2048)) status=none

label=$(mdir -/ -i "${work}/seed.img" ::/systems 2>/dev/null |
	awk '/<DIR>/ && $1 ~ /^[0-9]+$/ { print $1 }' | head -1)
[[ -n ${label} ]] || { echo "no seed system label" >&2; exit 2; }
base=::/systems/${label}

mcopy -n -i "${work}/seed.img" "${base}/options.yaml" "${work}/options.yaml"
mcopy -n -i "${work}/seed.img" "${base}/assertions/extra-snaps" "${work}/extra-snaps" 2>/dev/null || : >"${work}/extra-snaps"
mdir -i "${work}/seed.img" "${base}/snaps" 2>/dev/null |
	awk 'NF == 6 { print $NF }' >"${work}/snapfiles"

python3 - "${work}/options.yaml" "${work}/snapfiles" "${work}/options.new" <<'PY'
import sys, re

opts, listf, out = sys.argv[1:4]
files = [l.strip() for l in open(listf) if l.strip()]
text = open(opts).read()
lines = text.splitlines()

def file_for(name):
    cand = [f for f in files if f.split("_")[0] == name]
    if len(cand) != 1:
        raise SystemExit("cannot resolve seed file for %r in %r" % (name, cand))
    return cand[0]

res = []
i = 0
changed = []
while i < len(lines):
    line = lines[i]
    res.append(line)
    m = re.match(r"^- name: (\S+)$", line)
    if not m:
        i += 1
        continue
    name = m.group(1)
    # collect the block's continuation lines
    j = i + 1
    block = []
    while j < len(lines) and lines[j].startswith("  "):
        block.append(lines[j])
        j += 1
    keys = [b.strip().split(":")[0] for b in block]
    if "id" in keys and "unasserted" not in keys:
        fn = file_for(name)
        block = ["  unasserted: %s" % fn] + \
                [b for b in block if b.strip().split(":")[0] not in ("id", "channel")]
        changed.append((name, fn))
    res.extend(block)
    i = j

open(out, "w").write("\n".join(res) + "\n")
for name, fn in changed:
    print("unasserted: %s -> %s" % (name, fn))
PY

cp "${work}/options.yaml" "${work}/options.orig"
cp "${work}/options.new" "${work}/options.yaml"

# Drop the declarations/revisions that only the store-resolved snaps needed.
# V0's seed carries a zero-length extra-snaps for the same reason.
: >"${work}/empty"
mcopy -o -i "${work}/seed.img" "${work}/empty" "${base}/assertions/extra-snaps"
# Do NOT empty assertions/snaps: it holds the snap-declarations of the model
# snaps whose blobs were NOT store-resolved, and snapd needs them at seed time
# ("cannot seed: cannot find snap-declaration for snap-id: <core26>", measured
# 2026-12-01).  Emptying it to equalise the connection set only works when the
# store can be asked for them again mid-seed, which is not guaranteed.
# Upload the snap options.
mcopy -o -i "${work}/seed.img" "${work}/options.yaml" "${base}/options.yaml"

dd if="${work}/seed.img" of="${img}" bs=1M seek=$((start / 2048)) conv=notrunc status=none
echo "seed rewritten: $(mdir -i "${work}/seed.img" "${base}/assertions" 2>/dev/null | awk '/EXTRA/ {print $2" B "}')"
