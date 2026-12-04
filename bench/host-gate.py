#!/usr/bin/env python3
"""host-gate.py -- 1 Hz host contention sampler + pre-run gate for a session.

Step 3c contention guard (pre-registered in results/step3c/PROTOCOL.md).
The Step 3b A/A session was wrecked by cotenants' VMs: host load1 rose from
5 to 48, launches went from 2.4 s to 10.6 s and the pre-session load gate
never fired because it only looked once, before boot.

This process:

* samples the host once per second and logs one line per sample to --log:
  epoch, iso time, load1, load5, aggregate CPU busy fraction, and the summed
  CPU% of every qemu process that is NOT ours (read-only /proc scan; other
  VMs are never signalled, reniced or re-pinned).  Since the Step 6 amendment
  it also logs pswpin/pswpout from /proc/vmstat and MemAvailable from
  /proc/meminfo, and since amendment 1a our own qemu's VmSwap.  Host-wide
  swap traffic is a covariate; only *our* VmSwap growth, non-resident pages of
  our RAM-resident disk files (/residency) and MemAvailable below 8 GiB
  invalidate a run;
* answers the guest over HTTP so guest-run.py can pause before each run until
  `load1 < max_load` and `busy over the last 10 s < max_busy`;
* answers /window for the launch window, so the guest can join the host
  samples that overlap one run (max load1, mean busy).

Definitions (pre-registered):
  busy      = (total - idle - iowait) / total from /proc/stat "cpu" deltas,
              total = user+nice+system+idle+iowait+irq+softirq+steal
  ours      = the qemu process whose PID is in --our-pid-file, or whose
              command line carries --our-mac, or whose -name is --our-name
              (Step 3e: the 3c detector matched the MAC only, so a process
              without a mac= token, an upper-case MAC or a stale mac file
              would count our own VM as a co-tenant)
  other qemu CPU% = sum over non-ours qemu of d(utime+stime)/hz/interval*100
              (100 = one full host CPU; may exceed 100 across cores)

Step 3e co-tenant guard (pre-registered in results/step3e/PROTOCOL.md):
the Step 3d slow tail coincided with a cotenant's VM at ~400% CPU, which
the host-wide busy guard (0.50 of 32 CPUs) could not see.  The gate stays
closed while the *other qemu* CPU%, averaged over the previous 10 s, is
>= --cotenant-max (100 = one full host CPU), and /window reports the maximum
other-qemu sample inside a launch window so the guest can invalidate it.

Endpoints (JSON): /health, /stats, /gate,
/window?since=<epoch>&until=<epoch>, /residency.
"""
import argparse
import ctypes
import json
import os
import re
import signal
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

STOP = threading.Event()
LOCK = threading.Lock()
RES_LOCK = threading.Lock()   # serialises the (heavy) residency scans
SAMPLES = []           # [{t, load1, load5, busy, qemu_other_cpu_pct, n_other,
                       #   pswpin, pswpout, mem_available_kb, our_vmswap_kb}]


def read_cpu_total():
    """Aggregate /proc/stat cpu line: (total, idle+iowait)."""
    with open("/proc/stat") as fh:
        fields = [int(x) for x in fh.readline().split()[1:]]
    while len(fields) < 8:
        fields.append(0)
    total = sum(fields[:8])
    return total, fields[3] + fields[4]


def read_our_vmswap_kb(our_pid_file):
    """VmSwap (KiB) of our own qemu, or -1 when unknown.

    Step 6 amendment 1a: the `swap` reason that matters is *our* pages being
    swapped out, and qemu's anonymous memory (guest RAM) is the only large
    swappable object we own.  Re-read from /proc/<pid>/status on every sample,
    so a restarted qemu is picked up and a stale pid file yields -1 rather
    than a false zero.
    """
    pid = read_pid_file(our_pid_file)
    if pid is None:
        return -1
    try:
        with open(f"/proc/{pid}/status") as fh:
            for line in fh:
                if line.startswith("VmSwap:"):
                    return int(line.split()[1])
    except (OSError, ValueError):
        return -1
    return -1


