#!/usr/bin/env python3
"""boot-c7.py -- one headless Ubuntu Core 26 (IoT) boot, 1 vCPU / 512 MB.

C.7 adaptation of boot/bootrun.py: no graphical session, the marker is
run-mode SSH readiness (root ssh is not available on stock UC; the dangerous
model's system-user assertion creates a sudoer with key-only auth),
and the guest probe samples memory 150 s after the probe starts.

Reused unchanged from boot/bootrun.py: the unix-socket serial console reader
and the QMP helpers (blockstats, powerdown, quit, free-port picker).

Marker/time model (same as C.5):
    guest_kernel_epoch = median(epoch - mono) from three clock pairs
    elapsed_from_qemu_start = guest_kernel_epoch + marker_mono - host_t0
`ssh_ready_s` is measured on the host at the first successful run-mode check
(1 s poll; quantisation <= 1 s, identical for every boot).

usage: boot-c7.py --master IMG --overlay IMG --variant ARM --kind first|later
                  --index N --outdir DIR --json FILE --mac MAC [options]
"""
import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(REPO, "boot"))
import bootrun  # noqa: E402  (Console, QMP helpers, pick_port)

OVMF = "/usr/share/ovmf/OVMF.fd"
PROBE_DIR = "/run/c7"
PROBE_OUT = "/var/log/c7-probe.out"
PROBE_SSH_TIMEOUT = 120


def qemu_cmdline(args, overlay, serial_path, qmp_path, pidfile):
    cmd = []
    if args.cpuset:
        cmd += ["taskset", "-c", args.cpuset]
    cmd += [
        args.qemu,
        "-name", "c7-%s-%s-%d" % (args.variant, args.kind, args.index),
        "-enable-kvm",
        "-machine", "q35",
        "-cpu", "host",
        "-smp", str(args.smp),
        "-m", str(args.memory_mb),
        "-global", "isa-fdc.fdtypeA=none",
        "-global", "isa-fdc.fdtypeB=none",
        "-bios", args.ovmf,
        "-drive", "file=%s,if=virtio,format=qcow2,cache=unsafe" % overlay,
        "-display", "none",
        "-netdev", "user,id=net0,hostfwd=tcp:127.0.0.1:%d-:22" % args.ssh_port,
        "-device", "virtio-net-pci,netdev=net0,mac=%s" % args.mac,
        "-serial", "unix:%s,server=on,wait=off" % serial_path,
        "-qmp", "unix:%s,server=on,wait=off" % qmp_path,
        "-pidfile", pidfile,
    ]
    return cmd


def ssh_argv(args):
    return ["ssh", "-i", args.ssh_key, "-p", str(args.ssh_port),
            "-o", "StrictHostKeyChecking=no",
            "-o", "UserKnownHostsFile=/dev/null",
            "-o", "BatchMode=yes", "-o", "ConnectTimeout=5",
            "-o", "LogLevel=ERROR", "-o", "ServerAliveInterval=15",
            "-o", "ServerAliveCountMax=4",
            "%s@127.0.0.1" % args.user]


