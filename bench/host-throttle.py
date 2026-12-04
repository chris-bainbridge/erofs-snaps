#!/usr/bin/env python3
"""host-throttle.py -- apply a named I/O profile to the snap data disk.

usage: host-throttle.py <qmp.sock> <disk-file> [profile]

Profiles (Step 6 amendment 1; applied with QMP block_set_io_throttle to the
data disk only, every other limit 0 so the OS disk is untouched):

    ram    unthrottled                    upper bound (secondary)
    nvme   bps_rd 3.5 GB/s, iops_rd 30000 PRIMARY profile
    emmc   bps_rd 150 MB/s, iops_rd 2500  slow device (session T)
    normal alias of ram                   (legacy Step 3b name)
    throttle alias of emmc                (legacy Step 3b name)

`ram` deliberately issues a zeroed block_set_io_throttle so a profile can
never leak from one session to the next.  Prints one JSON line
{device, profile, requested, observed}; `observed` is what QMP's query-block
reports back, i.e. it verifies the application rather than trusting the
command.

Limitation (pre-registered): this models bandwidth and IOPS, not the device
latency distribution.
"""
import json
import os
import socket
import sys

PROFILES = {
    "ram":     {"bps_rd": 0, "iops_rd": 0},
    "nvme":    {"bps_rd": 3_500_000_000, "iops_rd": 30_000},
    "emmc":    {"bps_rd": 150_000_000, "iops_rd": 2_500},
}
ALIASES = {"normal": "ram", "throttle": "emmc"}


class QMP:
    def __init__(self, path):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(30)
        self.sock.connect(path)
        self.stream = self.sock.makefile("rwb")
        while True:
            msg = json.loads(self.stream.readline())
            if "QMP" in msg:
                break
        self.cmd({"execute": "qmp_capabilities"})

    def cmd(self, obj):
        self.stream.write(json.dumps(obj).encode() + b"\n")
        self.stream.flush()
        while True:
            msg = json.loads(self.stream.readline())
            if "event" in msg:
                continue
            if "return" in msg or "error" in msg:
                return msg


def find_device(q, disk):
    real = os.path.realpath(disk)
    for dev in q.cmd({"execute": "query-block"})["return"]:
        ins = dev.get("inserted") or {}
        f = ins.get("file", "")
        if f and os.path.realpath(f) == real:
            return dev["device"], ins
    raise SystemExit(f"data disk {disk} not found in query-block")


def canonical(profile):
    name = ALIASES.get(profile, profile)
    if name not in PROFILES:
        raise SystemExit(f"unknown profile {profile!r} "
                         f"(ram|nvme|emmc; aliases normal|throttle)")
    return name


def main():
    sock, disk = sys.argv[1], sys.argv[2]
    profile = canonical(sys.argv[3] if len(sys.argv) > 3 else "ram")
    limits = PROFILES[profile]
    q = QMP(sock)
    device, _ = find_device(q, disk)
    args = {"device": device,
            "bps": 0, "bps_rd": limits["bps_rd"], "bps_wr": 0,
            "iops": 0, "iops_rd": limits["iops_rd"], "iops_wr": 0}
    reply = q.cmd({"execute": "block_set_io_throttle", "arguments": args})
    if "error" in reply:
        raise SystemExit(f"block_set_io_throttle failed: {reply['error']}")
    _, ins = find_device(q, disk)
    keys = ("bps", "bps_rd", "bps_wr", "iops", "iops_rd", "iops_wr")
    observed = {k: ins.get(k) for k in keys}
    ok = (observed["bps_rd"] == limits["bps_rd"]
          and observed["iops_rd"] == limits["iops_rd"])
    print(json.dumps({"device": device, "profile": profile,
                      "requested": limits, "observed": observed,
                      "ok": ok}))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