def read_swap_and_mem():
    """(pswpin, pswpout, MemAvailable KiB) from /proc/vmstat + /proc/meminfo.

    pswpin/pswpout are cumulative since boot and are recorded as covariates
    only (Step 6 amendment 1a: host-wide swap traffic is almost continuous on
    this shared host, so it cannot invalidate a run).  MemAvailable still
    carries the pre-registered floor.
    """
    pswpin = pswpout = 0
    with open("/proc/vmstat") as fh:
        for line in fh:
            if line.startswith("pswpin "):
                pswpin = int(line.split()[1])
            elif line.startswith("pswpout "):
                pswpout = int(line.split()[1])
    mem_available = -1
    with open("/proc/meminfo") as fh:
        for line in fh:
            if line.startswith("MemAvailable:"):
                mem_available = int(line.split()[1])
                break
    return pswpin, pswpout, mem_available


# ----------------------------------------------------- ramdisk residency
# Step 6 amendment 1a, condition (ii): a run is `swap`-invalid if any page of
# our RAM-resident disk files is not resident.  fincore (util-linux 2.41,
# --json) reports page-cache pages per file and is verified to work on tmpfs
# as the non-root host user; it is combined with a direct mincore() over the
# file's *allocated* (SEEK_DATA) extents, because cachestat's evicted counter
# only remembers the last few evictions.  Sparse holes are not allocated and
# therefore not counted as missing.
PAGE_SIZE = os.sysconf("SC_PAGE_SIZE")
PROT_READ, MAP_SHARED = 1, 1
_libc = ctypes.CDLL("libc.so.6", use_errno=True)
_libc.mmap.restype = ctypes.c_void_p
_libc.mmap.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_int,
                       ctypes.c_int, ctypes.c_int, ctypes.c_longlong]
_libc.munmap.argtypes = [ctypes.c_void_p, ctypes.c_size_t]
_libc.mincore.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_char_p]
MINCORE_CHUNK = 256 * 1024 * 1024     # pages held by one mincore() call


def data_extents(fd, size):
    """[(start, end)] of the file's allocated extents via SEEK_DATA/SEEK_HOLE."""
    out = []
    off = 0
    while off < size:
        try:
            start = os.lseek(fd, off, os.SEEK_DATA)
        except OSError:                 # ENXIO: no data after off
            break
        try:
            end = os.lseek(fd, start, os.SEEK_HOLE)
        except OSError:
            end = size
        end = min(end, size)
        if end <= start:
            break
        out.append((start, end))
        off = end
    return out


def mincore_nonresident_pages(path):
    """Non-resident pages inside the allocated extents of `path`."""
    with open(path, "rb") as fh:
        fd = fh.fileno()
        size = os.fstat(fd).st_size
        missing = 0
        scanned = 0
        for start, end in data_extents(fd, size):
            pos = start
            while pos < end:
                length = min(end - pos, MINCORE_CHUNK)
                length = min((length + PAGE_SIZE - 1) // PAGE_SIZE * PAGE_SIZE,
                             size - pos)
                if length <= 0:
                    break
                addr = _libc.mmap(None, length, PROT_READ, MAP_SHARED, fd, pos)
                if addr in (None, ctypes.c_void_p(-1).value):
                    raise OSError(ctypes.get_errno(), f"mmap failed: {path}")
                try:
                    npages = (length + PAGE_SIZE - 1) // PAGE_SIZE
                    vec = ctypes.create_string_buffer(npages)
                    if _libc.mincore(addr, length, vec) != 0:
                        raise OSError(ctypes.get_errno(),
                                      f"mincore failed: {path}")
                    raw = vec.raw
                    scanned += npages
                    missing += npages - sum(1 for b in raw if b & 1)
                finally:
                    _libc.munmap(addr, length)
                pos += length
    return {"pages_scanned": scanned, "nonresident_pages": missing}


