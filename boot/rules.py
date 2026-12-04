#!/usr/bin/env python3
"""rules.py -- pre-registered boot validity and byte-accounting rules.

Amendment 3 (C.3, 2026-12-01, pre-data).  The C.1 static review found that
the Step 8 pilot recorded `valid=1` on boots whose window contained another
cotenant VM at 376-752% CPU, and that the cold-read sector total was summed
over the backing disk, its partitions and every loop device.  These rules
fix that; they are pure functions so the tests/ unit tests can pin them.

  co-tenant     a boot is INVALID when any 1 Hz host sample inside the boot
                window (qemu spawn .. poweroff, one sample of slop) saw
                a cotenant's qemu above COTENANT_MAX_PCT of one host CPU.
                This is the Step 3e rule, now applied per boot instead of
                only before it.  The row is KEPT with valid=0 and
                reason=cotenant, and run-boots.sh replaces the boot (fresh
                overlay for a first boot) up to REPLACEMENT_CAP attempts,
                waiting for a clean gate before each.

  cgroup        a boot is INVALID when this task's cgroup already held more
                than CGROUP_ANON_MAX_BYTES of anonymous memory, or more than
                CGROUP_CURRENT_MAX_BYTES in total, when qemu was spawned.
                Anonymous memory (guest RAM, cotenant processes) is the part
                the kernel cannot reclaim; near memory.high = 24 GiB every
                guest fault stalls behind throttling (C.2e) and the boot stops
                being comparable.

  sectors       cold-read bytes are counted on the guest's backing disk only.
                The guest has exactly one virtio disk (vda); summing
                /proc/diskstats over vda + vda1..vdaN + loop0..loopN + dm-*
                counts the same I/O several times (14.98M sectors recorded
                against an 11.87 GB payload = 7.7 GB of real reads only
                because of the duplication).  Sector counts are 512 B units.
"""
import json
import os
import re
import sys

COTENANT_MAX_PCT = 100.0          # other-qemu CPU%, 100 = one full host CPU
CGROUP_ANON_MAX_BYTES = 16 * 1024 ** 3      # 16 GiB of 24 GiB memory.high
CGROUP_CURRENT_MAX_BYTES = 20 * 1024 ** 3   # 20 GiB of 24 GiB memory.high
REPLACEMENT_CAP = 3               # attempts per scheduled boot

# A whole block disk as /proc/diskstats names it: vda, sdb, nvme0n1, xvda.
# Partitions (vda1), loop devices (loop0), device-mapper (dm-0) and md (md0)
# never match, which is the point.
WHOLE_DISK_RE = re.compile(r"^(?:vd|sd|hd|xvd)[a-z]+$|^nvme\d+n\d+$")


def window_samples(samples, t0, t1):
    """Host samples whose 1 s interval touches [t0, t1] (one of slop each side).

    host-gate.py stamps a sample with the *end* of the interval it measured,
    so a sample at t0+0.9 covers the first second of the boot and one at
    t1+0.9 covers the last.  Samples older than t0-1 belong to the previous
    boot and are excluded.
    """
    if t0 is None:
        return []
    t1 = t1 if t1 is not None else t0
    return [s for s in samples if t0 - 1.0 <= s["t"] <= t1 + 1.0]


def cotenant_stats(samples, t0, t1, limit=COTENANT_MAX_PCT):
    """(max_pct, n_over, n_samples) of other-qemu CPU% inside the window."""
    sel = window_samples(samples, t0, t1)
    if not sel:
        return None, 0, 0
    vals = [float(s.get("qemu_other_cpu_pct") or 0.0) for s in sel]
    return max(vals), sum(1 for v in vals if v > limit), len(vals)


def cgroup_reasons(hostmeta, anon_max=CGROUP_ANON_MAX_BYTES,
                   current_max=CGROUP_CURRENT_MAX_BYTES):
    """Gate on the cgroup's anonymous memory before qemu was spawned."""
    out = []
    anon = hostmeta.get("cgroup_anon_bytes")
    cur = hostmeta.get("cgroup_memory_current_bytes")
    if anon is not None and anon > anon_max:
        out.append("cgroup-anon")
    if cur is not None and cur > current_max:
        out.append("cgroup-current")
    return out


def judge(boot, hostmeta, samples):
    """Decide one boot's validity. Returns a dict with valid/reasons/values."""
    reasons = []
    if not boot.get("ok"):
        reasons.append("boot-failed")
    co_max, co_over, co_n = cotenant_stats(
        samples, boot.get("t0_epoch"),
        (boot.get("t0_epoch") or 0) + (boot.get("duration_s") or 0))
    if co_n == 0:
        reasons.append("no-host-samples")
    elif co_over:
        reasons.append("cotenant")
    reasons.extend(cgroup_reasons(hostmeta))
    return {
        "valid": not reasons,
        "reasons": reasons,
        "cotenant_max_pct": None if co_max is None else round(co_max, 1),
        "cotenant_samples_over": co_over,
        "cotenant_samples": co_n,
        "cgroup_anon_bytes": hostmeta.get("cgroup_anon_bytes"),
        "cgroup_memory_current_bytes":
            hostmeta.get("cgroup_memory_current_bytes"),
        "cgroup_memory_high_bytes": hostmeta.get("cgroup_memory_high_bytes"),
    }


def whole_disk(dev):
    return bool(WHOLE_DISK_RE.match(dev or ""))


