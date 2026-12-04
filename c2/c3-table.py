#!/usr/bin/env python3
"""c3-table.py -- size and build-time table for the C.3 variant builds.

Reads the per-variant build records the harness wrote and prints markdown
(and a CSV next to it when given --csv):

  $EROFS_SNAPS_WORK/c3/<V>/seed-audit.tsv   per-snap bytes+format
  $EROFS_SNAPS_WORK/c3/<V>/convert-times.txt  per-blob job seconds
  $EROFS_SNAPS_WORK/c3/time/mkfs.tsv         mkfs timing runs
  $EROFS_SNAPS_WORK/c2f/seed-v0/             the shipped V0 blobs

usage: c3-table.py [--root DIR] [--csv FILE]
"""
import argparse
import os
import sys

VARIANTS = ["V0", "V0L", "V1", "V2", "V3", "V4", "V5"]
DESC = {
    "V0": "shipped as built (store blobs, xz/lzo/zstd)",
    "V0L": "V0 blobs repacked per blob (shipped compression)",
    "V1": "squashfs zstd 128K",
    "V2": "erofs lz4hc,12 C4K",
    "V3": "erofs zstd,9 C64K frag+ztail",
    "V4": "erofs zstd,9 C256K frag+ztail",
    "V5": "erofs zstd,19 C256K frag+ztail",
}


def read_audit(path):
    rows = []
    try:
        with open(path) as fh:
            next(fh, None)
            for line in fh:
                parts = line.rstrip("\n").split("\t")
                if len(parts) < 4:
                    continue
                rows.append({"name": parts[0], "bytes": int(parts[1]),
                             "format": parts[2]})
    except OSError:
        return None
    return rows


def read_convert_total(path):
    total = 0.0
    try:
        with open(path) as fh:
            for line in fh:
                try:
                    total += float(line.split()[0])
                except (ValueError, IndexError):
                    pass
    except OSError:
        return None
    return total


def read_mkfs(path):
    out = {}
    try:
        with open(path) as fh:
            for line in fh:
                parts = line.rstrip("\n").split("\t")
                if len(parts) < 4:
                    continue
                out[(parts[0], parts[1], parts[2])] = float(parts[3])
    except OSError:
        pass
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=os.path.join(os.environ.get("EROFS_SNAPS_WORK", os.path.expanduser("~/erofs-snaps-work")), "c3"))
    ap.add_argument("--csv", default="")
    args = ap.parse_args()

    shipped = read_audit(os.path.join(os.environ.get("EROFS_SNAPS_WORK", os.path.expanduser("~/erofs-snaps-work")), "c2f/seed-v0/SHA256SUMS"))
    mkfs = read_mkfs(os.path.join(args.root, "time", "mkfs.tsv"))
    data = {}
    for v in VARIANTS:
        if v == "V0":
            rows = []
            seeddir = os.path.join(os.environ.get("EROFS_SNAPS_WORK", os.path.expanduser("~/erofs-snaps-work")), "c2f/seed-v0")
            for sub in ("snaps", "systems"):
                d = os.path.join(seeddir, sub)
                if not os.path.isdir(d):
                    continue
                for name in sorted(os.listdir(d)):
                    if not name.endswith(".snap"):
                        continue
                    rows.append({"name": name.split("_")[0],
                                 "bytes": os.path.getsize(os.path.join(d, name)),
                                 "format": "squashfs(shipped)"})
            data[v] = {"rows": rows,
                       "convert": None,
                       "master": os.path.join(os.environ.get("EROFS_SNAPS_WORK", os.path.expanduser("~/erofs-snaps-work")), "c1/V0-gobuild.img")}
            continue
        audit = read_audit(os.path.join(args.root, v, "seed-audit.tsv"))
        if not audit:
            continue
        data[v] = {
            "rows": audit,
            "convert": read_convert_total(
                os.path.join(args.root, v, "convert-times.txt")),
            "master": os.path.join(args.root, v, "%s-master.img" % v),
        }

    def totals(v):
        rows = data[v]["rows"]
        every = sum(r["bytes"] for r in rows)
        excl = sum(r["bytes"] for r in rows if r["name"] != "pc-kernel")
        return every, excl

    base = totals("V0L")[1] if "V0L" in data else totals("V0")[1]

    print("| variant | arm | seed bytes | seed excl pc-kernel | %% of V0L | "
          "mkfs 16w (job s) | build.sh wall s |")
    print("|---|---|---|---|---|---|---|")
    csv = ["variant,arm,seed_bytes,seed_excl_pc_kernel,pct_of_V0L,"
           "convert_job_s,build_sh_wall_s"]
    for v in VARIANTS:
        if v not in data:
            continue
        every, excl = totals(v)
        conv = data[v]["convert"]
        wall = ""
        rec = os.path.join(args.root, v, "BUILD-RECORD.md")
        if v == "V0":
            rec = os.path.join(os.environ.get("EROFS_SNAPS_WORK", os.path.expanduser("~/erofs-snaps-work")), "c2f/out/V0r/BUILD-RECORD.md")
        try:
            with open(rec) as fh:
                for line in fh:
                    if line.startswith("build.sh wall time"):
                        wall = line.split(":")[1].strip().split()[0]
        except OSError:
            pass
        print("| %s | %s | %s | %s | %.1f%% | %s | %s |" % (
            v, DESC[v], "{:,}".format(every), "{:,}".format(excl),
            100.0 * excl / base,
            "{:.0f}".format(conv) if conv else "-", wall or "-"))
        csv.append("%s,%s,%d,%d,%.1f,%s,%s" % (
            v, DESC[v], every, excl, 100.0 * excl / base,
            "{:.0f}".format(conv) if conv else "", wall))

    if mkfs:
        print()
        print("mkfs wall time (s) for the three reference payloads:")
        print("| variant | workers | avahi (small) | gtk-common-themes (medium) | gnome-46-2404 |")
        print("|---|---|---|---|---|")
        blobs = ["avahi_890", "gtk-common-themes_1535", "gnome-46-2404_184"]
        for v in VARIANTS:
            if v not in data:
                continue
            for w in ("4", "16"):
                cells = []
                for b in blobs:
                    t = mkfs.get((v, b, w))
                    cells.append("%.1f" % t if t is not None else "-")
                print("| %s | %s | %s |" % (v, w, " | ".join(cells)))

    if args.csv:
        with open(args.csv, "w") as fh:
            fh.write("\n".join(csv) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