def fincore_pages(path):
    """fincore --json view of one file: (pages, size, res, evicted_pages)."""
    p = subprocess.run(["fincore", "--json", "-b", "--output="
                        "FILE,PAGES,SIZE,RES,EVICTED_PAGES", "--", path],
                       capture_output=True, text=True, timeout=120)
    if p.returncode != 0:
        raise RuntimeError(f"fincore rc={p.returncode}: {p.stderr.strip()}")
    ent = json.loads(p.stdout)["fincore"][0]
    return {"pages": int(ent["pages"]), "size": int(ent["size"]),
            "res": int(ent["res"]), "evicted_pages": int(ent["evicted_pages"])}


def residency_dir_files(directory):
    """Disk files of a RAM session: *.qcow2 plus the UEFI variable store."""
    if not directory or not os.path.isdir(directory):
        return []
    out = []
    for name in sorted(os.listdir(directory)):
        if name.endswith(".qcow2") or name == "VARS.fd":
            path = os.path.join(directory, name)
            if os.path.isfile(path):
                out.append(path)
    return out


def residency_status(directory, files_manifest=""):
    """Measure page residency of the RAM session's disk files (pure-ish).

    Returns {"ok": bool, "t": epoch, "dir": ..., "method": "fincore+mincore",
    "files": [...], "nonresident_pages": N}.  `ok` is False (with `error`)
    when no directory is configured; the guest only *requires* a result for
    RAM-resident sessions.
    """
    if not directory:
        return {"ok": False, "error": "no --residency-dir configured",
                "nonresident_pages": None, "files": []}
    if files_manifest:
        try:
            with open(files_manifest) as fh:
                files = json.load(fh)["files"]
        except (OSError, ValueError, KeyError) as err:
            return {"ok": False, "error": f"cannot read QMP file list: {err}",
                    "nonresident_pages": None, "files": []}
    else:
        files = residency_dir_files(directory)
    if not files:
        return {"ok": False, "error": f"no disk files under {directory}",
                "nonresident_pages": None, "files": []}
    rows = []
    total = 0
    with RES_LOCK:
        for path in files:
            row = {"file": path, "bytes": os.path.getsize(path)}
            try:
                fc = fincore_pages(path)
                row.update(fc)
            except Exception as err:        # noqa: BLE001
                row["fincore_error"] = str(err)
            try:
                mc = mincore_nonresident_pages(path)
                row.update(mc)
            except Exception as err:        # noqa: BLE001
                row["mincore_error"] = str(err)
            if row.get("fincore_error") and row.get("mincore_error"):
                total = None
            elif total is not None:
                total += (row.get("evicted_pages") or 0) + \
                    (row.get("nonresident_pages") or 0)
            rows.append(row)
    return {"ok": total is not None, "t": time.time(), "dir": directory,
            "source": files_manifest or "directory scan",
            "method": "fincore(util-linux)+mincore(SEEK_DATA extents)",
            "files": rows, "nonresident_pages": total}


def read_pid_file(path):
    """PID from a qemu.pid file, or None (file absent / unreadable / stale)."""
    if not path:
        return None
    try:
        with open(path) as fh:
            return int(fh.read().strip())
    except (OSError, ValueError):
        return None


def parse_qemu_argv(argv, pid=None, our_mac="", our_name="", our_pid=None):
    """Classify one qemu command line -> {"mac", "name", "ours"}.

    `ours` is true for any of: the recorded qemu PID (--our-pid-file), the
    MAC from --our-mac, or the -name value from --our-name.  Matching any one
    of them is deliberate: a stale/typo'd MAC must not let our own VM be
    counted as a co-tenant, and a PID file alone would miss a qemu process
    the driver did not record.
    """
    args = [a for a in argv if a]
    cmd = b" ".join(args).decode("utf-8", "replace")
    m = re.search(r"mac=([0-9a-fA-F:]+)", cmd, re.IGNORECASE)
    mac = m.group(1).lower() if m else ""
    name = ""
    for i, tok in enumerate(args[:-1]):
        if tok == b"-name":
            name = args[i + 1].decode("utf-8", "replace").split(",")[0]
            break
    ours = False
    if our_pid is not None and pid is not None and pid == our_pid:
        ours = True
    if our_mac and mac and mac == our_mac.strip().lower():
        ours = True
    if our_name and name.startswith(our_name):
        ours = True
    return {"mac": mac, "name": name, "ours": ours}