def backing_disk_sectors(diskdelta, prefer="vda"):
    """(dev, sectors, all_sectors) counted on the backing disk only.

    `diskdelta` is boot.json's coldread.diskdelta: {dev: {"read": ..,
    "sectors": ..}}.  The guest's OS/seed disk is the only virtio disk, so
    `prefer` (vda) is used when present; otherwise the first whole disk
    found.  Loop devices, partitions and dm/md devices are ignored.
    """
    delta = diskdelta or {}
    all_sectors = 0
    for info in delta.values():
        try:
            all_sectors += int(info.get("sectors", 0))
        except (TypeError, ValueError):
            pass
    if prefer and prefer in delta:
        try:
            return prefer, int(delta[prefer].get("sectors", 0)), all_sectors
        except (TypeError, ValueError):
            return prefer, 0, all_sectors
    for dev in sorted(delta):
        if whole_disk(dev):
            try:
                return dev, int(delta[dev].get("sectors", 0)), all_sectors
            except (TypeError, ValueError):
                return dev, 0, all_sectors
    return "", 0, all_sectors


# --------------------------------------------------------------------------
# host-side helpers used by run-boots.sh
# --------------------------------------------------------------------------
def read_cgroup():
    """memory.current / memory.stat anon+file+shmem / memory.high (bytes)."""
    base = "/sys/fs/cgroup" + open("/proc/self/cgroup").read().strip().split(":")[2]
    out = {}
    try:
        out["cgroup_memory_current_bytes"] = int(
            open(os.path.join(base, "memory.current")).read())
    except OSError:
        out["cgroup_memory_current_bytes"] = None
    try:
        out["cgroup_memory_high_bytes"] = int(
            open(os.path.join(base, "memory.high")).read())
    except OSError:
        out["cgroup_memory_high_bytes"] = None
    stats = {}
    try:
        with open(os.path.join(base, "memory.stat")) as fh:
            for line in fh:
                key, _, val = line.partition(" ")
                stats[key] = int(val)
    except OSError:
        pass
    for key, column in (("anon", "cgroup_anon_bytes"),
                        ("file", "cgroup_file_bytes"),
                        ("shmem", "cgroup_shmem_bytes"),
                        ("slab", "cgroup_slab_bytes")):
        out[column] = stats.get(key)
    return out


def read_sampler(path):
    """host-gate.py CSV -> [{t, load1, busy, qemu_other_cpu_pct, ...}]."""
    rows = []
    try:
        with open(path) as fh:
            header = fh.readline().strip().split(",")
            for line in fh:
                parts = line.strip().split(",")
                if len(parts) < len(header):
                    continue
                try:
                    row = {"t": float(parts[0])}
                    for i, name in enumerate(header):
                        if name in ("load1", "load5", "busy",
                                    "qemu_other_cpu_pct"):
                            row[name] = float(parts[i])
                    rows.append(row)
                except ValueError:
                    continue
    except OSError:
        pass
    return rows


def join_host(sampler_path, boot_path, meta_path):
    """Annotate hostmeta.json with the window statistics of one boot."""
    with open(boot_path) as fh:
        boot = json.load(fh)
    with open(meta_path) as fh:
        meta = json.load(fh)
    t0 = boot.get("t0_epoch")
    t1 = (t0 or 0) + (boot.get("duration_s") or 0)
    rows = window_samples(read_sampler(sampler_path), t0, t1)
    if rows:
        meta["load1_max"] = "%.2f" % max(r["load1"] for r in rows)
        meta["host_busy_max"] = "%.3f" % max(r["busy"] for r in rows)
        co_max, co_over, co_n = cotenant_stats(rows, t0, t1)
        meta["cotenant_max_pct"] = None if co_max is None else "%.1f" % co_max
        meta["cotenant_samples_over"] = co_over
        meta["cotenant_samples"] = co_n
    meta["samples"] = len(rows)
    with open(meta_path, "w") as fh:
        json.dump(meta, fh, indent=1, sort_keys=True)
    return meta


def main(argv):
    if len(argv) < 2:
        print("usage: rules.py {init|hostmeta|judge|sectors} ...", file=sys.stderr)
        return 2
    cmd = argv[1]
    if cmd == "init":           # init --meta M --master P [--drop TEXT]
        args = dict(zip(argv[2::2], argv[3::2]))
        meta = read_cgroup()
        meta["load1_before"] = open("/proc/loadavg").read().split()[0]
        meta["master"] = args.get("--master", "")
        if "--drop" in args:
            meta["cache_drop_pre"] = args["--drop"].strip()
        with open(args["--meta"], "w") as fh:
            json.dump(meta, fh, indent=1, sort_keys=True)
        return 0
    if cmd == "hostmeta":       # hostmeta --sampler S --boot B --meta M
        args = dict(zip(argv[2::2], argv[3::2]))
        join_host(args["--sampler"], args["--boot"], args["--meta"])
        return 0
    if cmd == "judge":          # judge BOOT HOSTMETA SAMPLER
        with open(argv[2]) as fh:
            boot = json.load(fh)
        with open(argv[3]) as fh:
            hostmeta = json.load(fh)
        samples = read_sampler(argv[4]) if len(argv) > 4 else []
        print(json.dumps(judge(boot, hostmeta, samples), sort_keys=True))
        return 0
    if cmd == "sectors":        # sectors BOOT
        with open(argv[2]) as fh:
            boot = json.load(fh)
        cr = boot.get("coldread", {}) or {}
        dev, sectors, all_sectors = backing_disk_sectors(cr.get("diskdelta"))
        print(json.dumps({"dev": dev, "sectors": sectors,
                          "all_devices_sectors": all_sectors}))
        return 0
    print("unknown command %s" % cmd, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
