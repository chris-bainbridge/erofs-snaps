#!/usr/bin/env python3
"""guest-run.py -- run a randomised launch-benchmark schedule inside the guest.

Runs as root in the prepared bench guest (bench/prep-guest.sh).  One CSV row
per run; nothing is ever dropped, a suspicious run is marked valid=0 with a
reason.  See bench/README.md for the pre-registered protocol.

Per run:
  1. kill firefox, wait until no firefox process and no firefox window remain
  2. swap the four set-(b) snap mounts to this arm's images at
     /snap/<name>/<rev> (squashfs always through a loop device; erofs
     through a loop device or, with a per-arm `noloop` mode, file-backed)
     and verify them with findmnt
  3. snap-discard-ns firefox, restore a fresh copy of the template profile
  4. COLD: sync; echo 3 > /proc/sys/vm/drop_caches
  5. launch `snap run firefox --new-instance --profile <dir> about:blank` as
     the desktop user inside a transient systemd user scope (cgroup stats)
  6. measure launch time with the primary (Introspect poll) or fallback
     (Xvfb + xdotool) timer, capture disk/cgroup/meminfo deltas
  7. check the app's own mount namespace, tear the browser down, write the row
"""
import argparse
import csv
import glob
import json
import os
import random
import re
import shlex
import shutil
import signal
import subprocess
import sys
import time
import urllib.request
from collections import deque

SNAPS = [
    ("firefox", "9263"),
    ("gnome-core26", "35"),
    ("gtk-common-themes", "1535"),
    ("mesa-2604", "123"),
]
KINDS = {"A0": "squashfs", "A1": "squashfs", "A1b": "squashfs",
         "A2": "squashfs", "A3": "squashfs"}
DATA_DISK = "vdb"
OS_DISK = "vda"

USER = os.environ.get("EROFS_SNAPS_USER", "testuser")
UID_ = 1000
RUNTIME = "/run/user/1000"
BENCH = os.environ.get("EROFS_BENCH_DIR", os.path.expanduser("~/bench"))
TEMPLATE = f"{BENCH}/profile-template"
PROFILE = f"{BENCH}/profile-run"
PAYLOAD_DIR = "/mnt/data/payloads"
WORK = "/mnt/data/work"
STAGE = "/mnt/data/bench-mounts"
HERE = os.path.dirname(os.path.abspath(__file__))
# The launcher and the poller run as the desktop user and /root is 0700, so
# both are staged into the user-writable bench directory at startup.
POLLER = f"{BENCH}/timer-poll.py"
X11_POLLER = f"{BENCH}/x11-poll.py"
LAUNCHER = f"{BENCH}/guest-launch.sh"
XVFB_DISPLAY = ":99"
# The GNOME session's Xwayland display (paired timer: firefox forced to X11
# inside the real session, so only the timer differs, not the display path).
SESSION_DISPLAY = ":0"

COLUMNS = [
    "run", "block", "arm", "mode", "mount_mode", "timer", "arm_pos",
    "warmup", "replacement", "profile",
    "launch_ms", "t_introspect_ms", "t_xdotool_ms",
    "window_found", "polls", "x11_polls", "x11_period_ms", "t_settle_load",
    # Step 3c contention guard: pre-run gate wait, guest steal in the launch
    # window, host sampler stats joined to the same window.  Step 3e adds the
    # co-tenant (other qemu) wait and peak columns and the `cotenant` reason.
    # Step 6 amendment 1 judges guard validity on a FIXED window from exec
    # (`validity_window_s`, 3 s), and adds the `swap` reason with these
    # columns; `steal_frac_launch` keeps the old whole-launch-window value
    # for information only.
    "wait_s", "cotenant_wait_s", "steal_frac", "steal_frac_launch",
    "host_load1_max",
    "host_busy_mean", "host_qemu_other_cpu_pct", "host_qemu_other_cpu_max",
    "host_clock_offset_ms", "validity_window_s",
    # Step 6 amendment 1a: `swap` is our qemu's VmSwap growth over the whole
    # run, non-resident pages of the RAM session's disk files (before/after),
    # or MemAvailable < 8 GiB.  pswpin/pswpout stay as covariates only.
    "host_vmswap_delta_kb", "swap_nonresident_before", "swap_nonresident_after",
    "swap_residency_method",
    "host_pswpin_delta", "host_pswpout_delta", "host_mem_available_min_kb",
    "data_sectors_read", "data_reads", "os_sectors_read", "os_reads",
    "cgroup_unit", "cgroup_cpu_usec", "cgroup_memory_peak_kb",
    "cgroup_io_rbytes",
    "mem_cached_before_kb", "mem_cached_after_kb",
    "mem_anon_before_kb", "mem_anon_after_kb",
    "mem_slab_before_kb", "mem_slab_after_kb",
    "uptime_s", "fs_firefox", "fs_gnome_core26", "fs_gtk_common_themes",
    "fs_mesa_2604", "mounts_stable",
    # Step 6: what the *app's own* mount namespace shows for the four snap
    # paths (loop-backed vs file-backed) and its verdict.
    "app_ns", "app_ns_ok",
    "valid", "invalid_reason", "note",
]


class GateAbort(RuntimeError):
    """A single pre-run contention wait exceeded the pre-registered limit."""


def stage_helpers():
    for name in ("timer-poll.py", "x11-poll.py", "guest-launch.sh"):
        dst = f"{BENCH}/{name}"
        shutil.copyfile(os.path.join(HERE, name), dst)
        os.chmod(dst, 0o755)
        shutil.chown(dst, USER, USER)


