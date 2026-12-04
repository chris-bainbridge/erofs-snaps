#!/usr/bin/env python3
"""bootrun.py -- boot one Ubuntu Core Desktop image once and measure it.

One invocation = one boot of one qcow2 overlay (created here if absent)
backed by the variant master image.  The guest is driven entirely over the
serial console: log in as root, upload boot/guest-probe.sh, let it run, read
the "UCD key=value" lines it prints, wait for the poweroff.

Output: a JSON document (--json) with the host-side metadata plus the parsed
guest observations, and a timestamped serial log (--log).

Marker/time model: guest markers are CLOCK_MONOTONIC seconds since guest
kernel start (/proc/uptime, journal short-monotonic).  The guest prints three
(mono, epoch) pairs, so

    guest_kernel_epoch = median(epoch - mono)
    elapsed_from_qemu_start = guest_kernel_epoch + marker_mono - host_t0

where host_t0 is taken immediately before qemu is spawned (firmware time is
therefore included, as the investigation requires: "time from qemu start").

usage: bootrun.py --master IMG --overlay IMG --variant V0 --kind first|later
                  --index N --outdir DIR --mac MAC [options]
"""
import argparse
import hashlib
import json
import os
import re
import socket
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
OVMF = "/usr/share/ovmf/OVMF.fd"


class Console:
    """Serial console on a unix socket: timestamped lines + expect()."""

    def __init__(self, path, log_path, t0):
        self.path = path
        self.t0 = t0
        self.lock = threading.Condition()
        self.lines = []          # [(host_rel_s, text)]
        self.buf = ""
        self.closed = False
        self.log = open(log_path, "w", buffering=1)
        self.log.write("# host-relative timestamps, seconds since qemu spawn\n")
        self.sock = None
        self.sock_file = None
        self.thread = None

    def connect(self, timeout=30.0):
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                s.settimeout(5)
                s.connect(self.path)
                s.settimeout(None)
                self.sock = s
                self.sock_file = s.makefile("rwb", buffering=0)
                self.thread = threading.Thread(target=self._read, daemon=True)
                self.thread.start()
                return True
            except OSError:
                time.sleep(0.05)
        return False

    def _read(self):
        while True:
            try:
                chunk = self.sock.recv(65536)
            except OSError:
                chunk = b""
            if not chunk:
                with self.lock:
                    self.closed = True
                    self.lock.notify_all()
                return
            text = chunk.decode("utf-8", "replace")
            with self.lock:
                self.buf += text
                while "\n" in self.buf:
                    line, self.buf = self.buf.split("\n", 1)
                    line = line.replace("\r", "")
                    rel = time.time() - self.t0
                    self.lines.append((rel, line))
                    self.log.write("[%12.3f] %s\n" % (rel, line))
                self.lock.notify_all()

    def write(self, data):
        if isinstance(data, str):
            data = data.encode()
        self.sock_file.write(data)

    def wait(self, pattern, timeout, start=0, quiet=False):
        """Wait for a regex; returns (index, match, line, rel) or None.

        The unterminated tail of the stream is matched too: interactive
        prompts ("Password: ", "core-desktop login: ") never end with a
        newline, so line-based matching alone stalls the driver until the
        getty's own timeout appends text to them.
        """
        rx = re.compile(pattern)
        deadline = time.time() + timeout
        with self.lock:
            idx = start
            while True:
                while idx < len(self.lines):
                    rel, text = self.lines[idx]
                    m = rx.search(text)
                    idx += 1
                    if m:
                        return idx, m, text, rel
                if self.buf:
                    m = rx.search(self.buf)
                    if m:
                        return idx, m, self.buf, time.time() - self.t0
                if self.closed or time.time() > deadline:
                    return None
                self.lock.wait(min(0.5, max(0.01, deadline - time.time())))

    def sendline(self, line):
        # The guest serial console is a tty in canonical mode: a lone LF does
        # not submit the line, it has to be CR (what the Enter key sends).
        # Sending "\n" here cost a whole first boot: login waited 60 s for a
        # terminator, timed out, and took the password as the next username.
        self.write(line + "\r")
        self.last_send = time.time()

    def close(self):
        if self.sock is None:
            self.log.close()
            return
        if self.buf:
            self.log.write("[%12.3f] ~%s\n" % (time.time() - self.t0, self.buf))
            self.buf = ""
        self.log.close()
        try:
            self.sock.close()
        except OSError:
            pass