def ssh_call(args, cmd, script=None, timeout=60, sudo=False):
    argv = ssh_argv(args)
    if sudo:
        cmd = "sudo -n sh -c " + "'" + cmd.replace("'", "'\\''") + "'"
    try:
        return subprocess.run(argv + [cmd], input=script,
                              capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return None


def ssh_wait(args, t0, res):
    """Wait for run-mode SSH as the system user; record host elapsed time."""
    deadline = time.time() + args.timeout_ssh
    while time.time() < deadline:
        r = ssh_call(args, "test \"$(id -u)\" != 0 && "
                           "grep -q '^mode=run' /var/lib/snapd/modeenv && "
                           "echo C7-SSH-OK")
        if r is not None and b"C7-SSH-OK" in r.stdout:
            res["ssh_ready_s"] = round(time.time() - t0, 3)
            res["ssh_user"] = args.user
            return True
        time.sleep(1)
    res["login_error"] = "run-mode ssh never came up (%ds)" % args.timeout_ssh
    return False


def wait_seeded(args, t0, res):
    """First boot: wait until snapd.seeded is active and record its timestamp."""
    if args.kind != "first" and not args.always_seeded:
        return
    deadline = time.time() + args.timeout_seeded
    while time.time() < deadline:
        r = ssh_call(args, "systemctl is-active snapd.seeded.service",
                     sudo=True)
        if r is not None and b"active" in r.stdout:
            res["seeded_seen_host_s"] = round(time.time() - t0, 3)
            s = ssh_call(args,
                         "systemctl show -p ActiveEnterTimestampMonotonic "
                         "--value snapd.seeded.service", sudo=True)
            if s is not None:
                try:
                    res["seeded_mono_s"] = float(s.stdout.strip()) / 1e6
                except ValueError:
                    pass
            return
        time.sleep(2)
    res["seeded_error"] = "snapd.seeded not active in %ds" % args.timeout_seeded


def run_probe(args, t0, res):
    with open(os.path.join(HERE, "probe-c7.sh"), "rb") as fh:
        script = fh.read()
    sha = hashlib.sha256(script).hexdigest()
    res["probe_sha256"] = sha

    deadline = time.time() + 300
    uploaded = False
    while time.time() < deadline and not uploaded:
        r = ssh_call(args, "mkdir -p %s && { [ \"$(sha256sum %s/probe.sh "
                     "2>/dev/null | cut -d' ' -f1)\" = %s ] || cat > "
                     "%s/probe.sh; } && sha256sum %s/probe.sh"
                     % (PROBE_DIR, PROBE_DIR, sha, PROBE_DIR, PROBE_DIR),
                     script, timeout=PROBE_SSH_TIMEOUT, sudo=True)
        if r is not None and r.returncode == 0 and sha.encode() in r.stdout:
            uploaded = True
            break
        time.sleep(3)
    if not uploaded:
        res["probe_error"] = "upload failed"
        return []

    start = ("if [ -e %(d)s/probe.started ]; then echo C7-STARTED; exit 0; fi; "
             "touch %(d)s/probe.started; rm -f %(o)s; "
             "setsid sh -c 'bash %(d)s/probe.sh >%(o)s 2>&1 </dev/null' "
             ">/dev/null 2>&1 </dev/null & echo C7-STARTED"
             % {"d": PROBE_DIR, "o": PROBE_OUT})
    started = False
    for _ in range(20):
        r = ssh_call(args, start, timeout=PROBE_SSH_TIMEOUT, sudo=True)
        if r is not None and b"C7-STARTED" in r.stdout:
            started = True
            break
        time.sleep(3)
    if not started:
        res["probe_error"] = "could not start"
        return []

    res["probe_start_s"] = round(time.time() - t0, 3)
    res["probe_start_after_ssh_s"] = round(
        res["probe_start_s"] - res.get("ssh_ready_s", res["probe_start_s"]), 3)
    lines, done = [], False
    n = 0
    deadline = time.time() + args.timeout_probe
    while not done and time.time() < deadline:
        r = ssh_call(args, "f=%s; if [ -f $f ]; then c=$(wc -l < $f); "
                     "awk -v n=%d -v c=$c 'NR>n && NR<=c' $f; else c=0; fi; "
                     "echo C7-COUNT $c" % (PROBE_OUT, n),
                     timeout=PROBE_SSH_TIMEOUT, sudo=True)
        if r is None or r.returncode != 0:
            time.sleep(3)
            continue
        text = r.stdout.decode("utf-8", "replace").split("\n")
        if text and text[-1] == "":
            text.pop()
        if text and text[-1].startswith("C7-COUNT "):
            try:
                n = int(text[-1].split()[1])
            except (IndexError, ValueError):
                pass
            text = text[:-1]
        for t in text:
            lines.append((time.time() - t0, t))
            if "PROBE-DONE" in t:
                done = True
        if not done:
            time.sleep(2)
    res["probe_rc"] = 0 if done else 255
    res["probe_lines"] = n
    if done:
        res["probe_done_s"] = round(time.time() - t0, 3)
    return lines


def parse_pairs(text):
    pairs = {}
    for tok in re.finditer(r'([\w.-]+)=("([^"]*)"|\S*)', text):
        val = tok.group(3) if tok.group(3) is not None else tok.group(2)
        pairs[tok.group(1)] = val
    return pairs


def parse_ucd(lines):
    out = {"raw": [], "plain": {}, "clock": [], "snap_connections": []}
    for _rel, text in lines:
        if not text.startswith("UCD "):
            continue
        out["raw"].append(text)
        key, _, rest = text[4:].partition(" ")
        pairs = parse_pairs(rest)
        out["plain"][key] = rest
        if key == "clock":
            out["clock"].append({"mono": float(pairs["mono"]),
                                 "epoch": float(pairs["epoch"])})
        elif key == "snap_connections":
            out["snap_connections"].append(rest)
        else:
            out[key] = pairs
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--master", required=True)
    ap.add_argument("--overlay", required=True)
    ap.add_argument("--variant", required=True)
    ap.add_argument("--kind", choices=["first", "later"], required=True)
    ap.add_argument("--index", type=int, required=True)
    ap.add_argument("--outdir", required=True)
    ap.add_argument("--json", required=True)
    ap.add_argument("--mac", required=True)
    ap.add_argument("--user", default=os.environ.get("EROFS_SNAPS_USER", "testuser"))
    ap.add_argument("--ssh-key", default=os.environ.get(
        "C7_SSH_KEY", os.environ.get("EROFS_SSH_KEY", "")))
    ap.add_argument("--cpuset", default="6")
    ap.add_argument("--smp", type=int, default=1)
    ap.add_argument("--memory-mb", type=int, default=512)
    ap.add_argument("--ssh-port", type=int, default=2399)
    ap.add_argument("--qemu", default="qemu-system-x86_64")
    ap.add_argument("--ovmf", default=OVMF)
    ap.add_argument("--timeout-ssh", type=int, default=600)
    ap.add_argument("--timeout-seeded", type=int, default=1200)
    ap.add_argument("--timeout-probe", type=int, default=900)
    ap.add_argument("--always-seeded", action="store_true")
    ap.add_argument("--keep-overlay", action="store_true")
    args = ap.parse_args()
    if not args.ssh_key:
        ap.error("--ssh-key or the EROFS_SSH_KEY/BOOT_SSH_KEY/C7_SSH_KEY environment variable is required")

    os.makedirs(args.outdir, exist_ok=True)
    tag = "%s-%s-%d" % (args.variant, args.kind, args.index)
    serial_sock = os.path.join(args.outdir, tag + "-serial.sock")
    qmp_path = os.path.join(args.outdir, tag + "-qmp.sock")
    pidfile = os.path.join(args.outdir, tag + "-qemu.pid")
    log_path = os.path.join(args.outdir, tag + "-serial.log")
    for p in (serial_sock, qmp_path, pidfile):
        if os.path.exists(p):
            os.unlink(p)

    args.ssh_port = bootrun.pick_port(args.ssh_port)
    res = {"variant": args.variant, "kind": args.kind, "index": args.index,
           "master": os.path.abspath(args.master),
           "overlay": os.path.abspath(args.overlay),
           "mac": args.mac, "cpuset": args.cpuset,
           "smp": args.smp, "memory_mb": args.memory_mb,
           "started_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    created = not os.path.exists(args.overlay)
    if created:
        subprocess.run(["qemu-img", "create", "-q", "-f", "qcow2",
                        "-b", os.path.abspath(args.master), "-F", "raw",
                        args.overlay], check=True)
    res["overlay_created"] = created
    cmd = qemu_cmdline(args, os.path.abspath(args.overlay), serial_sock,
                       qmp_path, pidfile)
    res["qemu_cmdline"] = " ".join(cmd)
    with open(os.path.join(args.outdir, tag + "-qemu-cmdline.txt"), "w") as fh:
        fh.write(res["qemu_cmdline"] + "\n")

    # Same pre-staged state before every boot: evict this cgroup's clean
    # page cache for the master and the overlay.
    res["cache_drop"] = bootrun.drop_image_cache([args.master, args.overlay])
    try:
        cg = open("/proc/self/cgroup").read().strip().split("::", 1)[1]
        cgdir = "/sys/fs/cgroup" + cg
        res["cgroup_memory_current_bytes"] = int(
            open(os.path.join(cgdir, "memory.current")).read())
        for line in open(os.path.join(cgdir, "memory.stat")):
            if line.startswith("anon "):
                res["cgroup_anon_bytes"] = int(line.split()[1])
    except (OSError, IndexError, ValueError):
        pass

    t0 = time.time()
    res["t0_epoch"] = t0
    qlog = open(os.path.join(args.outdir, tag + "-qemu.log"), "w")
    proc = subprocess.Popen(cmd, stdout=qlog, stderr=subprocess.STDOUT,
                            stdin=subprocess.DEVNULL)
    con = bootrun.Console(serial_sock, log_path, t0)
    lines = []
    try:
        if not con.connect(30):
            res["error"] = "serial socket never appeared"
        else:
            res["qemu_pid"] = proc.pid
            if ssh_wait(args, t0, res):
                wait_seeded(args, t0, res)
                lines = run_probe(args, t0, res)
                if not lines:
                    res["error"] = res.get("probe_error",
                                           "probe did not finish")
            else:
                res["error"] = res.get("login_error", "no ssh")
    finally:
        res["blockstats"] = bootrun.qmp_blockstats(qmp_path)
        ssh_call(args, "sync; systemctl poweroff", timeout=90, sudo=True)
        t_end = time.time() + 120
        while proc.poll() is None and time.time() < t_end:
            time.sleep(0.5)
        if proc.poll() is None:
            bootrun.qmp_powerdown(qmp_path)
            t_end = time.time() + 90
            while proc.poll() is None and time.time() < t_end:
                time.sleep(0.5)
        if proc.poll() is None:
            res["killed"] = True
            bootrun.qmp_quit(qmp_path)
            try:
                proc.wait(timeout=30)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
        res["qemu_rc"] = proc.returncode
        res["t_end_epoch"] = time.time()
        res["duration_s"] = round(time.time() - t0, 1)
        con.close()
        qlog.close()

    with con.lock:
        res["serial_lines"] = len(con.lines)
    res["serial_log"] = log_path
    res["probe_log_lines"] = len(lines)
    r = parse_ucd(lines)
    res["guest"] = r
    res["guest_kernel_epoch"] = (
        sorted(c["epoch"] - c["mono"] for c in r["clock"])[1]
        if len(r["clock"]) >= 3 else None)
    gke = res["guest_kernel_epoch"]

    def at(mono):
        return None if (mono is None or gke is None) else mono + gke - t0

    seed = r.get("seeded", {})
    mono = seed.get("mono", "")
    try:
        seeded_mono = float(mono)
    except (TypeError, ValueError):
        seeded_mono = None
    res["seeded_mono_s"] = seeded_mono
    res["seeded_s"] = at(seeded_mono)
    res["seeded_active"] = seed.get("active")
    res["seeded_state"] = seed.get("state")
    mem = r.get("mem150", {})
    res["mem150"] = {k: bootrun.js(mem.get(k)) for k in (
        "memavail_kb", "sunreclaim_kb", "cached_kb", "memtotal_kb",
        "slab_kb", "delay_s")}
    res["psi"] = r.get("psi_memory", {})
    res["oom"] = r.get("oom", {})
    res["snap_connections"] = sorted(r["snap_connections"])
    res["seed_df"] = r.get("seed_df", {})
    res["plain"] = {k: v for k, v in r.get("plain", {}).items() if k in (
        "modeenv", "snap_list", "snaps_mounted", "failed_units", "seed_df",
        "snap_changes", "snap_connections_count", "kernel", "ip")}
    res["ok"] = bool(lines) and res.get("error") is None
    with open(args.json, "w") as fh:
        json.dump(res, fh, indent=1, sort_keys=True)
    print(json.dumps({k: res.get(k) for k in (
        "variant", "kind", "index", "ok", "ssh_ready_s", "seeded_s",
        "mem150", "error", "duration_s")}, indent=1))
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