def log(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def run(cmd, **kw):
    return subprocess.run(cmd, capture_output=True, text=True, **kw)


def sh(cmd):
    """Run a shell command, raise on failure, return stdout."""
    p = subprocess.run(cmd, shell=True, capture_output=True, text=True)
    if p.returncode != 0:
        raise RuntimeError(f"command failed ({p.returncode}): {cmd}\n{p.stdout}{p.stderr}")
    return p.stdout


def user_cmd(s):
    return ["su", "-s", "/bin/bash", USER, "-c",
            f"export XDG_RUNTIME_DIR={RUNTIME} DBUS_SESSION_BUS_ADDRESS=unix:path={RUNTIME}/bus; {s}"]


def unit_name(path):
    return subprocess.run(["systemd-escape", "-p", "--suffix=mount", path],
                          capture_output=True, text=True).stdout.strip()


def image_path(snap, rev, arm):
    if arm == "A0":
        return f"{PAYLOAD_DIR}/{snap}_{rev}.snap"
    # A9/A10 are built at their frozen pcluster and carry a _P<size> tag.
    # Prefer an untagged image if one exists; otherwise require exactly one
    # tagged image (a leftover sweep would be ambiguous and must be cleared).
    plain = f"{WORK}/{snap}/img/{arm}.img"
    if arm in ("A9", "A10") and not os.path.isfile(plain):
        tagged = sorted(glob.glob(f"{WORK}/{snap}/img/{arm}_P*.img"))
        if len(tagged) == 1:
            return tagged[0]
        if len(tagged) > 1:
            raise RuntimeError(
                f"{arm}: {len(tagged)} pcluster images for {snap} "
                f"({', '.join(os.path.basename(t) for t in tagged)}); "
                f"the frozen matrix needs exactly one")
    return plain


def mount_mode_for(opts, arm):
    """Per-arm mount mode: 'loop' or 'noloop' (erofs file-backed)."""
    return opts.mount_modes.get(arm, "loop")


def fstype(arm):
    return KINDS.get(arm, "erofs")


# ---------------------------------------------------------------- processes

def firefox_pids():
    pids = []
    for entry in os.listdir("/proc"):
        if not entry.isdigit():
            continue
        pid = int(entry)
        try:
            if os.stat(f"/proc/{pid}").st_uid != UID_:
                continue
            with open(f"/proc/{pid}/cmdline", "rb") as fh:
                cmdline = fh.read().replace(b"\0", b" ").decode("utf-8", "replace")
        except OSError:
            continue
        if "/snap/firefox/" in cmdline or "-contentproc" in cmdline:
            pids.append(pid)
    return pids


def kill_firefox(timeout=20.0):
    pids = firefox_pids()
    if not pids:
        return 0
    for pid in pids:
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not firefox_pids():
            return len(pids)
        time.sleep(0.1)
    for pid in firefox_pids():
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass
    time.sleep(0.5)
    left = firefox_pids()
    if left:
        raise RuntimeError(f"firefox survived SIGKILL: {left}")
    return len(pids)


def windows_now():
    p = subprocess.run(user_cmd(
        "timeout 5 gdbus call --session --dest org.gnome.Shell --object-path "
        "/org/gnome/Shell/Introspect --method org.gnome.Shell.Introspect.GetWindows"),
        capture_output=True, text=True)
    if p.returncode != 0:
        return None
    return p.stdout


def wait_no_firefox_window(timeout=20.0):
    """Wait until GetWindows reports no firefox window (stale-window guard)."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        out = windows_now()
        if out is None:
            return False
        if "firefox" not in out.lower():
            return True
        time.sleep(0.1)
    return False


# ------------------------------------------------------------------- mounts

def mounted_fs(path):
    out = run(["findmnt", "-no", "SOURCE,FSTYPE,OPTIONS", path]).stdout.strip()
    return out


def unmount_all_layers(path):
    """Drop every mount stacked on <path> (snapd can leave its own below)."""
    for _ in range(8):
        if run(["mountpoint", "-q", path]).returncode != 0:
            return
        subprocess.run(["umount", path], capture_output=True)


def discard_ns(snap="firefox"):
    """Drop the snap's mount namespace and wait for it to be really gone.

    snap-discard-ns must run *before* the images are swapped.  The namespace
    teardown is asynchronous (systemd stops run-snapd-ns-<snap>.mnt.mount and
    the snap mount units with LazyUnmount=yes), and if it lands after the
    swap it detaches the freshly mounted images."""
    ns = f"/run/snapd/ns/{snap}.mnt"
    unit = f"run-snapd-ns-{snap}.mnt.mount"
    p = subprocess.run(["/usr/lib/snapd/snap-discard-ns", snap],
                       capture_output=True, text=True)
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        stale = run(["mountpoint", "-q", ns]).returncode == 0
        active = run(["systemctl", "is-active", unit]).stdout.strip()
        if not stale and active not in ("active", "activating", "deactivating"):
            break
        time.sleep(0.05)
    time.sleep(0.2)
    stale = run(["mountpoint", "-q", ns]).returncode == 0
    if stale:
        subprocess.run(["umount", "-l", ns], capture_output=True)
        stale = run(["mountpoint", "-q", ns]).returncode == 0
    return p.returncode == 0 and not stale, p.stderr.strip()


def clean_stage():
    """Remove any staging mounts left behind by an earlier session.

    /mnt/data is a persistent disk, so a killed session can leave mounts (and
    directories hidden under them) behind; a stale staging entry makes a
    later bind mount resolve to the plain ext4 directory."""
    if run(["mountpoint", "-q", STAGE]).returncode == 0:
        out = run(["findmnt", "-R", "-n", "-o", "TARGET", STAGE]).stdout.split()
        for target in reversed(out):
            subprocess.run(["umount", "-l", target], capture_output=True)
    if os.path.isdir(STAGE):
        subprocess.run(["rm", "-rf", STAGE], capture_output=True)


def prepare_stage():
    """Make the staging area a private mount subtree.

    mount --move refuses to move a mount that lives under a shared parent
    ("moving a mount residing under a shared mount is unsupported"), and
    systemd makes / and its submounts shared by default."""
    os.makedirs(STAGE, exist_ok=True)
    if run(["mountpoint", "-q", STAGE]).returncode != 0:
        sh(f"mount --bind {STAGE} {STAGE}")
        sh(f"mount --make-private {STAGE}")


def stage_mounts(arm, mount_mode):
    """Mount every image of <arm> once under /mnt/data/bench-mounts/<arm>/<snap>.

    The run then *moves* those mounts onto /snap/<name>/<rev> (mount --move)
    and back, which is atomic: the path is never unmounted in between, so
    snapd/systemd never see a missing /snap/<name>/<rev> and cancel our work.
    Remounting in place was racy: systemd's mount-unit bookkeeping and
    snapd's per-launch snap-info scan both reacted to the gap and detached
    the fresh mounts (bench/README.md records the investigation)."""
    prepare_stage()
    fs = fstype(arm)
    noloop = fs == "erofs" and mount_mode == "noloop"
    for snap, rev in SNAPS:
        img = image_path(snap, rev, arm)
        if not os.path.isfile(img):
            raise RuntimeError(f"missing image {img}")
        stage = f"{STAGE}/{arm}/{snap}"
        os.makedirs(stage, exist_ok=True)
        if run(["mountpoint", "-q", stage]).returncode == 0:
            continue
        opts = "ro,nodev" + ("" if noloop else ",loop")
        sh(f"mount -t {fs} -o {opts} {img} {stage}")


def attach_arm(arm):
    """Bind the arm's staged mounts onto /snap/<name>/<rev>.

    A bind mount of the already-mounted staging path is atomic enough to
    avoid re-attaching the loop device for every run, and it keeps the
    image mounted at the staging path for the whole session."""
    for snap, rev in SNAPS:
        stage = f"{STAGE}/{arm}/{snap}"
        target = f"/snap/{snap}/{rev}"
        unmount_all_layers(target)
        sh(f"mount --bind {stage} {target}")


def detach_arm(arm):
    for snap, rev in SNAPS:
        unmount_all_layers(f"/snap/{snap}/{rev}")


def stop_store_units():
    """The snap mount units are pulled in at boot; stop them so the paths can
    be managed by the runner.  (systemctl mask fails: snapd's unit files live
    in /etc/systemd/system, so masking would need to replace the file.)"""
    for snap, rev in SNAPS:
        path = f"/snap/{snap}/{rev}"
        unit = unit_name(path)
        subprocess.run(["systemctl", "stop", unit], capture_output=True)
        # Masking needs --runtime: snapd's unit files live in
        # /etc/systemd/system, so a plain mask cannot replace them.  A runtime
        # mask in /run/systemd/system takes precedence while we manage the
        # paths ourselves.
        subprocess.run(["systemctl", "mask", "--runtime", unit],
                       capture_output=True)
        unmount_all_layers(path)
    # snapd's mount units are LazyUnmount=yes: the stop job created above can
    # complete minutes later and then detach whatever is mounted on the path.
    # Wait for every path to be really unmounted (and force it if needed) so
    # no stop job survives into the runs.
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        busy = [f"/snap/{n}/{r}" for n, r in SNAPS
                if run(["mountpoint", "-q", f"/snap/{n}/{r}"]).returncode == 0]
        if not busy:
            break
        for path in busy:
            subprocess.run(["umount", "-l", path], capture_output=True)
        time.sleep(0.2)
    time.sleep(0.5)


def restore_store():
    for snap, rev in SNAPS:
        path = f"/snap/{snap}/{rev}"
        unit = unit_name(path)
        unmount_all_layers(path)
        subprocess.run(["systemctl", "unmask", "--runtime", unit],
                       capture_output=True)
        subprocess.run(["systemctl", "start", unit], capture_output=True)
    subprocess.run(["systemctl", "daemon-reload"], capture_output=True)
    subprocess.run(["/usr/lib/snapd/snap-discard-ns", "firefox"], capture_output=True)


def verify_one(snap, rev, arm, mount_mode):
    """Return (cell, ok) for one /snap path, including stack depth."""
    fs = fstype(arm)
    noloop = fs == "erofs" and mount_mode == "noloop"
    target = f"/snap/{snap}/{rev}"
    img = image_path(snap, rev, arm)
    out = mounted_fs(target).replace("\t", " ")
    if not out:
        return "MISSING", False
    parts = out.split()
    src, got_fs = parts[0], parts[1]
    back = src if noloop else run(
        ["losetup", "-n", "-O", "BACK-FILE", src]).stdout.strip()
    depth = 0
    try:
        with open("/proc/self/mountinfo") as fh:
            depth = sum(1 for line in fh if f" {target} " in line)
    except OSError:
        pass
    ok = got_fs == fs and back == img and depth == 1
    return f"{got_fs}:{src}:{back}:depth{depth} {' '.join(parts[2:])}", ok


def verify_mounts(arm, mount_mode):
    """Check every /snap/<name>/<rev> is our image, mounted with the arm's
    filesystem.  findmnt reports the loop device, so the backing file comes
    from losetup."""
    fs = fstype(arm)
    noloop = fs == "erofs" and mount_mode == "noloop"
    cells, ok = {}, True
    _ = fs, noloop
    for snap, rev in SNAPS:
        cells[snap], one_ok = verify_one(snap, rev, arm, mount_mode)
        ok = ok and one_ok
    return cells, ok


def parse_mountinfo(lines):
    """Split mountinfo lines into {mnt, fstype, src} dicts."""
    entries = []
    for line in lines:
        fields = line.split()
        try:
            sep = fields.index("-")
        except ValueError:
            continue
        entries.append({"mnt": fields[4], "fstype": fields[sep + 1],
                        "src": fields[sep + 2]})
    return entries


def app_ns_verdict(entries, arm, mount_mode, backing):
    """Judge the four /snap mounts from an app-namespace mountinfo.

    `backing` maps every loop device seen in that namespace to its backing
    file (losetup BACK-FILE).  noloop: the source must be the image file and
    no loop device may be backed by it; loop: the source must be a loop
    device backed by the image.  Returns (compact_detail, ok).
    """
    fs = fstype(arm)
    noloop = fs == "erofs" and mount_mode == "noloop"
    detail, ok = [], True
    for snap, rev in SNAPS:
        img = image_path(snap, rev, arm)
        at = [e for e in entries if e["mnt"] == f"/snap/{snap}/{rev}"]
        if not at:
            detail.append(f"{snap}=absent")
            ok = False
            continue
        e = at[0]
        if noloop:
            good = (e["fstype"] == fs and e["src"] == img
                    and img not in backing.values())
            detail.append(f"{snap}={'file' if good else e['src']}")
        else:
            good = (e["fstype"] == fs and e["src"].startswith("/dev/loop")
                    and backing.get(e["src"]) == img)
            detail.append(f"{snap}={'loop' if good else e['src']}")
        ok = ok and good
    return ",".join(detail), ok


def app_mount_check(arm, mount_mode):
    """Verify the arm's mounts *inside the app's own mount namespace*.

    snap-confine runs the payload in a private mount namespace that inherits
    our mounts as bind mounts, so this is what the application actually
    sees.  See app_ns_verdict() for the rule.  Returns (detail, ok).
    """
    pids = firefox_pids()
    if not pids:
        return "no-firefox-pid", False
    try:
        with open(f"/proc/{pids[0]}/mountinfo") as fh:
            lines = fh.read().splitlines()
    except OSError as err:
        return f"unreadable:{err}", False
    entries = parse_mountinfo(lines)
    backing = {}
    for dev in {e["src"] for e in entries if e["src"].startswith("/dev/loop")}:
        backing[dev] = run(["losetup", "-n", "-O", "BACK-FILE", dev]).stdout.strip()
    return app_ns_verdict(entries, arm, mount_mode, backing)


# -------------------------------------------------------------- statistics

def diskstat(dev):
    with open(f"/sys/block/{dev}/stat") as fh:
        f = [int(x) for x in fh.read().split()]
    # fields: reads completed, reads merged, sectors read, ms reading, ...
    return {"reads": f[0], "sectors": f[2], "writes": f[4]}


def meminfo():
    want = ("Cached", "AnonPages", "Slab")
    out = {}
    with open("/proc/meminfo") as fh:
        for line in fh:
            k = line.split(":")[0]
            if k in want:
                out[k] = int(line.split()[1])
    return out


def cgroup_stats(path):
    """Read the run scope's cgroup v2 stats; returns {} if already gone."""
    base = "/sys/fs/cgroup" + path
    out = {}
    try:
        with open(f"{base}/cpu.stat") as fh:
            for line in fh:
                if line.startswith("usage_usec"):
                    out["cpu_usec"] = int(line.split()[1])
        with open(f"{base}/memory.peak") as fh:
            out["memory_peak_kb"] = int(fh.read().strip()) // 1024
        with open(f"{base}/io.stat") as fh:
            rbytes = 0
            for line in fh:
                for field in line.split():
                    if field.startswith("rbytes="):
                        rbytes += int(field.split("=")[1])
            out["io_rbytes"] = rbytes
    except OSError:
        pass
    return out


def firefox_scope():
    """Return (unit-name, cgroup-path) of the scope snapd put firefox in.

    It looks like /user.slice/user-1000.slice/user@1000.service/app.slice/
    snap.firefox.firefox-<uuid>.scope; snap-confine, the browser and its
    content processes all share it."""
    for pid in firefox_pids():
        try:
            with open(f"/proc/{pid}/cgroup") as fh:
                line = fh.read().strip().splitlines()[-1]
        except OSError:
            continue
        path = line.split(":", 2)[2]
        unit = path.rsplit("/", 1)[-1]
        if unit.startswith("snap.firefox"):
            return unit, path
    return None, None


# ---------------------------------------------------------- contention guard

def http_json(url, timeout=3.0):
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return json.loads(r.read().decode())


def gate_query(opts):
    """Ask the host sampler whether the host is quiet enough to start a run.

    Returns the host stats dict with the measured host/guest clock offset
    (t_host - t_guest, seconds) and RTT, or None if no URL answers.  The URL
    that worked last is tried first, so an unreachable alternative (the host
    firewall drops the bridge address) costs one attempt per session, not one
    per query.
    """
    urls = opts.gate_urls
    if opts._gate_base:
        urls = [opts._gate_base] + [u for u in urls if u != opts._gate_base]
    for base in urls:
        t1 = time.time()
        try:
            st = http_json(f"{base}/gate")
        except Exception:            # noqa: BLE001 - any transport error
            continue
        t4 = time.time()
        st["offset_s"] = st["now"] - (t1 + t4) / 2.0
        st["rtt_ms"] = (t4 - t1) * 1000.0
        st["base"] = base
        opts._gate_base = base
        return st
    return None


def gate_wait(opts):
    """Pre-registered pause before every run (warm-up runs included).

    Wait until host load1 < --max-host-load, the host CPU busy fraction over
    the previous 10 s < --max-host-busy, and the other-qemu CPU% averaged over
    the previous 10 s < --max-cotenant-pct; poll every --gate-poll seconds.
    Returns (waited_seconds, cotenant_waited_seconds, last_gate_stats).
    `cotenant_wait_s` attributes the poll intervals in which the co-tenant
    condition was one of the blocking reasons.  Raises GateAbort when one
    single wait exceeds --gate-max-wait (default 60 min, Step 3e).
    """
    t0 = time.monotonic()
    last = t0
    co_wait = 0.0
    misses = 0
    while True:
        st = gate_query(opts)
        now = time.monotonic()
        if st is None:
            misses += 1
            if misses >= 12:
                raise RuntimeError("host contention gate unreachable for 60 s")
        else:
            misses = 0
            if st.get("ok"):
                return now - t0, co_wait, st
            blocked = st.get("blocked_by") or []
            if "cotenant-qemu" in blocked:
                co_wait += now - last
            log(f"gate wait {now - t0:.0f}s ({', '.join(blocked) or '?'}): "
                f"load1 {st.get('load1')}, busy_10s {st.get('busy_10s')}, "
                f"other-qemu_10s {st.get('qemu_other_cpu_10s')}%")
        last = now
        waited = now - t0
        if waited > opts.gate_max_wait:
            raise GateAbort(
                f"contention gate waited {waited:.0f} s > "
                f"{opts.gate_max_wait:.0f} s (load1={st and st.get('load1')}, "
                f"busy_10s={st and st.get('busy_10s')}, "
                f"other_qemu_10s={st and st.get('qemu_other_cpu_10s')}, "
                f"blocked_by={st and st.get('blocked_by')})")
        time.sleep(opts.gate_poll)


def host_window(opts, since_epoch, until_epoch, offset_s=0.0):
    """Join the host sampler samples that overlap [since, until] (guest epoch)."""
    base = opts._gate_base
    if not base:
        return {"n": 0, "error": "no gate url"}
    since, until = since_epoch + offset_s, until_epoch + offset_s
    try:
        t1 = time.time()
        st = http_json(f"{base}/window?since={since:.6f}&until={until:.6f}")
        t4 = time.time()
    except Exception as err:         # noqa: BLE001
        return {"n": 0, "error": f"{type(err).__name__}: {err}"}
    st["rtt_ms"] = (t4 - t1) * 1000.0
    return st


def residency_status(opts):
    """Page residency of the RAM session's disk files (amendment 1a, (ii)).

    The host gate scans the session directory (data disk + OS chain) with
    fincore and mincore.  Returns the gate's JSON answer, or a {"ok": False,
    "error": ...} dict; the caller records it and only RAM sessions require
    a usable answer.
    """
    base = opts._gate_base
    if not base:
        return {"ok": False, "error": "no gate url"}
    try:
        return http_json(f"{base}/residency", timeout=120.0)
    except Exception as err:         # noqa: BLE001
        return {"ok": False, "error": f"{type(err).__name__}: {err}"}


def cpu_stat():
    """Aggregate /proc/stat cpu line: total CPU time and steal time (ticks)."""
    with open("/proc/stat") as fh:
        fields = [int(x) for x in fh.readline().split()[1:]]
    while len(fields) < 8:
        fields.append(0)
    return {"total": sum(fields[:8]), "steal": fields[7]}


def steal_fraction(a, b):
    """Steal share of guest CPU time between two cpu_stat() snapshots."""
    dt = b["total"] - a["total"]
    if dt <= 0:
        return None
    return (b["steal"] - a["steal"]) / dt


def cotenant_peak(hw):
    """Peak other-qemu CPU% among the host samples joined to a launch window."""
    if not hw or not hw.get("n"):
        return None
    vals = [s[3] for s in (hw.get("samples") or []) if len(s) > 3]
    if vals:
        return float(max(vals))
    return hw.get("max_qemu_other_cpu_pct")


def cotenant_exceeded(hw, max_pct):
    """True iff any host sample in the launch window has other qemu > max_pct.

    Step 3e pre-registration: such a run is valid=0 with reason `cotenant`.
    (The pre-run gate blocks on the 10 s *mean*, so a burst can start a run
    whose window still contains a sample above the threshold; this rule keeps
    the two checks distinct.)
    """
    peak = cotenant_peak(hw)
    return peak is not None and peak > max_pct


# ------------------------------------------------------------------- guards

# Step 6 amendment 1: guard validity is judged on a FIXED window from exec
# (the launcher's stamp), not on the whole launch window.  The old rule made
# the invalidation probability grow with launch duration, so slow arms were
# penalised more often than fast ones.
VALIDITY_WINDOW_S = 3.0
# Host MemAvailable floor for a valid run: 8 GiB, in KiB (Step 6 amendment 1a
# keeps this part of the `swap` reason: with the host swap file full, a
# low-memory host is when tmpfs pages start moving).
MIN_MEM_AVAILABLE_KB = 8 * 1024 * 1024


def swap_reasons(win, mem_floor_kb=MIN_MEM_AVAILABLE_KB,
                 residency_before=None, residency_after=None,
                 require_residency=False):
    """`swap` reasons (Step 6 amendment 1a; supersedes amendment 1).

    A run is invalid with reason `swap` iff any of:

    (i)   our own qemu process's VmSwap grew between the samples bracketing
          the run window (`win`, the whole run, not the 3 s guard window);
    (ii)  fincore/mincore found a non-resident page of our RAM-resident disk
          files (data disk + OS chain), measured before and after the run;
    (iii) host MemAvailable was below the pre-registered floor.

    Host-wide `pswpin`/`pswpout` is logged as a covariate and never
    invalidates a run: on this shared host cotenants keep swap busy almost
    continuously, while tmpfs and qemu pages stay put unless they are evicted.
    Missing fields count as missing host statistics, not as a pass.
    """
    if not win or not win.get("n"):
        return ["contention-host-stats-missing-swap-window"]
    reasons = []
    vms = win.get("our_vmswap_delta_kb")
    if vms is None:
        reasons.append("contention-host-stats-missing-vmswap")
    elif vms > 0:
        reasons.append(f"swap-vmswap-{vms}kB")
    for phase, res in (("before", residency_before),
                       ("after", residency_after)):
        n = residency_nonresident(res)
        if n is None:
            if require_residency:
                reasons.append(
                    f"contention-host-stats-missing-residency-{phase}")
        elif n > 0:
            reasons.append(f"swap-nonresident-{phase}-{n}")
    mem = win.get("min_mem_available_kb")
    if mem is None:
        reasons.append("contention-host-stats-missing-mem")
    elif mem < mem_floor_kb:
        reasons.append(f"swap-memavailable-{mem // 1024}MiB")
    return reasons


def residency_nonresident(res):
    """Non-resident page count from a /residency answer, or None."""
    if not isinstance(res, dict) or not res.get("ok"):
        return None
    n = res.get("nonresident_pages")
    return n if isinstance(n, int) else None


def guard_reasons(win, steal_frac, steal_max=0.05, busy_max=0.50,
                  cotenant_max=100.0, mem_floor_kb=MIN_MEM_AVAILABLE_KB,
                  swap_win=None, residency_before=None, residency_after=None,
                  require_residency=False):
    """Validity reasons for the fixed guard window (pure; unit-tested).

    `win` is the host sampler's /window join for exactly
    [exec, exec+VALIDITY_WINDOW_S] and `steal_frac` the guest steal share
    over the same interval.  Load1 is reported by the join but has never
    been a validity criterion (it is a pre-run gate, and the amendment does
    not define a threshold for it), so it is not listed here.

    The `swap` checks look at `swap_win` (the whole run) instead: a page
    swapped out at 4 s of a 6 s run must still invalidate it.
    """
    reasons = []
    if steal_frac is None:
        reasons.append("contention-steal-unknown")
    elif steal_frac > steal_max:
        reasons.append(f"contention-steal-{steal_frac:.3f}")
    if not win or not win.get("n"):
        reasons.append("contention-host-stats-missing")
    else:
        if win["mean_busy"] > busy_max:
            reasons.append(f"contention-host-busy-{win['mean_busy']:.2f}")
        if cotenant_exceeded(win, cotenant_max):
            reasons.append("cotenant")
    reasons.extend(swap_reasons(swap_win if swap_win is not None else win,
                                mem_floor_kb,
                                residency_before=residency_before,
                                residency_after=residency_after,
                                require_residency=require_residency))
    return reasons


def is_contention_reason(reason):
    """Reasons that make a production run replayable inside its block.

    `swap` joins `contention`/`cotenant`: it is a host-level invalidation,
    and the replacement rules (cap 50% of N) are unchanged by the amendment.
    """
    return ("contention" in reason or "cotenant" in reason
            or "swap" in reason)


def should_replace(row, warmup):
    """True iff a written production row must be replayed inside its block.

    Regression (Step 3e attempt 2): the scheduler compared the *int* row
    value against the string "0", so no row was ever replaced -- including in
    Steps 3c/3d, which happened not to have an invalid production row.  Keep
    this predicate pure and unit-tested.
    """
    try:
        valid = int(row.get("valid") or 0)
    except (TypeError, ValueError):
        valid = 0
    return (not warmup and valid == 0
            and is_contention_reason(str(row.get("invalid_reason") or "")))


def update_session_meta(meta, opts, replace_counts, idx):
    """Per-row session metadata written after every row (Step 3c/3e).

    Pure and side-effect free apart from mutating `meta`: it exists so a unit
    test can catch the undefined-name bug that aborted the first Step 3e
    attempt after its first row was written.
    """
    meta["last_run"] = idx
    meta["replacements"] = dict(replace_counts)
    meta["gate_waited_total_s"] = round(opts.gate_waited_total, 1)
    meta["cotenant_waited_total_s"] = round(opts.cotenant_waited_total, 1)
    meta["cotenant_waits"] = opts.cotenant_waits
    meta["gate_url_used"] = opts._gate_base
    return meta


# ------------------------------------------------------------------ profile

def restore_profile():
    if os.path.isdir(PROFILE):
        shutil.rmtree(PROFILE)
    sh(f"cp -a {TEMPLATE} {PROFILE}")
    sh(f"chown -R {USER}:{USER} {PROFILE}")


# -------------------------------------------------------------------- Xvfb

def ensure_xvfb():
    if os.path.exists(f"/tmp/.X11-unix/X{XVFB_DISPLAY[1:]}"):
        return True
    subprocess.run(["systemctl", f"--machine={USER}@.host", "--user", "stop",
                    "bench-xvfb.service"], capture_output=True)
    p = subprocess.run(
        ["systemd-run", "--user", f"--machine={USER}@.host", "--collect",
         "--unit=bench-xvfb", "--quiet",
         f"--setenv=DISPLAY={XVFB_DISPLAY}",
         "/usr/bin/Xvfb", XVFB_DISPLAY, "-screen", "0", "1920x1080x24",
         "-ac", "+extension", "GLX", "+render", "-noreset"],
        capture_output=True, text=True)
    if p.returncode != 0:
        log(f"Xvfb start failed: {p.stderr.strip()}")
        return False
    for _ in range(100):
        if os.path.exists(f"/tmp/.X11-unix/X{XVFB_DISPLAY[1:]}"):
            return True
        time.sleep(0.1)
    return False


# ------------------------------------------------------------------ launching

def launch_env(timer):
    env = {
        "XDG_RUNTIME_DIR": RUNTIME,
        "DBUS_SESSION_BUS_ADDRESS": f"unix:path={RUNTIME}/bus",
        "HOME": f"/home/{USER}",
        "USER": USER,
        "LOGNAME": USER,
        "SHELL": "/bin/bash",
        "PATH": "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin:/snap/bin",
    }
    if timer in ("introspect", "paired"):
        env["WAYLAND_DISPLAY"] = "wayland-0"
        env["XDG_SESSION_TYPE"] = "wayland"
    if timer == "paired":
        # Paired cross-check: firefox runs on the session's Xwayland, so both
        # timers observe the *same* display path; only the polling mechanism
        # differs.  Still exposed to Wayland-capable env? No: MOZ_ENABLE_WAYLAND
        # forces X11 (Xwayland), which is the point.
        env["DISPLAY"] = SESSION_DISPLAY
        env["MOZ_ENABLE_WAYLAND"] = "0"
        env["XDG_SESSION_TYPE"] = "x11"
        xa = xwayland_authority()
        if xa:
            env["XAUTHORITY"] = xa
    if timer == "xdotool":
        env["DISPLAY"] = XVFB_DISPLAY
        env["MOZ_ENABLE_WAYLAND"] = "0"
    return env


def launch_run(unit, stamp, timer):
    """Start the launcher in a transient systemd *user* scope.

    `systemd-run --user --machine=<user>@.host --scope` cannot work here: the
    user manager refuses to move the login-session process into the new scope
    ("Permission denied").  Running systemd-run as the user itself does work,
    so the command is written to a script and executed through su.
    """
    script = f"{BENCH}/launch-{unit}.sh"
    lines = ["#!/bin/bash", "set -euo pipefail"]
    lines += [f"export {k}={shlex.quote(v)}" for k, v in launch_env(timer).items()]
    # No systemd-run here: `snap run` re-executes itself into its own
    # snap.firefox.firefox-<uuid>.scope (snapd does that whenever it is not
    # already inside a scope), so an outer scope would only contain the
    # short-lived launcher.  The scope snapd creates is what we account.
    lines.append(f"exec /bin/bash {LAUNCHER} {stamp} {PROFILE}")
    with open(script, "w") as fh:
        fh.write("\n".join(lines) + "\n")
    os.chmod(script, 0o755)
    shutil.chown(script, USER, USER)
    return subprocess.Popen(
        ["su", "-s", "/bin/bash", USER, "-c",
         f"export XDG_RUNTIME_DIR={RUNTIME}; exec {script}"],
        stdout=open(f"{BENCH}/launch-{unit}.log", "w"),
        stderr=subprocess.STDOUT)


def timer_introspect(stamp, timeout=120.0):
    """Start the poller as the desktop user, return its JSON result."""
    out = stamp + ".window.json"
    if os.path.exists(out):
        os.unlink(out)
    p = subprocess.Popen(
        user_cmd(f"python3 {POLLER} --out {out} --timeout {max(timeout - 5, 5)} --interval-ms 5"),
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return p, out


# --------------------------------------------------------- paired X11 timer

def xwayland_authority():
    """Xauthority file mutter passed to Xwayland (needed to connect as user)."""
    files = sorted(glob.glob(f"{RUNTIME}/.mutter-Xwaylandauth.*"))
    return files[-1] if files else None


def x11_env():
    env = {"DISPLAY": SESSION_DISPLAY, "PATH": "/usr/bin:/bin"}
    xa = xwayland_authority()
    if xa:
        env["XAUTHORITY"] = xa
    return env


def x11_poll_start(stamp, timer, timeout=120.0):
    """Start the tight-poll X11 waiter *before* the launch (Step 3c).

    Runs as the desktop user against the session's Xwayland (paired timer) or
    the Xvfb display (xdotool timer); it is polling before the launcher writes
    the stamp, and it writes its own CLOCK_MONOTONIC timestamp, exactly like
    the Introspect poller -- so both timers share one start stamp.
    """
    out = stamp + ".x11.json"
    try:
        os.unlink(out)
    except OSError:
        pass
    env = x11_env() if timer == "paired" else {"DISPLAY": XVFB_DISPLAY,
                                               "PATH": "/usr/bin:/bin"}
    inner = " ".join(f"{k}={shlex.quote(v)}" for k, v in env.items())
    return subprocess.Popen(
        ["su", "-s", "/bin/bash", USER, "-c",
         f"export {inner}; exec python3 {X11_POLLER} --out {out} "
         f"--timeout {timeout} --interval-ms 5"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL), out


def x11_poll_read(proc, out, timeout=120.0):
    """Wait for the X11 poller and return its JSON result (or None)."""
    try:
        proc.wait(timeout=timeout + 15)
    except subprocess.TimeoutExpired:
        proc.kill()
    try:
        with open(out) as fh:
            return json.load(fh)
    except OSError:
        return None


def check_session_x11():
    """Prove xdotool can talk to the session's Xwayland before scheduling.

    `xdotool search` exits 1 when no X11 client windows exist yet (the normal
    state before the first forced-X11 launch), so the connection itself is
    checked with `getdisplaygeometry`, which needs no window.
    """
    env = x11_env()
    inner = " ".join(f"{k}={shlex.quote(v)}" for k, v in env.items())
    p = subprocess.run(["su", "-s", "/bin/bash", USER, "-c",
                        f"export {inner}; exec xdotool getdisplaygeometry"],
                       capture_output=True, text=True, timeout=30)
    return p.returncode == 0 and bool(p.stdout.strip()), p


# ---------------------------------------------------------------- guest noise

NOISE_UNITS = (
    "snapd.refresh", "apt-daily", "apt-", "packagekit", "fwupd",
    "tracker-", "localsearch", "update-notifier", "gnome-software",
    "evolution", "goa-", "ua-timer", "unattended-upgrades",
    "motd-news", "man-db", "e2scrub", "apport", "snapd.snap-repair",
)


def running_units(scope):
    if scope == "system":
        cmd = ["systemctl", "list-units", "--state=running", "--no-legend",
               "--plain", "--no-pager"]
    else:
        cmd = ["systemctl", "--user", f"--machine={USER}@.host",
               "list-units", "--state=running", "--no-legend", "--plain",
               "--no-pager"]
    p = subprocess.run(cmd, capture_output=True, text=True)
    units = []
    for line in p.stdout.splitlines():
        parts = line.split()
        if parts:
            units.append(parts[0])
    return units, p.stderr.strip()


def cpu_deltas(seconds=10.0):
    """Top CPU consumers over <seconds> from /proc/<pid>/stat."""
    def snap():
        out = {}
        for entry in os.listdir("/proc"):
            if not entry.isdigit():
                continue
            try:
                with open(f"/proc/{entry}/stat") as fh:
                    data = fh.read()
                with open(f"/proc/{entry}/comm") as fh:
                    comm = fh.read().strip()
                fields = data.rsplit(")", 1)[1].split()
                out[entry] = (comm, int(fields[11]) + int(fields[12]))
            except (OSError, IndexError):
                continue
        return out

    a = snap()
    hz = os.sysconf("SC_CLK_TCK")
    time.sleep(seconds)
    b = snap()
    rows = []
    for pid, (comm, ticks) in b.items():
        if pid in a:
            delta = ticks - a[pid][1]
            if delta > 0:
                rows.append({"pid": int(pid), "comm": comm,
                             "cpu_pct": round(100.0 * delta / hz / seconds, 1)})
    rows.sort(key=lambda r: -r["cpu_pct"])
    return rows[:12]


def noise_audit(tag, seconds=10.0):
    """Record running units and CPU consumers; flag known-noise units.

    Pre-registered (bench/README.md, Step 3b change 3): run before the session
    and record the result.  Anything from NOISE_UNITS that is active is a
    finding to be masked in prep-guest.sh, not silently ignored.
    """
    sys_units, sys_err = running_units("system")
    user_units, user_err = running_units("user")
    top = cpu_deltas(seconds)
    active = sys_units + user_units
    unexpected = sorted({u for u in active
                         if any(u.startswith(p) for p in NOISE_UNITS)})
    report = {
        "tag": tag,
        "time": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "uptime_s": float(open("/proc/uptime").read().split()[0]),
        "loadavg": open("/proc/loadavg").read().split()[0:3],
        "system_units_running": sys_units,
        "user_units_running": user_units,
        "unexpected_noise_units": unexpected,
        "top_cpu_over_s": seconds,
        "top_cpu": top,
        "stderr": {"system": sys_err, "user": user_err},
    }
    path = f"/mnt/data/bench/noise-{tag}.json"
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as fh:
        json.dump(report, fh, indent=1)
    log(f"noise audit: {len(sys_units)} system + {len(user_units)} user units "
        f"running; unexpected={unexpected or 'none'}; top cpu="
        f"{[(r['comm'], r['cpu_pct']) for r in top[:5]]}")
    return report, path


def stop_scope(unit):
    kill_firefox(15)


# --------------------------------------------------------------------- rows

def run_one(opts, idx, block, arm, pos, order_total, timer="introspect",
            warmup=False, replacement=False):
    unit = f"bench-{idx}"
    stamp = f"{BENCH}/stamp-{idx}"
    for suffix in ("", ".cgroup", ".window.json", ".x11.json"):
        try:
            os.unlink(stamp + suffix)
        except OSError:
            pass
    row = {c: "" for c in COLUMNS}
    mm = mount_mode_for(opts, arm)
    row.update(run=idx, block=block, arm=arm, mode=opts.mode,
               mount_mode=mm, timer=timer, arm_pos=pos,
               warmup=int(bool(warmup)), replacement=int(bool(replacement)),
               profile=opts.profile)
    invalid = []

    kill_firefox()
    if timer in ("introspect", "paired") and not wait_no_firefox_window():
        invalid.append("stale-firefox-window")
    ns_ok, ns_err = discard_ns()
    if not ns_ok:
        invalid.append("ns-stale" + (f":{ns_err}" if ns_err else ""))
    if opts._prev_arm and opts._prev_arm != arm:
        detach_arm(opts._prev_arm)
    stage_mounts(arm, mm)
    attach_arm(arm)
    opts._prev_arm = arm
    cells, mount_ok = verify_mounts(arm, mm)
    row.update(fs_firefox=cells["firefox"],
               fs_gnome_core26=cells["gnome-core26"],
               fs_gtk_common_themes=cells["gtk-common-themes"],
               fs_mesa_2604=cells["mesa-2604"])
    if not mount_ok:
        invalid.append("mount-mismatch")
    restore_profile()

    # Step 3c contention guard, part (b): pause before every run (warm-up
    # included) until the host is quiet, and record the wait in the row.  It
    # sits directly before the cold-cache drop so the measurement starts as
    # soon as the gate opens.
    wait_s, cotenant_wait_s, gate_st = gate_wait(opts)
    row["wait_s"] = f"{wait_s:.1f}"
    row["cotenant_wait_s"] = f"{cotenant_wait_s:.1f}"
    opts.gate_waited_total += wait_s
    opts.cotenant_waited_total += cotenant_wait_s
    if cotenant_wait_s > 0:
        opts.cotenant_waits += 1

    if opts.mode == "cold":
        sh("sync; echo 3 > /proc/sys/vm/drop_caches")

    # Step 6 amendment 1a (ii): page residency of our RAM session's disk files
    # immediately before the run.  Two cheap host-side scans; they sit after
    # the cache drop so they cannot touch the page cache the run will read.
    res_before = residency_status(opts)
    row["swap_residency_method"] = (res_before or {}).get("method", "")
    row["swap_nonresident_before"] = residency_nonresident(res_before)

    d0, o0, m0 = diskstat(DATA_DISK), diskstat(OS_DISK), meminfo()
    s0 = cpu_stat()
    row["uptime_s"] = f"{float(open('/proc/uptime').read().split()[0]):.2f}"
    row["t_settle_load"] = open("/proc/loadavg").read().split()[0]

    poller, poll_out = (None, None)
    xproc, xout = (None, None)
    if timer in ("introspect", "paired"):
        poller, poll_out = timer_introspect(stamp, opts.window_timeout)
        time.sleep(0.05)  # let the poller connect before the launch
    if timer in ("xdotool", "paired"):
        xproc, xout = x11_poll_start(stamp, timer, opts.window_timeout)
        time.sleep(0.05)  # the X11 poller must be polling already
    t_spawn = time.monotonic()
    proc = launch_run(unit, stamp, timer)
    found = False
    t_window = None
    t_xdot = None
    polls = ""
    x11_polls = x11_period = ""
    # the launcher writes the stamp within milliseconds; never block on the
    # launcher process itself (it lives as long as firefox does)
    deadline = time.monotonic() + 10
    while not os.path.exists(stamp) and time.monotonic() < deadline:
        time.sleep(0.005)
    t_stamp = None
    if os.path.exists(stamp):
        with open(stamp) as fh:
            t_stamp = int(fh.read().strip()) / 1e9

    # Step 6 amendment 1: the contention/cotenant/steal/swap guard is judged
    # on a fixed 3 s window from exec.  Sample the guest CPU counters and ask
    # the host sampler for that window as soon as it has closed; a run whose
    # launch completes sooner sleeps out the remainder, a slower one queries
    # the (already complete) window late - the window itself never grows.
    s_guard = None
    hw = None
    offset = 0.0
    epoch_stamp = None
    if t_stamp is not None:
        if gate_st:
            offset = gate_st.get("offset_s", 0.0)
        t_now_mono, t_now_epoch = time.monotonic(), time.time()
        epoch_stamp = t_now_epoch - (t_now_mono - t_stamp)
        delay = (t_stamp + VALIDITY_WINDOW_S) - time.monotonic()
        if delay > 0:
            time.sleep(delay)
        s_guard = cpu_stat()
    if timer in ("introspect", "paired"):
        try:
            poller.wait(timeout=opts.window_timeout + 15)
        except subprocess.TimeoutExpired:
            poller.kill()
        if os.path.exists(poll_out):
            with open(poll_out) as fh:
                res = json.load(fh)
            found = bool(res.get("found"))
            t_window = res.get("t_monotonic")
            polls = res.get("polls", "")
    if timer in ("xdotool", "paired"):
        res = x11_poll_read(xproc, xout, opts.window_timeout)
        if res:
            t_xdot = res.get("t_monotonic")
            x11_polls = res.get("polls", "")
            x11_period = res.get("period_ms") if res.get("period_ms") else ""
            if timer == "xdotool":
                found = bool(res.get("found"))
                t_window = t_xdot
    t_detect = time.monotonic()
    s1 = cpu_stat()
    d1, o1, m1 = diskstat(DATA_DISK), diskstat(OS_DISK), meminfo()
    # amendment 1a (ii): residency after the run (outside the measured window)
    res_after = residency_status(opts)
    row["swap_nonresident_after"] = residency_nonresident(res_after)
    # What the application's own mount namespace sees (Step 6: proves the
    # file-backed arms really have no loop device).  Taken after the measured
    # window so it cannot disturb it.
    app_ns, app_ns_ok = app_mount_check(arm, mm)
    row["app_ns"] = app_ns
    row["app_ns_ok"] = int(app_ns_ok)
    if not app_ns_ok:
        invalid.append("app-ns-mismatch")

    cg_unit, cgpath = firefox_scope()
    cg = cgroup_stats(cgpath) if cgpath else {}

    launch_ms = t_intro = t_xd = ""
    if t_stamp is not None:
        if t_window is not None:
            t_intro = f"{(t_window - t_stamp) * 1000:.1f}"
        if t_xdot is not None:
            t_xd = f"{(t_xdot - t_stamp) * 1000:.1f}"
    primary = t_intro if timer in ("introspect", "paired") else t_xd
    if found and primary != "":
        launch_ms = primary
    elif not found:
        invalid.append("no-window")
    if timer == "paired" and t_xd == "":
        # xdotool never saw a window.  Pre-declared: the run stays valid (the
        # primary timer measured it); the paired comparison simply has no
        # second value for this run.
        row["note"] = (row["note"] + ";" if row["note"] else "") + \
            "xdotool-missing"

    # (c) guest steal, fixed 3 s guard window from exec (Step 6 amendment 1)
    frac = steal_fraction(s0, s_guard) if s_guard is not None else None
    row["steal_frac"] = "" if frac is None else f"{frac:.4f}"
    # the pre-amendment value over the whole launch window: information only
    frac_launch = steal_fraction(s0, s1)
    row["steal_frac_launch"] = "" if frac_launch is None else f"{frac_launch:.4f}"
    row["validity_window_s"] = f"{VALIDITY_WINDOW_S:.1f}"
    if gate_st:
        row["host_clock_offset_ms"] = f"{1000.0 * offset:.1f}"

    # (c) host sampler stats joined to the SAME fixed window (guest -> host
    # clock offset measured on the gate query just before this run; the
    # stamp is CLOCK_MONOTONIC, converted to guest epoch via monotonic now).
    # Queried after the launch so the sampler's samples for the whole 3 s
    # window exist; the window bounds never follow the (possibly longer)
    # launch.
    if epoch_stamp is not None:
        hw = host_window(opts, epoch_stamp,
                         epoch_stamp + VALIDITY_WINDOW_S, offset)
    if hw and hw.get("n"):
        row["host_load1_max"] = f"{hw['max_load1']:.2f}"
        row["host_busy_mean"] = f"{hw['mean_busy']:.3f}"
        row["host_qemu_other_cpu_pct"] = f"{hw['mean_qemu_other_cpu_pct']:.1f}"
        peak = cotenant_peak(hw)
        row["host_qemu_other_cpu_max"] = "" if peak is None else f"{peak:.1f}"
    else:
        err = (hw or {}).get("error", "no samples")
        row["note"] = (row["note"] + ";" if row["note"] else "") + \
            f"host-stats-missing:{err}"

    # amendment 1a (i)/(iii): our qemu's VmSwap and host memory over the WHOLE
    # run window (exec -> last counter snapshot), so a page swapped out at
    # 4 s of a 6 s run still invalidates it.  Host-wide pswpin/pswpout are
    # recorded here as covariates only.
    swap_win = None
    if epoch_stamp is not None:
        swap_win = host_window(opts, epoch_stamp,
                               epoch_stamp + (t_detect - t_stamp), offset)
    if swap_win and swap_win.get("n"):
        for col, key in (("host_vmswap_delta_kb", "our_vmswap_delta_kb"),
                         ("host_pswpin_delta", "pswpin_delta"),
                         ("host_pswpout_delta", "pswpout_delta"),
                         ("host_mem_available_min_kb",
                          "min_mem_available_kb")):
            val = swap_win.get(key)
            row[col] = "" if val is None else val

    # (d) validity: contention/cotenant in the fixed guard window and the
    # amendment-1a swap conditions invalidate a run; it is kept in the CSV and
    # replayed in the same block.
    invalid.extend(guard_reasons(
        hw, frac, steal_max=opts.steal_max, busy_max=opts.max_host_busy,
        cotenant_max=opts.max_cotenant_pct, swap_win=swap_win,
        residency_before=res_before, residency_after=res_after,
        require_residency=(opts.storage == "ram")))

    row.update(
        launch_ms=launch_ms, t_introspect_ms=t_intro, t_xdotool_ms=t_xd,
        window_found=int(found), polls=polls, x11_polls=x11_polls,
        x11_period_ms=x11_period,
        data_sectors_read=d1["sectors"] - d0["sectors"],
        data_reads=d1["reads"] - d0["reads"],
        os_sectors_read=o1["sectors"] - o0["sectors"],
        os_reads=o1["reads"] - o0["reads"],
        cgroup_unit=cg_unit or "",
        cgroup_cpu_usec=cg.get("cpu_usec", ""),
        cgroup_memory_peak_kb=cg.get("memory_peak_kb", ""),
        cgroup_io_rbytes=cg.get("io_rbytes", ""),
        mem_cached_before_kb=m0["Cached"], mem_cached_after_kb=m1["Cached"],
        mem_anon_before_kb=m0["AnonPages"], mem_anon_after_kb=m1["AnonPages"],
        mem_slab_before_kb=m0["Slab"], mem_slab_after_kb=m1["Slab"],
    )

    _cells_after, stable = verify_mounts(arm, mm)
    row["mounts_stable"] = int(stable)
    if not stable:
        invalid.append("mount-changed-during-run")
    stop_scope(unit)

    sectors = row["data_sectors_read"]
    if opts.mode == "cold" and sectors < opts.cold_min_sectors:
        invalid.append(f"cold-read-{sectors}")
    if opts.mode == "warm" and sectors > opts.warm_max_sectors:
        invalid.append(f"warm-read-{sectors}")
    time.sleep(opts.interrun_seconds)
    row["valid"] = int(not invalid)
    row["invalid_reason"] = ";".join(invalid)
    if opts.note:
        row["note"] = (row["note"] + ";" if row["note"] else "") + opts.note
    log(f"run {idx} block {block} {arm} {opts.mode} {timer} mount={mm}"
        f"{' replacement' if replacement else ''}"
        f"{' warmup' if warmup else ''}: {launch_ms} ms, "
        f"data {row['data_sectors_read']} sectors, wait {row['wait_s']} s "
        f"(cotenant {row['cotenant_wait_s']} s), "
        f"steal {row['steal_frac']} (launch {row['steal_frac_launch']}), "
        f"host load1max {row['host_load1_max']} "
        f"busy {row['host_busy_mean']}, other-qemu "
        f"{row['host_qemu_other_cpu_pct']}/{row['host_qemu_other_cpu_max']}%, "
        f"vmswap +{row['host_vmswap_delta_kb']} KiB, nonresident "
        f"{row['swap_nonresident_before']}/{row['swap_nonresident_after']}, "
        f"host swap in/out {row['host_pswpin_delta']}/{row['host_pswpout_delta']} "
        f"(covariate only) memavail {row['host_mem_available_min_kb']} KiB, "
        f"valid={row['valid']} {row['invalid_reason']}"
        + (f" (spawn->window {1000*(t_window - t_spawn):.0f} ms incl. scope)"
           if t_window else " (window not found)"))
    return row


def parse_mount_modes(spec, arms):
    """Resolve --mount-mode into a per-arm map.

    Accepts a single mode for every arm (`loop` or `noloop`) or an explicit
    per-arm map such as `A0:loop,A1:loop,A4:noloop,A9:noloop,A10:noloop`.
    Session F needs the mixed form: A0/A1 through a loop device, the erofs
    arms file-backed, so one global switch is not enough.
    """
    if ":" not in spec:
        if spec not in ("loop", "noloop"):
            raise SystemExit(f"unknown mount mode {spec!r}")
        return {a: spec for a in arms}
    modes = {}
    for part in spec.split(","):
        arm, sep, mode = part.partition(":")
        if not sep or not arm or mode not in ("loop", "noloop"):
            raise SystemExit(f"bad --mount-mode entry {part!r}")
        if arm not in arms:
            raise SystemExit(f"--mount-mode names arm {arm} not in --arms")
        modes[arm] = mode
    for arm in arms:
        modes.setdefault(arm, "loop")
    return modes


def validate_mount_modes(modes):
    """Reject noloop on a format that cannot be mounted file-backed."""
    for arm, mode in modes.items():
        if mode == "noloop" and fstype(arm) != "erofs":
            raise SystemExit(f"mount mode noloop is only defined for erofs arms "
                             f"({arm} is {fstype(arm)}: squashfs needs a loop "
                             f"device)")
    return modes


def schedule(args, arms, n_per_block, mode):
    """cold: n blocks, arm order shuffled within each block.
    warm: arms shuffled, then (warmup + n) consecutive runs per arm, the
    first --warmup of each arm's block flagged warmup=1 as priming runs, so
    every production warm run follows a run of the same arm.

    Step 3b warm-up (pre-registered): warm-up runs are recorded like any
    other run but flagged warmup=1 and excluded from analysis.  Schedule
    points carry the flag so the plan in meta.json states the exclusion
    before the data exists.

    Step 3c (pre-registered) extends the cold schedule with contention
    replacements: a production run invalidated by the contention guard is
    retried at the end of the *same* block, and the replacement count per arm
    is capped at --max-replace-frac * n (else the session aborts)."""
    rng = random.Random(args.seed)
    plan = []
    order = arms[:]
    rng.shuffle(order)
    if mode == "cold":
        for block in range(1, n_per_block + 1):
            order = arms[:]
            rng.shuffle(order)
            for pos, arm in enumerate(order, 1):
                plan.append((block, arm, pos, block <= args.warmup))
    else:
        for block, arm in enumerate(order, 1):
            for pos in range(1, args.warmup + n_per_block + 1):
                plan.append((block, arm, pos, pos <= args.warmup))
    return plan


def cold_blocks(args, arms, n_blocks):
    """Cold schedule as blocks, so replacements can append inside a block."""
    rng = random.Random(args.seed)
    blocks = []
    for block in range(1, n_blocks + 1):
        order = arms[:]
        rng.shuffle(order)
        blocks.append({"block": block, "order": order,
                       "warmup": block <= args.warmup})
    return blocks


def wait_settled(opts):
    deadline = time.monotonic() + 300
    while time.monotonic() < deadline:
        bus = f"{RUNTIME}/bus"
        if os.path.exists(bus):
            out = windows_now()
            if out is not None:
                break
        time.sleep(2)
    else:
        raise RuntimeError("desktop session never became ready")
    log("session bus answers Introspect; waiting for load to fall")
    deadline = time.monotonic() + 300
    while time.monotonic() < deadline:
        load1 = float(open("/proc/loadavg").read().split()[0])
        if load1 <= opts.settle_load:
            break
        time.sleep(2)
    time.sleep(opts.settle_seconds)
    log(f"settled (load {open('/proc/loadavg').read().split()[0]}, "
        f"+{opts.settle_seconds}s)")


def sha256(path):
    h = __import__("hashlib").sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--arms", default="A0,A1,A1b,A4")
    ap.add_argument("--n", type=int, default=3, help="runs per arm per block")
    ap.add_argument("--mode", choices=["cold", "warm"], default="cold")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--timer", default="introspect",
                    help="introspect, xdotool, paired, or introspect,xdotool "
                         "to alternate the timer on every run (cross-check); "
                         "paired launches on the session's Xwayland and polls "
                         "both timers concurrently")
    ap.add_argument("--mount-mode", default="loop",
                    help="loop (every arm through a loop device), noloop "
                         "(erofs file-backed, no loop), or a per-arm map such "
                         "as A0:loop,A1:loop,A4:noloop,A9:noloop,A10:noloop")
    ap.add_argument("--warmup", type=int, default=0,
                    help="recorded, excluded runs: cold = leading blocks, "
                         "warm = leading runs of every arm block (priming); "
                         "warm mode requires at least 1")
    ap.add_argument("--profile", default="normal",
                    help="host I/O profile this session runs under "
                         "(normal|throttle); recorded per row")
    ap.add_argument("--storage", default="nvme", choices=("ram", "nvme"),
                    help="where the data disk and OS chain live: ram = "
                         "tmpfs session, so the amendment-1a residency check "
                         "is required; nvme = source-of-truth disk, no "
                         "residency check")
    ap.add_argument("--out", default="/mnt/data/bench/runs.csv")
    ap.add_argument("--meta", default="/mnt/data/bench/meta.json")
    ap.add_argument("--cold-min-sectors", type=int, default=10000)
    ap.add_argument("--warm-max-sectors", type=int, default=2048)
    ap.add_argument("--settle-load", type=float, default=0.8)
    ap.add_argument("--settle-seconds", type=float, default=20.0)
    ap.add_argument("--window-timeout", type=float, default=120.0)
    ap.add_argument("--interrun-seconds", type=float, default=5.0)
    ap.add_argument("--note", default="")
    ap.add_argument("--no-restore", action="store_true")
    ap.add_argument("--no-settle", action="store_true")
    ap.add_argument("--host-meta", default="", help="path to host metadata JSON")
    # Step 3c contention guard (pre-registered defaults)
    ap.add_argument("--gate-urls",
                    default="http://%s:18081,http://127.0.0.1:18081"
                    % os.environ.get("EROFS_SNAPS_HOST_IP", "10.0.2.2"),
                    help="host sampler endpoints, tried in order")
    ap.add_argument("--gate-poll", type=float, default=5.0)
    ap.add_argument("--gate-max-wait", type=float, default=3600.0,
                    help="abort the session if one pre-run wait exceeds this "
                         "(Step 3e: 60 min)")
    ap.add_argument("--max-host-load", type=float, default=16.0)
    ap.add_argument("--max-host-busy", type=float, default=0.50)
    ap.add_argument("--max-cotenant-pct", type=float, default=100.0,
                    help="a launch window whose other-qemu peak exceeds this "
                         "makes the run valid=0 (reason cotenant)")
    ap.add_argument("--steal-max", type=float, default=0.05)
    ap.add_argument("--max-replace-frac", type=float, default=0.5,
                    help="cap on contention replacements per arm, as a "
                         "fraction of --n (abort above it)")
    args = ap.parse_args()

    arms = [a.strip() for a in args.arms.split(",") if a.strip()]
    timers = [t.strip() for t in args.timer.split(",") if t.strip()]
    for t in timers:
        if t not in ("introspect", "xdotool", "paired"):
            sys.exit(f"unknown timer {t}")
    args.timer = timers[0]
    args.mount_modes = validate_mount_modes(
        parse_mount_modes(args.mount_mode, arms))
    args._prev_arm = None
    args._gate_base = None
    args.gate_urls = [u.strip() for u in args.gate_urls.split(",") if u.strip()]
    args.gate_waited_total = 0.0
    args.cotenant_waited_total = 0.0
    args.cotenant_waits = 0
    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    os.makedirs(f"{BENCH}", exist_ok=True)
    stage_helpers()
    # The contention gate is mandatory: fail before any run if the host
    # sampler is unreachable on every configured endpoint.
    st = gate_query(args)
    if st is None:
        sys.exit(f"host contention gate unreachable on {args.gate_urls}; "
                 f"refusing to collect unguarded data")
    log(f"host gate ok via {args._gate_base}: load1 {st['load1']}, "
        f"busy_10s {st['busy_10s']}, "
        f"other-qemu_10s {st.get('qemu_other_cpu_10s')}%, "
        f"clock offset {1000 * st.get('offset_s', 0):+.1f} ms")
    if "xdotool" in timers and not ensure_xvfb():
        sys.exit("xdotool timer needs an Xvfb display")
    if timers == ["paired"] or "paired" in timers:
        ok, p = check_session_x11()
        if not ok:
            sys.exit(f"paired timer needs the session's Xwayland "
                     f"({SESSION_DISPLAY}): {p.returncode} {p.stderr.strip()}")

    log(f"preparing: arms={arms} n={args.n} mode={args.mode} seed={args.seed} "
        f"timer={','.join(timers)} mount={args.mount_mode}")
    clean_stage()
    stop_store_units()
    kill_firefox()
    if not args.no_settle:
        wait_settled(args)
        kill_firefox()

    # Pre-declared warm-up count: leading *blocks* in cold mode, leading
    # *runs* in warm mode (a warm block is an arm, so blocks would be wrong).
    if args.mode == "cold":
        blocks = cold_blocks(args, arms, args.warmup + args.n)
        plan = [(b["block"], a, i + 1, b["warmup"]) for b in blocks
                for i, a in enumerate(b["order"])]
        warm_runs = args.warmup * len(arms)
    else:
        # Warm mode: one block per arm.  Its first --warmup runs are priming
        # runs (warmup=1, excluded); they are required so that every
        # production warm run follows a same-arm run (pre-registered 3b rule).
        if args.warmup < 1:
            sys.exit("warm mode needs --warmup >= 1: every warm run must be "
                     "preceded by a same-arm priming run")
        blocks = None
        plan = schedule(args, arms, args.n, args.mode)
        warm_runs = args.warmup * len(arms)
    replace_cap = int(args.max_replace_frac * args.n)
    meta = {
        "mode": args.mode, "arms": arms, "n": args.n, "seed": args.seed,
        "timer": ",".join(timers),
        "mount_mode": args.mount_mode, "mount_modes": args.mount_modes,
        "warmup": args.warmup, "warmup_runs": warm_runs,
        "warmup_excluded_from_analysis": warm_runs > 0,
        "warmup_note": "cold: leading blocks; warm: leading runs of each "
                       "arm block (same-arm priming). Both are excluded.",
        "profile": args.profile,
        "storage": args.storage,
        "cold_min_sectors": args.cold_min_sectors,
        "warm_max_sectors": args.warm_max_sectors,
        "settle_load": args.settle_load, "settle_seconds": args.settle_seconds,
        "schedule": [{"block": b, "arm": a, "pos": p, "warmup": int(w)}
                     for b, a, p, w in plan],
        "contention_guard": {
            "sampler": "bench/host-gate.py, 1 Hz",
            "max_host_load1": args.max_host_load,
            "max_host_busy_10s": args.max_host_busy,
            "gate_poll_s": args.gate_poll,
            "gate_max_wait_s": args.gate_max_wait,
            "steal_max_frac": args.steal_max,
            "max_qemu_other_cpu_pct_10s_mean": args.max_cotenant_pct,
            "validity_window_s": VALIDITY_WINDOW_S,
            "validity_window": "FIXED 3 s from exec (launcher stamp), not the "
                               "whole launch window (Step 6 amendment 1)",
            "cotenant_invalidates_run": "any joined host sample in the fixed "
                                        "guard window with "
                                        "host_qemu_other_cpu_pct > "
                                        "max_qemu_other_cpu_pct_10s_mean "
                                        "gives valid=0 reason cotenant",
            "swap": "invalid iff (i) our own qemu's VmSwap grows between the "
                    "samples bracketing the run window, or (ii) fincore/"
                    "mincore reports a non-resident page of the RAM session's "
                    "disk files (data disk + OS chain), measured before and "
                    "after the run, or (iii) host MemAvailable < "
                    f"{MIN_MEM_AVAILABLE_KB // 1024} MiB (Step 6 amendment "
                    "1a); host-wide pswpin/pswpout are covariates only",
            "invalidates_run": "steal_frac (fixed guard window) > steal_max "
                               "OR host busy in the guard window > "
                               "max_host_busy OR other-qemu peak in the guard "
                               "window > max_qemu_other_cpu_pct_10s_mean OR "
                               "the amendment-1a swap conditions (our VmSwap "
                               "growth, non-resident ramdisk page, "
                               "MemAvailable < 8 GiB)",
            "load1": "reported per row (host_load1_max); never a validity "
                     "criterion, only the pre-run gate",
            "replacement": "contention/cotenant/swap-invalid production runs "
                           "are retried at the end of the same block",
            "replacement_cap_frac": args.max_replace_frac,
            "replacement_cap_per_arm": replace_cap,
            "gate_urls": args.gate_urls,
            "gate_url_used": args._gate_base,
        },
        "fallback_timer": "bench/x11-poll.py: xdotool search --onlyvisible "
                          "--class firefox without --sync, every 5 ms, "
                          "CLOCK_MONOTONIC stamped in-process (replaces "
                          "xdotool search --sync, which sleeps 500 ms per "
                          "retry)",
        "snaps": [{"name": n, "rev": r} for n, r in SNAPS],
        "fstype": {a: fstype(a) for a in arms},
        "guest": {
            "kernel": run(["uname", "-r"]).stdout.strip(),
            "erofs_utils": run(["mkfs.erofs", "-V"]).stdout.splitlines()[0],
            "squashfs_tools": run(["mksquashfs", "-version"]).stdout.splitlines()[0],
            "snapd": run(["snap", "version"]).stdout.strip(),
            "firefox": run(["snap", "list", "firefox"]).stdout.splitlines()[-1].split(),
            "gnome_shell": run(["gnome-shell", "--version"]).stdout.strip(),
            "session": run(["loginctl", "show-session", "auto",
                            "-p", "Type"]).stdout.strip(),
            "xdotool": run(["xdotool", "--version"]).stdout.strip(),
        },
        "replacements": {a: 0 for a in arms},
        "gate_waited_total_s": 0.0,
        "cotenant_waited_total_s": 0.0,
        "images": {},
    }
    with open(args.out, "w", newline="") as fh:
        csv.writer(fh).writerow(COLUMNS)

    for arm in arms:
        for snap, rev in SNAPS:
            img = image_path(snap, rev, arm)
            meta["images"][f"{arm}/{snap}"] = {
                "path": img,
                "bytes": os.path.getsize(img),
                "sha256": sha256(img),
            }
    if args.host_meta and os.path.exists(args.host_meta):
        with open(args.host_meta) as fh:
            meta["host"] = json.load(fh)

    tag = os.path.basename(args.out).replace("runs-", "").replace(".csv", "")
    noise, noise_path = noise_audit(tag)
    meta["noise"] = {k: noise[k] for k in
                     ("time", "unexpected_noise_units", "top_cpu",
                      "system_units_running", "user_units_running")}
    meta["noise_file"] = noise_path

    def write_row(idx, row):
        with open(args.out, "a", newline="") as fh:
            csv.DictWriter(fh, fieldnames=COLUMNS).writerow(row)
        update_session_meta(meta, args, replace_counts, idx)
        with open(args.meta, "w") as fh:
            json.dump(meta, fh, indent=1, default=str)

    replace_counts = {a: 0 for a in arms}
    idx = 0
    aborted = None
    log("starting schedule"
        + (f"; {len(blocks)} cold blocks incl. {args.warmup} warm-up"
           if blocks else ""))
    if blocks:
        for blk in blocks:
            queue = deque((a, False) for a in blk["order"])
            pos = 0
            while queue:
                arm, is_repl = queue.popleft()
                pos += 1
                idx += 1
                try:
                    row = run_one(args, idx, blk["block"], arm, pos,
                                  len(blk["order"]),
                                  timers[(idx - 1) % len(timers)],
                                  warmup=blk["warmup"],
                                  replacement=is_repl)
                except (GateAbort, RuntimeError) as err:
                    aborted = f"abort at run {idx}: {type(err).__name__}: {err}"
                    log("ABORT: " + aborted)
                    break
                write_row(idx, row)
                if should_replace(row, blk["warmup"]):
                    replace_counts[arm] += 1
                    if replace_counts[arm] > replace_cap:
                        aborted = (f"replacement cap exceeded for {arm}: "
                                   f"{replace_counts[arm]} > {replace_cap} "
                                   f"(50% of N={args.n}) at run {idx}")
                        log("ABORT: " + aborted)
                        break
                    log(f"contention/cotenant-invalid run {idx} ({arm}); replacement "
                        f"{replace_counts[arm]}/{replace_cap} queued at the "
                        f"end of block {blk['block']}")
                    queue.append((arm, True))
            if aborted:
                break
    else:
        for i, (block, arm, pos, is_warm) in enumerate(plan, 1):
            idx = i
            try:
                row = run_one(args, idx, block, arm, pos, len(plan),
                              timers[(idx - 1) % len(timers)],
                              warmup=is_warm)
            except (GateAbort, RuntimeError) as err:
                aborted = f"abort at run {idx}: {type(err).__name__}: {err}"
                log("ABORT: " + aborted)
                break
            write_row(idx, row)

    if aborted:
        meta["aborted"] = aborted
    meta["finished"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    with open(args.meta, "w") as fh:
        json.dump(meta, fh, indent=1, default=str)
    if args._prev_arm:
        detach_arm(args._prev_arm)
    if not args.no_restore:
        restore_store()
    log(f"done: {idx} runs, gate waited {args.gate_waited_total:.0f} s total, "
        f"replacements {replace_counts}"
        + (f"; ABORTED: {aborted}" if aborted else ""))
    if aborted:
        sys.exit(3)


if __name__ == "__main__":
    main()
