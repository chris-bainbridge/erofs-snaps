#!/usr/bin/env python3
"""Bounded parallel AH image build pool; large payloads run in separate waves."""
import argparse
import os
import subprocess
import sys
import time


WAVES = [
    ["accountsservice", "avahi", "bare", "bluez"],
    ["bolt", "fprintd", "geoclue", "network-manager"],
    ["core24", "core26", "core26-desktop-variant"],
    ["pc-desktop", "pc-kernel", "pipewire", "provd"],
    ["snapd", "ubuntu-desktop-a11y", "ubuntu-desktop-init",
     "ubuntu-desktop-session"],
    ["gtk-common-themes"],
    ["gnome-desktop-runtime"],
    ["kf6-core26"],
    ["plasma-core-desktop"],
    ["plasma-desktop-session"],
]


def run_wave(script, payloads, jobs):
    pending = iter(payloads)
    live = {}
    while True:
        while len(live) < jobs:
            try:
                payload = next(pending)
            except StopIteration:
                break
            log = f"/mnt/nvme/stepS/ah-fixed/pool-{payload}.log"
            os.makedirs(os.path.dirname(log), exist_ok=True)
            fh = open(log, "w")
            proc = subprocess.Popen([script, payload, "parallel"],
                                    stdout=fh, stderr=subprocess.STDOUT)
            live[proc] = (payload, fh)
        if not live:
            return
        for proc, (payload, fh) in list(live.items()):
            code = proc.poll()
            if code is None:
                continue
            fh.close()
            del live[proc]
            if code:
                raise RuntimeError(f"{payload} failed rc={code}")
        if live:
            time.sleep(0.25)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--jobs", type=int, default=3)
    ap.add_argument("--wall-log", default="/mnt/nvme/stepS/ah-fixed/pool-wall.txt")
    args = ap.parse_args()
    if args.jobs < 2:
        raise SystemExit("parallel build requires --jobs >= 2")
    script = os.path.join(os.path.dirname(__file__), "build-stepS-AH-fixed.sh")
    start = time.monotonic()
    for wave in WAVES:
        run_wave(script, wave, min(args.jobs, len(wave)))
    elapsed = time.monotonic() - start
    with open(args.wall_log, "w") as fh:
        fh.write(f"parallel_wall_seconds={elapsed:.3f}\n")
    print(f"parallel_wall_seconds={elapsed:.3f}")


if __name__ == "__main__":
    try:
        main()
    except Exception as err:  # noqa: BLE001
        print(f"AH pool failed: {err}", file=sys.stderr)
        raise SystemExit(1)
