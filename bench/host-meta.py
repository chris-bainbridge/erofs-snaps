#!/usr/bin/env python3
"""host-meta.py -- append a host-noise snapshot to a session's host.json.

usage: host-meta.py <host.json> <start|end>

Records what the host was doing, so a session can be judged against the
pre-registered "extreme load" rule (Step 3b change 4): uptime/loadavg, an
`mpstat -P ALL` summary, free RAM, and every other qemu process (pid, name,
MAC) that was running.  Other VMs are recorded, never touched.
"""
import json
import os
import re
import subprocess
import sys
import time


def sh(cmd):
    p = subprocess.run(cmd, shell=True, capture_output=True, text=True)
    return p.stdout.strip()


def mpstat():
    if not sh("command -v mpstat"):
        return None
    # one 1-second interval; the "Average:" block is what we keep
    out = sh("mpstat -P ALL 1 1 2>/dev/null")
    lines = [l for l in out.splitlines() if l.strip()]
    return lines


def qemus(our_pid):
    out = []
    for entry in os.listdir("/proc"):
        if not entry.isdigit():
            continue
        try:
            with open(f"/proc/{entry}/cmdline", "rb") as fh:
                argv = fh.read().split(b"\0")
        except OSError:
            continue
        if not argv or b"qemu-system" not in argv[0]:
            continue
        argv = [a.decode("utf-8", "replace") for a in argv if a]
        name = mac = ""
        for i, a in enumerate(argv):
            if a == "-name" and i + 1 < len(argv):
                name = argv[i + 1]
        m = re.search(r"mac=([0-9a-f:]+)", " ".join(argv))
        if m:
            mac = m.group(1)
        rss = 0
        try:
            with open(f"/proc/{entry}/status") as fh:
                for line in fh:
                    if line.startswith("VmRSS:"):
                        rss = int(line.split()[1]) // 1024
        except OSError:
            pass
        out.append({"pid": int(entry), "name": name, "mac": mac,
                    "rss_mib": rss, "ours": int(entry) == our_pid})
    return out


def main():
    path, phase = sys.argv[1], sys.argv[2]
    our_pid = 0
    if len(sys.argv) > 3:
        our_pid = int(sys.argv[3])
    with open(path) as fh:
        meta = json.load(fh)
    free = {}
    for line in sh("free -g").splitlines():
        parts = line.split()
        if parts and parts[0] in ("Mem:", "Swap:"):
            # swap-less hosts print only total/used/free for Swap:
            vals = [int(x) for x in parts[1:] if x.isdigit()]
            vals += [0] * (6 - len(vals))
            free[parts[0].rstrip(":")] = {
                "total": vals[0], "used": vals[1], "free": vals[2],
                "shared": vals[3], "buff_cache": vals[4],
                "available": vals[5],
            }
    snap = {
        "phase": phase,
        "time": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "nproc": os.cpu_count(),
        "loadavg": sh("cat /proc/loadavg").split()[0:3],
        "uptime": sh("uptime"),
        "free_g": free,
        "mpstat": mpstat(),
        "qemu": qemus(our_pid),
    }
    meta.setdefault("host_noise", {})[phase] = snap
    with open(path, "w") as fh:
        json.dump(meta, fh, indent=1)
    load1 = float(snap["loadavg"][0])
    others = [q for q in snap["qemu"] if not q["ours"]]
    print(f"host {phase}: load1={load1} nproc={snap['nproc']} "
          f"mem_avail={free["Mem"]["available"]}GiB "
          f"other_qemu={[(q['pid'], q['name'], q['mac']) for q in others]}",
          flush=True)


main()
