#!/usr/bin/env python3
"""mkrow.py -- turn one bootrun.py JSON into one CSV row (+ derived fields).

usage: mkrow.py <boot.json> <hostmeta.json> <qemu-cmdline-file> <image-sha>

Prints a single CSV line (no header); see boot/run-boots.sh for the columns.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import rules  # noqa: E402  (boot/rules.py: validity + sector rules)


def g(d, *keys, default=None):
    cur = d
    for k in keys:
        if not isinstance(cur, dict) or k not in cur:
            return default
        cur = cur[k]
    return cur if cur is not None else default


def main():
    bjson, hostmeta, cmd_file, image_sha = sys.argv[1:5]
    with open(bjson) as fh:
        b = json.load(fh)
    with open(hostmeta) as fh:
        h = json.load(fh)
    m = b.get("markers_s", {})
    g150 = b.get("mem150", {})
    cr = b.get("coldread", {})
    plain = b.get("plain", {})
    summ = b.get("summary", {})

    # Cold-read I/O: the guest has one virtio disk (vda).  Summing
    # /proc/diskstats over the disk, its partitions and every loop device
    # counted the same reads up to four times (C.1 review), so only the
    # backing disk is reported; the all-device sum is kept for reference.
    disk_dev, read_sectors, all_sectors = rules.backing_disk_sectors(
        cr.get("diskdelta"))

    def steal(which):
        v = (b.get("guest", {}).get("plain", {}).get(which) or "").split()
        return v

    st0, st1 = steal("steal_start"), steal("steal_end")
    try:
        recoverable = int(st1[1]) - int(st0[1])
        stolen = int(st1[0]) - int(st0[0])
        steal_frac = "%.4f" % (stolen / recoverable) if recoverable else ""
    except (IndexError, ValueError, ZeroDivisionError):
        steal_frac = ""

    errors = ";".join(x for x in (b.get("error"), b.get("login_error"),
                                  b.get("transfer_error")) if x)
    notes = ";".join(b.get("warnings", []) or [])
    if b.get("killed"):
        notes = (notes + ";qemu-killed-by-host").strip(";")
    if b.get("overlay_created"):
        notes = (notes + ";fresh-overlay").strip(";")

    # C.3 validity (boot/rules.py, Amendment 3): co-tenant CPU inside the
    # boot window and the cgroup's anonymous memory when qemu was spawned.
    # The row is always written - an invalid run is kept with valid=0 and its
    # reason - and run-boots.sh schedules a replacement.
    sampler = os.environ.get("UCD_SAMPLER", "")
    if not sampler:
        # manual replay: look for the session's sampler above the boot dir
        d = os.path.dirname(os.path.abspath(bjson))
        for _ in range(3):
            cand = os.path.join(d, "host-sampler.log")
            if os.path.exists(cand):
                sampler = cand
                break
            d = os.path.dirname(d)
    samples = rules.read_sampler(sampler)
    verdict = rules.judge(b, h, samples)
    if verdict["reasons"]:
        notes = (notes + ";invalid:" + ",".join(verdict["reasons"])).strip(";")

    cols = [
        b.get("variant", ""), b.get("kind", ""), b.get("index", ""),
        os.environ.get("LABEL", ""),
        1 if verdict["valid"] else 0,
        b.get("started_utc", ""), b.get("duration_s", ""),
        b.get("ssh_ready_s", ""), b.get("probe_start_s", ""),
        fmt(m.get("snapd_seeded")), fmt(m.get("graphical_target")),
        fmt(b.get("session_ready_s")), b.get("session_ready_source", ""),
        fmt(m.get("session_ready_live_poll")), fmt(m.get("gnome_shell_started")),
        fmt(m.get("user_graphical_session_target")),
        fmt(cr.get("wall_s")), fmt(cr.get("files")), fmt(cr.get("bytes")),
        read_sectors,
        fmt(g150.get("sunreclaim_kb")), fmt(g150.get("memavail_kb")),
        fmt(g150.get("cached_kb")), fmt(cr.get("cached_after_kb")),
        image_sha, b.get("mac", ""), plain.get("ip", ""),
        os.path.abspath(cmd_file),
        h.get("load1_before", ""), h.get("load1_max", ""),
        h.get("cotenant_max_pct", ""), steal_frac,
        errors, notes,
        fmt(summ.get("snap_connections")), fmt(summ.get("avc_denied")),
        summ.get("failed_units", ""), summ.get("mounts_squashfs", ""),
        summ.get("mounts_erofs", ""),
        ";".join(verdict["reasons"]),
        verdict["cotenant_samples_over"],
        all_sectors,
        disk_dev,
        fmt(g150.get("anchor_s")),
        fmt(g150.get("delay_s")),
        g150.get("anchor_source", ""),
        fmt(b.get("probe_start_after_marker_s")),
        fmt(b.get("marker_wait_s")),
        b.get("probe_wait_source", ""),
        h.get("cgroup_anon_bytes", ""),
        h.get("cgroup_memory_current_bytes", ""),
        h.get("cgroup_memory_high_bytes", ""),
        verdict["cotenant_samples"],
        g(b, "seed", "used_bytes", default=""),
        g(b, "seed", "size_bytes", default=""),
        g(b, "seed", "avail_bytes", default=""),
    ]
    out = []
    for c in cols:
        s = "" if c is None else str(c)
        if any(ch in s for ch in ',"\n'):
            s = '"' + s.replace('"', '""') + '"'
        out.append(s)
    print(",".join(out))


def fmt(v):
    if v is None or v == "":
        return ""
    try:
        return "%.3f" % float(v)
    except (TypeError, ValueError):
        return str(v)


if __name__ == "__main__":
    main()