def qemu_cmdline(args, overlay, serial_path, qmp_path, pidfile):
    cmd = []
    if args.cpuset:
        cmd += ["taskset", "-c", args.cpuset]
    cmd += [
        args.qemu,
        "-name", "ucd-erofs-%s-%s-%d" % (args.variant, args.kind, args.index),
        "-enable-kvm",
        "-machine", "q35",
        "-cpu", "host",
        "-smp", str(args.smp),
        "-m", str(args.memory_mb),
        "-global", "isa-fdc.fdtypeA=none",
        "-global", "isa-fdc.fdtypeB=none",
        "-bios", args.ovmf,
        # Amendment 4a (host policy, pre-data): the per-boot overlay is
        # disposable RAM churn, so guest flushes are no-ops (cache=unsafe)
        # for every arm.  The NVMe master stays the read-only backing file
        # and is never written.
        "-drive", "file=%s,if=virtio,format=qcow2,cache=unsafe" % overlay,
        "-device", "virtio-vga-gl,edid=on,xres=1050,yres=1050",
        "-display", "egl-headless,gl=on",
        "-netdev", "user,id=net0,hostfwd=tcp:127.0.0.1:%d-:22" % args.ssh_port,
        "-device", "virtio-net-pci,netdev=net0,mac=%s" % args.mac,
        "-serial", "unix:%s,server=on,wait=off" % serial_path,
        "-qmp", "unix:%s,server=on,wait=off" % qmp_path,
        "-pidfile", pidfile,
    ]
    return cmd


def pick_port(start, tries=60):
    """First port qemu can bind (no SO_REUSEADDR): TIME_WAIT from the previous
    boot's ssh connections makes the old port unusable for a while."""
    for port in range(start, start + tries):
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            s.bind(("127.0.0.1", port))
            return port
        except OSError:
            continue
        finally:
            s.close()
    raise SystemExit("no free ssh-forward port in %d..%d" % (start, start + tries))


def pin_vcpus(qmp_path, cpuset, wait=30.0):
    """Pin each KVM vCPU thread 1:1 to one core of `cpuset` (vm/launch-vm.sh).

    This qemu build gives every thread the comm "qemu-system-x86", so the
    thread ids come from QMP query-cpus-fast; the qemu process as a whole is
    already confined with taskset, this only removes vCPU migration inside the
    set.
    """
    cores = [int(c) for c in cpuset.split(",") if c.strip()]
    if not cores:
        return ""
    deadline = time.time() + wait
    while time.time() < deadline and not os.path.exists(qmp_path):
        time.sleep(0.2)
    try:
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(30)
        s.connect(qmp_path)
    except OSError:
        return ""
    stream = s.makefile("rwb")

    def cmd(obj):
        stream.write(json.dumps(obj).encode() + b"\n")
        stream.flush()
        while True:
            line = stream.readline()
            if not line:
                return {}
            msg = json.loads(line)
            if "event" in msg:
                continue
            return msg

    stream.readline()                     # QMP greeting, must be consumed
    cmd({"execute": "qmp_capabilities"})
    reply = cmd({"execute": "query-cpus-fast"})
    out = []
    for i, cpu in enumerate(reply.get("return", [])):
        tid = cpu.get("thread-id")
        core = cores[i % len(cores)]
        if tid and subprocess.run(["taskset", "-pc", str(core), str(tid)],
                                  capture_output=True).returncode == 0:
            out.append("vcpu%s/%s->%s" % (cpu.get("cpu-index"), tid, core))
    s.close()
    return " ".join(out)


def qmp_command(qmp_path, execute, timeout=10):
    """Run one QMP command and return its 'return' value (None on failure).

    A fresh connection per call: bootrun already talks to QMP for power
    control, and QMP allows only one client at a time.  Replies may be
    preceded by asynchronous event lines, so read until a return/error.
    """
    try:
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(timeout)
        s.connect(qmp_path)
        f = s.makefile("rwb", buffering=0)
        f.readline()                              # greeting
        f.write(b'{"execute":"qmp_capabilities"}\n')
        f.readline()
        f.write(('{"execute":"%s"}\n' % execute).encode())
        for _ in range(20):
            line = f.readline()
            if not line:
                break
            try:
                reply = json.loads(line.decode())
            except ValueError:
                continue
            if "return" in reply:
                s.close()
                return reply["return"]
            if "error" in reply:
                break
        s.close()
        return None
    except (OSError, ValueError):
        return None