def qemu_procs(our_mac, our_name="", our_pid_file=""):
    """Return [(pid, is_ours)] for every qemu process."""
    our_pid = read_pid_file(our_pid_file)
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
        info = parse_qemu_argv(argv, pid=int(entry), our_mac=our_mac,
                               our_name=our_name, our_pid=our_pid)
        out.append((int(entry), info["ours"]))
    return out


def proc_cpu_ticks(pid):
    try:
        with open(f"/proc/{pid}/stat") as fh:
            data = fh.read()
        fields = data.rsplit(")", 1)[1].split()
        return int(fields[11]) + int(fields[12])   # utime + stime
    except (OSError, IndexError):
        return None


def sampler(log_path, our_mac, our_name="", our_pid_file="", interval=1.0):
    hz = os.sysconf("SC_CLK_TCK")
    log = open(log_path, "w", buffering=1)
    log.write("t_epoch,iso,load1,load5,busy,qemu_other_cpu_pct,n_other_qemu,"
              "pswpin,pswpout,mem_available_kb,our_vmswap_kb,other_qemu_pids\n")
    prev_cpu = read_cpu_total()
    prev_t = time.time()
    prev_ticks = {}
    while not STOP.is_set():
        now = time.time()
        cpu = read_cpu_total()
        load = open("/proc/loadavg").read().split()
        procs = qemu_procs(our_mac, our_name, our_pid_file)
        pswpin, pswpout, mem_available = read_swap_and_mem()
        our_vmswap = read_our_vmswap_kb(our_pid_file)
        dt = now - prev_t
        dtotal = cpu[0] - prev_cpu[0]
        dbusy = dtotal - (cpu[1] - prev_cpu[1])
        busy = (dbusy / dtotal) if dtotal > 0 else 0.0
        ticks = {}
        for pid, ours in procs:
            if ours:
                continue
            t = proc_cpu_ticks(pid)
            if t is not None:
                ticks[pid] = t
        other_pct = 0.0
        for pid, t in ticks.items():
            if pid in prev_ticks and dt > 0:
                other_pct += 100.0 * (t - prev_ticks[pid]) / hz / dt
        sample = {
            "t": now,
            "load1": float(load[0]),
            "load5": float(load[1]),
            "busy": round(busy, 4),
            "qemu_other_cpu_pct": round(other_pct, 1),
            "n_other": len(ticks),
            "pswpin": pswpin,
            "pswpout": pswpout,
            "mem_available_kb": mem_available,
            "our_vmswap_kb": our_vmswap,
        }
        with LOCK:
            SAMPLES.append(sample)
        log.write("%.3f,%s,%.2f,%.2f,%.4f,%.1f,%d,%d,%d,%d,%d,%s\n" % (
            now, time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now)),
            sample["load1"], sample["load5"], sample["busy"],
            sample["qemu_other_cpu_pct"], sample["n_other"],
            pswpin, pswpout, mem_available, our_vmswap,
            " ".join(str(p) for p in sorted(ticks))))
        prev_cpu, prev_t, prev_ticks = cpu, now, ticks
        STOP.wait(interval)
    log.close()


def busy_over(seconds):
    with LOCK:
        cutoff = time.time() - seconds
        recent = [s for s in SAMPLES if s["t"] >= cutoff]
    if not recent:
        return None, 0
    return sum(s["busy"] for s in recent) / len(recent), len(recent)


def cotenant_over(seconds):
    """(mean, max, n) of host_qemu_other_cpu_pct over the previous `seconds`."""
    with LOCK:
        cutoff = time.time() - seconds
        recent = [s for s in SAMPLES if s["t"] >= cutoff]
    if not recent:
        return None, None, 0
    vals = [s["qemu_other_cpu_pct"] for s in recent]
    return sum(vals) / len(vals), max(vals), len(vals)


