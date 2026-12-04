#!/usr/bin/env python3
"""ramgate.py -- pre-launch free-RAM / tmpfs gate for RAM-resident sessions.

Step 6 amendment 1: everything timing-sensitive lives in /var/lib/ucd-ram
(50 GiB tmpfs) and the host keeps 8 GiB of free memory as headroom, so a
session is refused before it starts if

    MemAvailable  <  need_bytes + 8 GiB
    tmpfs free    <  need_bytes

`need_bytes` is the session's own RAM-resident footprint (data disk copies,
per-session prep copy, overlay growth allowance).  Prints one JSON line and
exits 0 (ok) or 3 (insufficient); other errors exit 2.

usage: ramgate.py --need-bytes N [--tmpfs DIR] [--headroom-gb 8]
                  [--what TEXT]
"""
import argparse
import json
import os
import sys


def mem_available_kb():
    with open("/proc/meminfo") as fh:
        for line in fh:
            if line.startswith("MemAvailable:"):
                return int(line.split()[1])
    raise SystemExit("MemAvailable missing from /proc/meminfo")


def tmpfs_free(dirpath):
    st = os.statvfs(dirpath)
    return st.f_bavail * st.f_frsize


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--need-bytes", type=int, required=True)
    ap.add_argument("--tmpfs", default="/var/lib/ucd-ram")
    ap.add_argument("--headroom-gb", type=float, default=8.0)
    ap.add_argument("--what", default="session")
    args = ap.parse_args()
    if not os.path.isdir(args.tmpfs):
        print(json.dumps({"ok": False, "error": f"no tmpfs {args.tmpfs}"}))
        return 2
    avail = mem_available_kb() * 1024
    free = tmpfs_free(args.tmpfs)
    headroom = int(args.headroom_gb * 1024 ** 3)
    need = args.need_bytes
    ok = avail >= need + headroom and free >= need
    print(json.dumps({
        "ok": ok,
        "what": args.what,
        "need_bytes": need,
        "mem_available_bytes": avail,
        "headroom_bytes": headroom,
        "mem_available_after_need_bytes": avail - need,
        "tmpfs": args.tmpfs,
        "tmpfs_free_bytes": free,
        "rule": "MemAvailable >= need + headroom AND tmpfs free >= need",
    }))
    return 0 if ok else 3


if __name__ == "__main__":
    sys.exit(main())