def qmp_blockstats(qmp_path):
    """Per-node block statistics, for the Amendment-4 zero-write evidence.

    The overlay lives in a RAM scratch and the master is a read-only backing
    file, so a boot must show writes to the overlay and none to the master.
    qemu nests the backing chain under "parent" (newer) / "backing".
    """
    stats = qmp_command(qmp_path, "query-blockstats")
    if not isinstance(stats, list):
        return None
    out = []

    def walk(node):
        if not isinstance(node, dict):
            return
        st = node.get("stats") or {}
        if node.get("device") or st:
            out.append({
                "device": node.get("device"),
                "node_name": node.get("node-name"),
                "rd_bytes": st.get("rd_bytes"),
                "wr_bytes": st.get("wr_bytes"),
                "wr_operations": st.get("wr_operations"),
            })
        for key in ("backing", "parent"):
            walk(node.get(key))
    for entry in stats:
        walk(entry)
    return out



def qmp_quit(qmp_path):
    try:
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(10)
        s.connect(qmp_path)
        f = s.makefile("rwb", buffering=0)
        f.readline()                              # greeting
        f.write(b'{"execute":"qmp_capabilities"}\n')
        f.readline()
        f.write(b'{"execute":"quit"}\n')
        s.close()
    except OSError:
        pass


def ssh_argv(args):
    return ["ssh", "-i", args.ssh_key, "-p", str(args.ssh_port),
            "-o", "StrictHostKeyChecking=no",
            "-o", "UserKnownHostsFile=/dev/null",
            "-o", "BatchMode=yes", "-o", "ConnectTimeout=5",
            "-o", "LogLevel=ERROR", "-o", "ServerAliveInterval=15",
            "-o", "ServerAliveCountMax=4",
            "root@127.0.0.1"]


def ssh_wait(args, t0, json_out, console=None):
    """Poll SSH until it answers in RUN mode; returns True/False.

    The serial console is captured for evidence, but the guest is *driven*
    over SSH: the console tty's canonical-mode quirks (prompts are not
    newline-terminated, input is not echoed while `login` reads the user name)
    made a console-driven login needlessly fragile.  Key-based root SSH is
    baked into the image (--ssh-authorized-keys), needs no password, and works
    from the moment the run-mode sshd is up.
    """
    deadline = time.time() + args.timeout_ssh
    while time.time() < deadline:
        try:
            r = subprocess.run(ssh_argv(args) + [
                "test \"$(id -u)\" = 0 && grep -q '^mode=run' "
                "/var/lib/snapd/modeenv && echo UCD-SSH-OK"],
                capture_output=True, timeout=20)
            if b"UCD-SSH-OK" in r.stdout:
                json_out["ssh_ready_s"] = round(time.time() - t0, 3)
                return True
        except subprocess.TimeoutExpired:
            pass
        time.sleep(3)
    json_out["login_error"] = "run-mode root ssh never came up (%ds)" % args.timeout_ssh
    return False


