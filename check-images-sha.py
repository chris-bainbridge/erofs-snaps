#!/usr/bin/env python3
"""check-images-sha.py -- verify on-disk images against a manifest's sha256.

Usage: check-images-sha.py <manifest.tsv> <sha256sum-output>

`manifest.tsv` is any images TSV with `arm` and `payload` columns;
`sha256sum-output` is `sha256sum <files>` run inside the guest for exactly the
manifest's images.  A row is matched to a sha256 line by the path the guest
used: the manifest's `path` column when present (set (c): work-c/...), else
the set (b) layout work/<payload>/img/<arm>.img (A0: payloads/<payload>*).
Paths are matched by suffix, so the guest's mount root does not have to be
the host's.
"""
import csv
import os
import sys


def relpath_for(row):
    arm, payload = row["arm"], row["payload"]
    path = (row.get("path") or "").strip()
    if path:
        return path
    if arm == "A0":
        return f"payloads/{payload}"          # prefix match, revision suffix
    return f"work/{payload}/img/{arm}.img"


def matches(row, path):
    """Does this sha256sum path belong to this manifest row?"""
    arm, payload = row["arm"], row["payload"]
    rel = relpath_for(row)
    # Explicit set-(c) paths are exact (including A0 snaps whose filenames
    # may not carry a revision suffix); do not apply the set-(b) A0 glob rule.
    if (row.get("path") or "").strip():
        return path == rel or path.endswith("/" + rel)
    if rel.startswith("payloads/"):
        return (os.path.dirname(path) == "payloads" or
                path.startswith("payloads/") or "/payloads/" in path) and \
            os.path.basename(path).startswith(os.path.basename(rel) + "_")
    if path == rel or path.endswith("/" + rel):
        return True
    if not (row.get("path") or "").strip() and arm in ("A9", "A10"):
        # frozen-pcluster images carry a _P<size> tag
        d = os.path.dirname(rel)
        return (os.path.basename(path).startswith(arm + "_P") and
                (os.path.dirname(path) == d or
                 os.path.dirname(path).endswith("/" + d)))
    return False


def main():
    if len(sys.argv) < 3:
        raise SystemExit(__doc__)
    manifest, shafile = sys.argv[1], sys.argv[2]
    with open(manifest, newline="") as fh:
        rows = list(csv.DictReader(fh, delimiter="\t"))
    listing = []
    with open(shafile) as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            sha, path = line.split(None, 1)
            listing.append((path.strip(), sha.lower()))

    problems = missing = checked = 0
    for row in rows:
        arm, payload = row["arm"], row["payload"]
        want = (row.get("sha256") or "").strip().lower()
        hits = [(p, s) for p, s in listing if matches(row, p)]
        if len(hits) != 1:
            print(f"MISSING {arm} {payload} ({relpath_for(row)}): "
                  f"{len(hits)} candidates")
            missing += 1
            problems += 1
            continue
        checked += 1
        if hits[0][1] != want:
            print(f"SHA {arm} {payload}: {hits[0][1]} != {want}")
            problems += 1
    print(f"{checked} images checked, {missing} missing, {problems} problem(s)")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
