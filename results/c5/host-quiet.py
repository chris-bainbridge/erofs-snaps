#!/usr/bin/env python3
"""host-quiet.py -- wait until no cotenant's qemu is above 100% CPU.

Pre-registered C.5 stop rule: do not burn replacements while a cotenant
VM is running; wait for a quiet host instead.  Samples every qemu's CPU over
a short window from /proc/<pid>/stat (instantaneous, unlike ps's lifetime
average) and exits 0 as soon as every *other* qemu is at or below the limit.

usage: host-quiet.py [--max-wait 7200] [--limit 100] [--window 10]
Prints one line per check.  Exit 0 = quiet, 3 = gave up after max-wait.
"""
import argparse
import os
import sys
import time

CLK_TCK = os.sysconf("SC_CLK_TCK")


def qemu_procs():
    me = os.getpid()
    out = []
    for pid in os.listdir("/proc"):
        if not pid.isdigit() or int(pid) == me:
            continue
        try:
            cmd = open("/proc/%s/cmdline" % pid, "rb").read().split(b"\0")
            text = b" ".join(cmd).decode("utf-8", "replace")
        except OSError:
            continue
        if "qemu-system" not in text:
            continue
        out.append((int(pid), text))
    return out


def cpu_ticks(pid):
    try:
        fields = open("/proc/%d/stat" % pid).read().rsplit(") ", 1)[1].split()
        return int(fields[11]) + int(fields[12])  # utime + stime
    except (OSError, IndexError, ValueError):
        return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--max-wait", type=int, default=7200)
    ap.add_argument("--limit", type=float, default=100.0)
    ap.add_argument("--window", type=float, default=10.0)
    args = ap.parse_args()
    deadline = time.time() + args.max_wait
    while True:
        procs = qemu_procs()
        if not procs:
            print("quiet: no other qemu", flush=True)
            return 0
        start = {pid: cpu_ticks(pid) for pid, _ in procs}
        t0 = time.time()
        time.sleep(args.window)
        elapsed = time.time() - t0
        busy = []
        for pid, text in procs:
            t1 = cpu_ticks(pid)
            if start[pid] is None or t1 is None:
                continue
            pct = 100.0 * (t1 - start[pid]) / CLK_TCK / elapsed
            if pct > args.limit:
                busy.append((pct, pid, text.split(" -name ")[-1][:60]))
        if not busy:
            print("quiet: %d other qemu at/below %.0f%%" % (len(procs), args.limit), flush=True)
            return 0
        for pct, pid, name in sorted(busy, reverse=True):
            print("busy: %6.1f%% pid %d %s" % (pct, pid, name), flush=True)
        if time.time() > deadline:
            print("gave up after %ds; host still contended" % args.max_wait, flush=True)
            return 3
        time.sleep(20)


if __name__ == "__main__":
    sys.exit(main())