def ssh_call(args, cmd, script=None, timeout=60):
    """Run one command on the guest; None on timeout/connection failure."""
    try:
        return subprocess.run(ssh_argv(args) + [cmd], input=script,
                              capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return None


# The guest probe is uploaded and run as a *detached guest process* writing a
# file on the ubuntu-data partition, then its output is polled with ssh
# round-trips; the guest is only powered off after the harness has the file.
#
# Why (C.2e/C.2f): `ssh root 'bash -s'` streaming connected but produced
# nothing on go-build images, and on a first boot an ssh *session* can take
# tens of seconds to set up (seeding, cold-read load, GDM start), so a probe
# that powers the guest off by itself loses its output: /run is tmpfs.  The
# output therefore lives in /var/log/ucd-probe.out (ubuntu-data, survives a
# crash, readable offline from the overlay), a mkdir lock keeps retries from
# starting a second probe, and bootrun.py powers the guest off itself.
PROBE_DIR = "/run/ucd"
PROBE_OUT = "/var/log/ucd-probe.out"
PROBE_SSH_TIMEOUT = 180


def drop_image_cache(paths):
    """Evict this cgroup's clean page cache for `paths`; returns the record.

    The images are charged to the task's 24 GiB memory cgroup, and a boot
    that starts with memory.current at memory.high stalls behind reclaim
    (C.2e).  Amendment 3 requires the *same* pre-staged state before every
    boot, so this runs inside bootrun for every boot (manual invocations
    included) and the result is recorded in the boot JSON.
    """
    r = subprocess.run([sys.executable, os.path.join(HERE, "cache-drop.py")]
                       + [p for p in paths if p], capture_output=True, text=True)
    out = {}
    for tok in r.stderr.split():
        key, sep, val = tok.partition("=")
        if not sep:
            continue
        try:
            out[key] = int(val)
        except ValueError:
            out[key] = val
    out["dropped_paths"] = len([p for p in paths if p])
    return out


def qmp_powerdown(qmp_path):
    """ACPI power button (clean shutdown) when systemctl poweroff fails."""
    try:
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(10)
        s.connect(qmp_path)
        f = s.makefile("rwb", buffering=0)
        f.readline()                              # greeting
        f.write(b'{"execute":"qmp_capabilities"}\n')
        f.readline()
        f.write(b'{"execute":"system_powerdown"}\n')
        s.close()
    except OSError:
        pass


def shutdown_guest(args, qmp_path):
    """Clean poweroff after the probe, not before it.

    The probe used to power the guest off by itself, which lost its output
    whenever the harness had not read the file yet.  Try `systemctl poweroff`
    over ssh (its connection normally dies with the guest, so any return code
    is accepted), fall back to the QMP ACPI power button.
    """
    ssh_call(args, "sync; systemctl poweroff", timeout=120)


def wait_session_marker(args, t0, json_out):
    """Passively wait for the session-ready journal record before measuring.

    Amendment 3 (C.3).  The probe used to start as soon as run-mode root ssh
    answered.  On a later boot that is ~16 s, six seconds before the session
    marker, so the probe's own journal queries, page-cache activity and cold
    read ran *inside* the measured window and perturbed the boot being
    measured (C.1 review).  This wait only runs one read-only, short ssh
    command every few seconds until the record exists: it adds no measurable
    guest load and it is recorded in the JSON/CSV (marker_wait_s,
    probe_wait_source, probe_start_after_marker_s).  On timeout the probe
    still runs, flagged as waiting on the timeout, so a broken session is
    still visible rather than silently dropped.
    """
    deadline = time.time() + args.timeout_marker
    cmd = ("journalctl -b --no-pager -o short-monotonic _COMM=gnome-shell "
           "2>/dev/null | grep -m1 'GNOME Shell started'")
    while time.time() < deadline:
        r = ssh_call(args, cmd, timeout=30)
        if r is not None and r.returncode == 0 and b"GNOME Shell started" in r.stdout:
            json_out["marker_seen_s"] = round(time.time() - t0, 3)
            json_out["probe_wait_source"] = "journal-marker"
            return True
        time.sleep(5)
    json_out["marker_seen_s"] = None
    json_out["probe_wait_source"] = "timeout-%ds" % args.timeout_marker
    return False


def run_probe(args, json_out, log_path, t0):
    with open(os.path.join(HERE, "guest-probe.sh"), "rb") as fh:
        script = fh.read()
    sha = hashlib.sha256(script).hexdigest()
    json_out["probe_sha256"] = sha
    json_out["probe_start_s"] = round(time.time() - t0, 3)
    lines = []
    done = False
    with open(log_path, "w", buffering=1) as log:
        log.write("# guest-probe.sh as a detached guest process (%s), polled "
                  "over ssh; [+seconds since qemu spawn]\n" % PROBE_OUT)

        def emit(texts):
            nonlocal done
            for text in texts:
                rel = time.time() - t0
                lines.append((rel, text))
                log.write("[%12.3f] %s\n" % (rel, text))
                if "UCD PROBE-DONE" in text:
                    done = True

        # 1. upload (retry: a first-boot ssh session can take ~30 s to start).
        #    The upload is skipped when the guest already has this exact script.
        deadline = time.time() + 300
        uploaded = False
        while time.time() < deadline and not uploaded:
            r = ssh_call(args, "mkdir -p %s && { [ \"$(sha256sum %s/probe.sh "
                         "2>/dev/null | cut -d' ' -f1)\" = %s ] || cat > "
                         "%s/probe.sh; } && sha256sum %s/probe.sh"
                         % (PROBE_DIR, PROBE_DIR, sha, PROBE_DIR, PROBE_DIR),
                         script, timeout=PROBE_SSH_TIMEOUT)
            if r is not None and r.returncode == 0 and sha.encode() in r.stdout:
                uploaded = True
                break
            time.sleep(5)
        if not uploaded:
            json_out["error"] = "guest probe upload failed"
            json_out["probe_rc"] = 255
            return lines, False
        json_out["probe_uploaded"] = True

        # 2. start it detached.  The /run/ucd/probe.started marker makes a
        #    retried start a no-op that does NOT truncate the output file: a
        #    retry used to `rm -f` the file while the first probe was writing
        #    into it, orphaning its output on a deleted inode.
        start = (
            "if [ -e %(dir)s/probe.started ]; then echo UCD-PROBE-STARTED; "
            "exit 0; fi; touch %(dir)s/probe.started; rm -f %(out)s; "
            "cd %(dir)s && setsid sh -c 'exec bash %(dir)s/probe.sh "
            ">%(out)s 2>&1 </dev/null' >/dev/null 2>&1 </dev/null & "
            "echo UCD-PROBE-STARTED"
            % {"dir": PROBE_DIR, "out": PROBE_OUT})
        started = False
        for _ in range(20):
            r = ssh_call(args, start, timeout=PROBE_SSH_TIMEOUT)
            if r is not None and b"UCD-PROBE-STARTED" in r.stdout:
                started = True
                break
            time.sleep(5)
        if not started:
            json_out["error"] = "guest probe could not be started"
            json_out["probe_rc"] = 255
            return lines, False

        # 3. poll the file for new *complete* lines (wc -l counts newlines, so
        #    a line still being written is picked up by a later poll).  Slow
        #    polls are expected on a first boot; that is why the probe does not
        #    power the guest off by itself.
        n = 0
        deadline = time.time() + args.timeout_probe
        consecutive_failures = 0
        while not done and time.time() < deadline:
            r = ssh_call(args, "f=%s; if [ -f $f ]; then c=$(wc -l < $f); "
                         "awk -v n=%d -v c=$c 'NR>n && NR<=c' $f; "
                         "else c=0; fi; echo \"UCD-POLL-COUNT $c\""
                         % (PROBE_OUT, n), timeout=PROBE_SSH_TIMEOUT)
            if r is None or r.returncode != 0:
                consecutive_failures += 1
                if consecutive_failures in (3, 10, 30):
                    emit(["UCD-POLL-WARN unreachable=%d t=%.1f"
                          % (consecutive_failures, time.time() - t0)])
                time.sleep(5)
                continue
            consecutive_failures = 0
            text = r.stdout.decode("utf-8", "replace").split("\n")
            if text and text[-1] == "":
                text.pop()
            count = None
            if text and text[-1].startswith("UCD-POLL-COUNT "):
                try:
                    count = int(text[-1].split()[1])
                except (IndexError, ValueError):
                    count = None
                text = text[:-1]
            emit(text)
            if count is not None:
                n = count
            if not done:
                time.sleep(2)
        json_out["probe_rc"] = 0 if done else 255
        json_out["probe_lines_polled"] = n
        if done:
            json_out["probe_done_s"] = round(time.time() - t0, 3)
    return lines, done


def parse_pairs(text):
    pairs = {}
    for tok in re.finditer(r'(\w[\w.]*)=("([^"]*)"|\S*)', text):
        val = tok.group(3) if tok.group(3) is not None else tok.group(2)
        pairs[tok.group(1)] = val
    return pairs


def parse_ucd(lines):
    """UCD key=value lines -> {key: {subkey: value}} plus ordered raw list."""
    out = {"raw": [], "coldread": [], "unit": {}, "diskdelta": {},
           "journal": {}, "journal_final": {}, "plain": {}, "seed_df": []}
    for _rel, text in lines:
        if not text.startswith("UCD "):
            continue
        out["raw"].append(text)
        body = text[4:]
        key, _, rest = body.partition(" ")
        pairs = parse_pairs(rest)
        out["plain"][key] = rest
        if key == "coldread":
            out["coldread"].append(pairs)
        elif key == "seed_df":
            out["seed_df"].append(pairs)
        elif key == "unit":
            name = rest.split(" ")[0]
            out["unit"][name] = parse_pairs(rest[len(name):])
        elif key == "diskdelta":
            out["diskdelta"][pairs.get("dev", "?")] = {
                k: v for k, v in pairs.items() if k != "dev"}
        elif key in ("journal", "journal_final"):
            label = rest.split(" ")[0]
            out[key][label] = rest[len(label):].strip()
        elif key == "clock":
            out.setdefault("clock", []).append(
                {"mono": float(pairs["mono"]), "epoch": float(pairs["epoch"])})
        else:
            out[key] = pairs
    return out


def js(v, default=None):
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def mono_of(line):
    """'12.345678\\tmessage' -> 12.345678"""
    if not line:
        return None
    head = line.split("\t", 1)[0].strip()
    return js(head)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--master", required=True)
    ap.add_argument("--overlay", required=True)
    ap.add_argument("--variant", default="V0")
    ap.add_argument("--kind", choices=["first", "later"], required=True)
    ap.add_argument("--index", type=int, required=True)
    ap.add_argument("--outdir", required=True)
    ap.add_argument("--json", required=True)
    ap.add_argument("--mac", required=True)
    ap.add_argument("--ssh-key", default=os.environ.get("BOOT_SSH_KEY", ""))
    ap.add_argument("--cpuset", default="6,11,14,26")
    ap.add_argument("--smp", type=int, default=4)
    ap.add_argument("--memory-mb", type=int, default=8192)
    ap.add_argument("--ssh-port", type=int, default=2299)
    ap.add_argument("--qemu", default="qemu-system-x86_64")
    ap.add_argument("--ovmf", default=OVMF)
    ap.add_argument("--timeout-ssh", type=int, default=600)
    ap.add_argument("--timeout-marker", type=int, default=420,
                    help="passive wait for the session-ready journal record "
                         "before the probe starts (Amendment 3)")
    ap.add_argument("--timeout-probe", type=int, default=1500)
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

    args.ssh_port = pick_port(args.ssh_port)
    created = not os.path.exists(args.overlay)
    if created:
        subprocess.run(["qemu-img", "create", "-q", "-f", "qcow2",
                        "-b", os.path.abspath(args.master), "-F", "raw",
                        args.overlay], check=True)

    res = {
        "variant": args.variant,
        "kind": args.kind,
        "index": args.index,
        "master": os.path.abspath(args.master),
        "overlay": os.path.abspath(args.overlay),
        "overlay_created": created,
        "mac": args.mac,
        "started_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "cpuset": args.cpuset,
    }
    cmd = qemu_cmdline(args, os.path.abspath(args.overlay), serial_sock,
                       qmp_path, pidfile)
    res["qemu_cmdline"] = " ".join(cmd)
    with open(os.path.join(args.outdir, tag + "-qemu-cmdline.txt"), "w") as fh:
        fh.write(res["qemu_cmdline"] + "\n")

    # Evict this cgroup's page cache for the images first (Amendment 3: the
    # same pre-staged state before every boot).  The scratch images are
    # 21.5 GB each; their cache charge otherwise leaves memory.current at
    # memory.high (24 GiB) when qemu starts, and qemu's own guest-RAM faults
    # then stall behind reclaim/throttling (C.2e: serial and ssh both went
    # silent mid-boot on boots that started at 25.7 GB).
    res["cache_drop"] = drop_image_cache([args.master, args.overlay])

    t0 = time.time()
    res["t0_epoch"] = t0
    qlog = open(os.path.join(args.outdir, tag + "-qemu.log"), "w")
    proc = subprocess.Popen(cmd, stdout=qlog, stderr=subprocess.STDOUT,
                            stdin=subprocess.DEVNULL)
    con = Console(serial_sock, log_path, t0)
    ok = False
    lines = []
    plog = os.path.join(args.outdir, tag + "-probe.log")
    try:
        if not con.connect(30):
            res["error"] = "serial socket never appeared"
        else:
            res["qemu_pid"] = proc.pid
            res["vcpu_pins"] = pin_vcpus(qmp_path, args.cpuset)
            if ssh_wait(args, t0, res):
                wait_session_marker(args, t0, res)
                if res.get("marker_seen_s") is not None and \
                        res.get("ssh_ready_s") is not None:
                    res["marker_wait_s"] = round(
                        res["marker_seen_s"] - res["ssh_ready_s"], 3)
                lines, done = run_probe(args, res, plog, t0)
                ok = done
                if not done:
                    res["error"] = "probe did not finish in %ds" % args.timeout_probe
            else:
                lines = []
    finally:
        # Block statistics before shutdown: evidence that the boot wrote to
        # the RAM overlay and not to the NVMe master (Amendment 4).
        res["blockstats"] = qmp_blockstats(qmp_path)
        # Collect first, then power off: shutdown_guest is best-effort and the
        # probe's output file is already fetched by now (see run_probe).
        shutdown_guest(args, qmp_path)
        t_end = time.time() + 120
        while proc.poll() is None and time.time() < t_end:
            time.sleep(0.5)
        if proc.poll() is None:
            # systemctl did not get through: ACPI power button, then QMP quit.
            qmp_powerdown(qmp_path)
            t_end = time.time() + 90
            while proc.poll() is None and time.time() < t_end:
                time.sleep(0.5)
        if proc.poll() is None:
            res["killed"] = True
            qmp_quit(qmp_path)
            try:
                proc.wait(timeout=30)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
        res["qemu_rc"] = proc.returncode
        res["duration_s"] = round(time.time() - t0, 1)
        con.close()
        qlog.close()

    with con.lock:
        serial_lines = list(con.lines)
    res["serial_lines"] = len(serial_lines)
    res["serial_log"] = log_path
    res["probe_log"] = plog
    res["probe_lines"] = len(lines)
    parsed = parse_ucd(lines)
    res["guest"] = parsed

    # ---- derive the reported markers -------------------------------------
    g = parsed
    clocks = g.get("clock", [])
    res["guest_kernel_epoch"] = (sorted(c["epoch"] - c["mono"] for c in clocks)[1]
                                 if len(clocks) >= 3 else
                                 (clocks[0]["epoch"] - clocks[0]["mono"]
                                  if clocks else None))
    gke = res["guest_kernel_epoch"]

    def at(mono):
        return None if (mono is None or gke is None) else mono + gke - t0

    units = g.get("unit", {})

    def unit_mono(name):
        m = js(units.get(name, {}).get("mono"))
        return m / 1e6 if m and m > 0 else None

    seeded = unit_mono("snapd.seeded.service")
    graphical = unit_mono("graphical.target")
    jfin = g.get("journal_final", {})
    jstart = g.get("journal", {})
    user_target = mono_of(jfin.get("user_graphical_target")
                          or jstart.get("user_graphical_target"))
    shell_started = mono_of(jfin.get("gnome_shell_started")
                            or jstart.get("gnome_shell_started"))
    live = js(g.get("ready_live", {}).get("mono"))
    journal_base = max([v for v in (user_target, shell_started) if v],
                       default=None)
    res["markers_mono"] = {
        "snapd_seeded": seeded,
        "graphical_target": graphical,
        "user_graphical_session_target": user_target,
        "gnome_shell_started": shell_started,
        "session_ready_live_poll": live,
        "session_ready_journal": journal_base,
        "settle_base": js(g.get("settle", {}).get("base")),
        "settle_source": g.get("settle", {}).get("source"),
    }
    res["markers_s"] = {
        "snapd_seeded": at(seeded),
        "graphical_target": at(graphical),
        "user_graphical_session_target": at(user_target),
        "gnome_shell_started": at(shell_started),
        "session_ready_live_poll": at(live),
        "session_ready_journal": at(journal_base),
    }
    # documented definition: session_ready = later of the two journal events;
    # the live poll is the fallback when the journal records are missing.
    sr = res["markers_s"]["session_ready_journal"]
    res["session_ready_source"] = "journal"
    if sr is None:
        sr = res["markers_s"]["session_ready_live_poll"]
        res["session_ready_source"] = "live-poll"
    if sr is None:
        sr = res["markers_s"]["graphical_target"]
        res["session_ready_source"] = "graphical.target"
    res["session_ready_s"] = sr

    # How long after the (journal) session-ready marker the probe actually
    # started, in guest-monotonic seconds.  Negative would mean probe load
    # inside the measured window; the passive wait above makes it >= 0.
    probe_mono = js(g.get("probe_start", {}).get("mono"))
    if probe_mono is not None and journal_base is not None:
        res["probe_start_after_marker_s"] = round(probe_mono - journal_base, 3)
    else:
        res["probe_start_after_marker_s"] = None

    mem150 = g.get("mem150", {})
    memcold = g.get("mem_after_coldread", {})
    totals = g.get("coldread_total", {})
    res["mem150"] = {
        "sunreclaim_kb": js(mem150.get("sunreclaim_kb")),
        "memavail_kb": js(mem150.get("memavail_kb")),
        "cached_kb": js(mem150.get("cached_kb")),
        "slab_kb": js(mem150.get("slab_kb")),
        "anon_kb": js(mem150.get("anon_kb")),
        "mono": js(mem150.get("mono")),
        # the anchor is the reported session-ready marker (guest mono); its
        # elapsed time equals markers_s.session_ready_journal, and delay_s is
        # how long after it the memory sample was actually taken (>= 150).
        "anchor_mono": js(mem150.get("anchor")),
        "anchor_s": at(js(mem150.get("anchor"))),
        "anchor_source": g.get("settle", {}).get("source"),
        "delay_s": js(mem150.get("delay_s")),
    }
    res["coldread"] = {
        "wall_s": js(totals.get("wall_s")),
        "files": js(totals.get("files")),
        "bytes": js(totals.get("bytes")),
        "cached_after_kb": js(memcold.get("cached_kb")),
        "sunreclaim_after_kb": js(memcold.get("sunreclaim_kb")),
        "per_mount": g.get("coldread", []),
        "diskdelta": g.get("diskdelta", {}),
    }
    # Seed partition usage (Amendment 3): every vfat mount, with ubuntu-seed
    # picked out as the one the size budget is measured against.
    seed_dfs = g.get("seed_df", []) or []
    res["seed_df"] = seed_dfs
    seed = {}
    for row in seed_dfs:
        if (row.get("mount") or "").endswith("ubuntu-seed"):
            seed = {k: js(row.get(k)) for k in
                    ("size_bytes", "used_bytes", "avail_bytes")}
            seed["mount"] = row.get("mount")
            break
    res["seed"] = seed

    res["analyze_boot"] = g.get("plain", {}).get("analyze_boot", "")
    res["analyze_critical"] = g.get("plain", {}).get("analyze_critical", "")
    res["analyze_blame"] = g.get("plain", {}).get("analyze_blame", "")
    res["plain"] = {k: v for k, v in g.get("plain", {}).items()
                    if k in ("snaps_total", "snaps_mounted", "snaps_dir_mb",
                             "snap_blob_bytes", "seed_mounts", "ip",
                             "failed_units", "modeenv", "kernel", "cmdline",
                             "seedsvc")}

    # ---- smoke summary ----------------------------------------------------
    # The values a smoke report compares between images: connection count,
    # AppArmor denials, failed units and the mount format mix.  The probe
    # prints them as "UCD <key> value=<n>"; older logs used a bare value,
    # which parse_ucd keeps in plain[].
    def scalar(key):
        v = g.get(key)
        if isinstance(v, dict):
            v = v.get("value")
        if v in (None, ""):
            v = g.get("plain", {}).get(key)
        return js(v)

    mounts = (g.get("plain", {}).get("snaps_mounted") or "")
    res["summary"] = {
        "snap_connections": scalar("snap_connections_count"),
        "avc_denied": scalar("avc_denied"),
        "failed_units": g.get("plain", {}).get("failed_units") or "",
        "mounts_squashfs": mounts.count("=squashfs"),
        "mounts_erofs": mounts.count("=erofs"),
        "snaps_total": js(g.get("plain", {}).get("snaps_total")),
        "snaps_dir_mb": js(g.get("plain", {}).get("snaps_dir_mb")),
    }
    res["ok"] = ok and res.get("transfer_error") is None

    with open(args.json, "w") as fh:
        json.dump(res, fh, indent=1, sort_keys=True)
    print(json.dumps({k: res[k] for k in (
        "variant", "kind", "index", "ok", "duration_s", "session_ready_s",
        "markers_s", "coldread", "mem150", "summary", "error", "killed")
        if k in res}, indent=1))
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
