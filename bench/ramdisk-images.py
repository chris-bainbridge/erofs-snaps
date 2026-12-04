#!/usr/bin/env python3
"""ramdisk-images.py -- move sha256-verified arm images between data disks.

Run as root inside the bench guest (see bench/ramdisk.sh for the host-side
driver and bench/run.sh --storage ram).  The benchmark data disk is RAM-
resident (tmpfs on the host), the NVMe data disk is the source of truth:

  populate   NVMe data disk (read-only)  ->  ramdisk data disk
  archive    ramdisk data disk           ->  NVMe data disk

Both directions verify the manifest's sha256 before AND after the copy and
refuse (per row) on any mismatch, so a truncated or stale image can never
enter a session silently.

The manifest is the same TSV the sessions use, one row per image:

    arm  payload  bytes  sha256  [verify  fsck]

i.e. results/step6/images.tsv for set (b) and the analogous set (c) list
for session S.  Paths inside a data disk are the ones the bench runner uses
(`payloads/<payload>_<rev>.snap` for A0, `work/<payload>/img/<arm>.img`,
A9/A10 optionally `A9_P<size>.img`).

usage:
  ramdisk-images.py populate --manifest M [--src /mnt/nvme] [--dst /mnt/data]
  ramdisk-images.py archive  --manifest M [--src /mnt/data] [--dst /mnt/nvme]
  common: [--report FILE] [--ensure-data-disk DEV]
"""
import argparse
import csv
import glob
import hashlib
import os
import subprocess
import sys

DATA_LABEL = "erofsdata"


def log(msg):
    print(f"[ramdisk-images] {msg}", flush=True)


def sha256(path, chunk=1 << 20):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(chunk), b""):
            h.update(block)
    return h.hexdigest()


def mounted_source(path):
    out = subprocess.run(["findmnt", "-no", "SOURCE", path],
                         capture_output=True, text=True).stdout.strip()
    return out or ""


def ensure_data_disk(dev):
    """Format (only if empty) and mount the data disk at /mnt/data.

    /mnt/data must be *this* device.  The bench guest's fstab mounts
    LABEL=erofsdata, and when a RAM session attaches the NVMe data disk as a
    read-only extra disk (also labelled erofsdata) systemd can mount that one
    at boot instead; a read-only /mnt/data silently breaks the session, so
    the mount is verified by device and corrected.
    """
    if not os.path.exists(dev):
        raise SystemExit(f"no data device {dev}")
    cur = mounted_source("/mnt/data")
    if cur:
        if os.path.realpath(cur) == os.path.realpath(dev):
            return True
        log(f"/mnt/data is {cur}, not {dev}; remounting")
        subprocess.run(["umount", "/mnt/data"], check=False)
        subprocess.run(["umount", "-l", "/mnt/data"], check=False)
    fs = subprocess.run(["blkid", "-o", "value", "-s", "TYPE", dev],
                        capture_output=True, text=True).stdout.strip()
    if not fs:
        log(f"{dev} has no filesystem; mkfs.ext4 -L {DATA_LABEL}")
        subprocess.run(["mkfs.ext4", "-q", "-L", DATA_LABEL, dev], check=True)
    os.makedirs("/mnt/data", exist_ok=True)
    subprocess.run(["mount", dev, "/mnt/data"], check=True)
    return True


def mount_ro(dev, mp):
    os.makedirs(mp, exist_ok=True)
    if subprocess.run(["mountpoint", "-q", mp]).returncode != 0:
        subprocess.run(["mount", "-o", "ro", dev, mp], check=True)


def mount_rw(dev, mp):
    os.makedirs(mp, exist_ok=True)
    if subprocess.run(["mountpoint", "-q", mp]).returncode != 0:
        subprocess.run(["mount", dev, mp], check=True)


def candidate_paths(root, arm, payload, want_sha, want_path=""):
    """Return the source path for (arm, payload), matched by sha256 if needed.

    Mirrors bench/guest-run.py image_path(): A0 is the shipped snap (name
    carries the revision), A9/A10 may carry a _P<size> tag.  A manifest row
    may instead carry an explicit `path` (relative to the data-disk root),
    which is used verbatim: session S's set (c) images live under `work-c/`
    so they cannot overwrite the set (b) images a session P needs.
    """
    if want_path:
        cand = [os.path.join(root, want_path)]
    elif arm == "A0":
        pats = [f"{root}/payloads/{payload}_*.snap",
                f"{root}/payloads/{payload}.snap"]
        cand = []
        for p in pats:
            cand += sorted(glob.glob(p))
    else:
        plain = f"{root}/work/{payload}/img/{arm}.img"
        cand = [plain] if os.path.isfile(plain) else \
            sorted(glob.glob(f"{root}/work/{payload}/img/{arm}_P*.img"))
    # prefer a candidate whose sha256 already matches the manifest
    for path in cand:
        if os.path.isfile(path) and sha256(path) == want_sha:
            return path, cand
    return (cand[0] if len(cand) == 1 else None), cand