def snapshot(max_load, max_busy, max_cotenant=100.0, need=9):
    busy10, n10 = busy_over(10.0)
    co_mean, co_max, co_n = cotenant_over(10.0)
    with LOCK:
        last = SAMPLES[-1] if SAMPLES else None
    if last is None:
        return {"ready": False, "ok": False, "samples": 0}
    out = {
        "now": time.time(),
        "load1": last["load1"],
        "load5": last["load5"],
        "busy_1s": last["busy"],
        "busy_10s": busy10,
        "samples_10s": n10,
        "ready": n10 >= need,
        "qemu_other_cpu_pct": last["qemu_other_cpu_pct"],
        "qemu_other_cpu_10s": co_mean,
        "qemu_other_cpu_max_10s": co_max,
        "qemu_other_samples_10s": co_n,
        "max_load1": max_load,
        "max_busy_10s": max_busy,
        "max_qemu_other_cpu_pct": max_cotenant,
        "samples": len(SAMPLES),
        # Step 6 amendment: host memory headroom and swap counters
        "mem_available_kb": last.get("mem_available_kb"),
        "pswpin": last.get("pswpin"),
        "pswpout": last.get("pswpout"),
    }
    reasons = []
    if not out["ready"]:
        reasons.append("not-ready")
    if not last["load1"] < max_load:
        reasons.append(f"load1-{last['load1']:.1f}")
    if busy10 is None or busy10 >= max_busy:
        reasons.append("busy-10s")
    if co_mean is None or co_mean >= max_cotenant:
        reasons.append("cotenant-qemu")
    out["blocked_by"] = reasons
    out["ok"] = not reasons
    return out


def window_stats(samples, since, until):
    """Aggregate host samples overlapping [since, until] (pure; testable).

    The join is deliberately the pre-registered one: a sample whose 1 s
    measurement interval touches the window (one sample of slop on each
    side) is included.  Since the Step 6 amendment the guest asks for a
    *fixed* 3 s window from exec rather than the whole launch window, so the
    slop is bounded in absolute terms (<=1 s on each side).
    """
    sel = [s for s in samples
           if s["t"] >= since - 1.0 and s["t"] <= until + 1.0]
    if not sel:
        return {"n": 0, "error": "no samples in window"}
    out = {
        "n": len(sel),
        "since": since,
        "until": until,
        "max_load1": max(s["load1"] for s in sel),
        "mean_busy": sum(s["busy"] for s in sel) / len(sel),
        "max_busy": max(s["busy"] for s in sel),
        "mean_qemu_other_cpu_pct":
            sum(s["qemu_other_cpu_pct"] for s in sel) / len(sel),
        "max_qemu_other_cpu_pct": max(s["qemu_other_cpu_pct"] for s in sel),
        "samples": [[round(s["t"], 3), s["load1"], s["busy"],
                     s["qemu_other_cpu_pct"]] for s in sel],
        "now": time.time(),
    }
    # Swap guards (Step 6 amendment 1a).  The invalidating signal is *our own*
    # qemu's VmSwap growing across the window; host-wide pswpin/pswpout are
    # logged as covariates only (they are almost always non-zero here) and
    # MemAvailable keeps its pre-registered floor.  A sample missing a field
    # (an old log) yields null rather than a false zero.
    if all("our_vmswap_kb" in s and s["our_vmswap_kb"] is not None
           and s["our_vmswap_kb"] >= 0 for s in sel):
        out["our_vmswap_delta_kb"] = max(s["our_vmswap_kb"] for s in sel) - \
            min(s["our_vmswap_kb"] for s in sel)
        out["our_vmswap_max_kb"] = max(s["our_vmswap_kb"] for s in sel)
    else:
        out["our_vmswap_delta_kb"] = None
        out["our_vmswap_max_kb"] = None
    if all("pswpin" in s and "pswpout" in s for s in sel):
        out["pswpin_delta"] = max(s["pswpin"] for s in sel) - \
            min(s["pswpin"] for s in sel)
        out["pswpout_delta"] = max(s["pswpout"] for s in sel) - \
            min(s["pswpout"] for s in sel)
    else:
        out["pswpin_delta"] = out["pswpout_delta"] = None
    if all("mem_available_kb" in s and s["mem_available_kb"] >= 0
           for s in sel):
        out["min_mem_available_kb"] = min(s["mem_available_kb"] for s in sel)
    else:
        out["min_mem_available_kb"] = None
    return out


def window(since, until):
    """Host samples whose 1 s measurement interval touches [since, until]."""
    with LOCK:
        samples = list(SAMPLES)
    return window_stats(samples, since, until)


def make_handler(max_load, max_busy, max_cotenant=100.0, residency_dir="",
                 residency_files=""):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.0"

        def log_message(self, *a):   # keep the session log quiet
            pass

        def do_GET(self):
            u = urlparse(self.path)
            if u.path == "/health":
                body = {"ok": True, "samples": len(SAMPLES)}
            elif u.path == "/stats":
                body = snapshot(max_load, max_busy, max_cotenant)
            elif u.path == "/gate":
                body = snapshot(max_load, max_busy, max_cotenant)
            elif u.path == "/residency":
                body = residency_status(residency_dir, residency_files)
            elif u.path == "/window":
                q = parse_qs(u.query)
                try:
                    since = float(q["since"][0])
                    until = float(q["until"][0])
                except (KeyError, ValueError):
                    self.send_error(400, "since/until required")
                    return
                body = window(since, until)
            else:
                self.send_error(404)
                return
            data = json.dumps(body).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    return Handler


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--log", required=True)
    ap.add_argument("--bind",
                    default="127.0.0.1,%s"
                    % os.environ.get("EROFS_SNAPS_HOST_IP", "10.0.2.2"),
                    help="comma-separated addresses to listen on")
    ap.add_argument("--port", type=int, default=18081)
    ap.add_argument("--our-mac", default="", help="MAC of our qemu (excluded)")
    ap.add_argument("--our-name", default="", help="qemu -name of ours (excluded)")
    ap.add_argument("--our-pid-file", default="",
                    help="qemu.pid of ours, re-read on every sample (excluded)")
    ap.add_argument("--residency-dir", default="",
                    help="RAM session directory whose disk files are checked "
                         "for page residency by /residency (amendment 1a)")
    ap.add_argument("--residency-files", default="",
                    help="JSON manifest written from QMP query-block; when set, "
                         "residency checks use exactly those image files")
    ap.add_argument("--max-load", type=float, default=16.0)
    ap.add_argument("--max-busy", type=float, default=0.50)
    ap.add_argument("--cotenant-max", type=float, default=100.0,
                    help="gate stays closed while the other-qemu CPU%%, "
                         "averaged over the previous 10 s, is >= this")
    ap.add_argument("--interval", type=float, default=1.0)
    args = ap.parse_args()

    def bye(*_a):
        STOP.set()
        sys.exit(0)

    signal.signal(signal.SIGTERM, bye)
    signal.signal(signal.SIGINT, bye)

    t = threading.Thread(target=sampler, daemon=True,
                         args=(args.log, args.our_mac, args.our_name,
                               args.our_pid_file, args.interval))
    t.start()
    handler = make_handler(args.max_load, args.max_busy, args.cotenant_max,
                           args.residency_dir, args.residency_files)
    servers = []
    for addr in [a.strip() for a in args.bind.split(",") if a.strip()]:
        try:
            srv = ThreadingHTTPServer((addr, args.port), handler)
        except OSError as err:
            print(f"host-gate: cannot listen on {addr}:{args.port}: {err}",
                  file=sys.stderr, flush=True)
            continue
        servers.append(srv)
    if not servers:
        print("host-gate: no listener, aborting", file=sys.stderr, flush=True)
        STOP.set()
        sys.exit(1)
    print(f"host-gate: sampler -> {args.log}; listening on "
          f"{', '.join(f'{a}:{args.port}' for a in
                       [x.strip() for x in args.bind.split(',') if x.strip()])}",
          flush=True)
    for srv in servers:
        threading.Thread(target=srv.serve_forever, daemon=True).start()
    while not STOP.is_set():
        time.sleep(0.5)


if __name__ == "__main__":
    main()