def read_manifest(path):
    rows = []
    with open(path, newline="") as fh:
        reader = csv.DictReader(fh, delimiter="\t")
        need = {"arm", "payload", "sha256"}
        if not need.issubset(reader.fieldnames or []):
            raise SystemExit(f"{path}: need columns {sorted(need)}, got "
                             f"{reader.fieldnames}")
        for r in reader:
            arm = (r["arm"] or "").strip()
            if not arm or arm.startswith("#"):
                continue
            rows.append({"arm": arm,
                         "payload": r["payload"].strip(),
                         "sha256": r["sha256"].strip().lower(),
                         "bytes": (r.get("bytes") or "").strip(),
                         "path": (r.get("path") or "").strip()})
    return rows


def run(mode, manifest, src_root, dst_root, report_path):
    rows = read_manifest(manifest)
    out = []
    n_ok = n_skip = n_fail = 0
    for r in rows:
        arm, payload, want = r["arm"], r["payload"], r["sha256"]
        src, cand = candidate_paths(src_root, arm, payload, want, r["path"])
        rec = {"mode": mode, "arm": arm, "payload": payload,
               "status": "", "bytes": "", "sha256": want,
               "src": src or "", "dst": "", "message": ""}
        if not src:
            rec["status"] = "missing-src"
            rec["message"] = f"{len(cand)} candidates under {src_root}"
            n_fail += 1
            out.append(rec)
            continue
        got = sha256(src)
        if got != want:
            rec["status"] = "sha-mismatch-src"
            rec["message"] = got
            n_fail += 1
            out.append(rec)
            continue
        # destination path mirrors the source layout
        rel = os.path.relpath(src, src_root)
        dst = os.path.join(dst_root, rel)
        rec["dst"] = dst
        if os.path.isfile(dst) and sha256(dst) == want:
            rec["status"] = "present"
            rec["bytes"] = os.path.getsize(dst)
            n_skip += 1
            out.append(rec)
            continue
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        tmp = dst + ".part"
        log(f"{mode} {arm}/{payload}: {src} -> {dst}")
        with open(src, "rb") as fi, open(tmp, "wb") as fo:
            while True:
                chunk = fi.read(1 << 20)
                if not chunk:
                    break
                fo.write(chunk)
        os.replace(tmp, dst)
        got2 = sha256(dst)
        rec["bytes"] = os.path.getsize(dst)
        if got2 != want:
            rec["status"] = "sha-mismatch-dst"
            rec["message"] = got2
            n_fail += 1
        else:
            rec["status"] = "copied"
            n_ok += 1
        out.append(rec)
    cols = ["mode", "arm", "payload", "status", "bytes", "sha256", "src",
            "dst", "message"]
    if report_path:
        os.makedirs(os.path.dirname(report_path), exist_ok=True)
        with open(report_path, "w", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=cols, delimiter="\t")
            w.writeheader()
            w.writerows(out)
    else:
        w = csv.DictWriter(sys.stdout, fieldnames=cols, delimiter="\t")
        w.writeheader()
        w.writerows(out)
    log(f"{mode}: {n_ok} copied, {n_skip} already present, {n_fail} failed")
    return 1 if n_fail else 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["populate", "archive", "ensure"])
    ap.add_argument("--manifest", default="")
    ap.add_argument("--src", default="")
    ap.add_argument("--dst", default="")
    ap.add_argument("--report", default="")
    ap.add_argument("--ensure-data-disk", default="",
                    help="format /dev/vdX if empty and mount it at /mnt/data "
                         "(populate into a fresh ramdisk)")
    ap.add_argument("--extra-dev", default="/dev/vdc",
                    help="the second data disk (NVMe ro or ramdisk rw)")
    args = ap.parse_args()
    if args.mode == "ensure":
        ensure_data_disk(args.ensure_data_disk or "/dev/vdb")
        log("data disk mounted at /mnt/data")
        return 0
    if not args.manifest:
        raise SystemExit("--manifest is required for populate/archive")
    if args.ensure_data_disk:
        ensure_data_disk(args.ensure_data_disk)
    src = args.src or ("/mnt/nvme" if args.mode == "populate" else "/mnt/data")
    dst = args.dst or ("/mnt/data" if args.mode == "populate" else "/mnt/nvme")
    if args.mode == "populate":
        mount_ro(args.extra_dev, src)
    else:
        mount_rw(args.extra_dev, dst)
    return run(args.mode, args.manifest, src, dst, args.report)


if __name__ == "__main__":
    sys.exit(main())
