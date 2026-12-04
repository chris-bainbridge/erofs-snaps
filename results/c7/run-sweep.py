#!/usr/bin/env python3
"""run-sweep.py -- resumable driver for the pre-registered C.7 IoT check.

Reads results/c7/plan.tsv (five blocks x two arms, seeded shuffling) and runs
one session per row:

    one fresh qcow2 RAM overlay -> 1 first boot -> 2 later boots on it

Each boot is results/c7/boot-c7.py (1 vCPU / 512 MB, headless).  A boot whose
window contains a cotenant's qemu above 100% of one CPU is INVALID, kept
in runs.csv and replaced (cap 3 replacements); a content failure is a result
and is never replaced.  A session whose last attempt for any scheduled boot
is invalid is MISSING.  Finished sessions (COMPLETE/MISSING) are skipped, and
one git commit is made per session.
"""
import argparse
import csv
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
PLAN = os.path.join(HERE, "plan.tsv")
SESSIONS = os.path.join(HERE, "sessions")
BOOT = os.path.join(HERE, "boot-c7.py")
GATE = os.path.join(REPO, "bench", "host-gate.py")
CACHE_DROP = os.path.join(REPO, "boot", "cache-drop.py")
LOG_PATH = os.path.join(HERE, "logs", "runner.log")
OVERLAYS = os.environ.get("C7_OVERLAY_DIR", os.path.join(os.environ.get("EROFS_SNAPS_RAM", "/tmp/erofs-snaps-ram"), "c7/overlays"))
MASTER_ROOT = os.environ.get("C7_MASTER_ROOT",
                             os.environ.get("EROFS_SNAPS_WORK", os.path.expanduser("~/erofs-snaps-work")) + "/c7")
SSH_KEY = os.environ.get("C7_SSH_KEY", os.environ.get("EROFS_SSH_KEY", ""))
CPUSET = os.environ.get("C7_CPUSET", "6")
SESSIONS_DIR = SESSIONS

os.makedirs(os.path.dirname(LOG_PATH), exist_ok=True)
os.makedirs(OVERLAYS, exist_ok=True)
LOG = open(LOG_PATH, "a", buffering=1)


def log(msg):
    line = "%s %s" % (time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), msg)
    print(line)
    LOG.write(line + "\n")


def http_json(port, path, timeout=5):
    try:
        with urllib.request.urlopen(
                "http://127.0.0.1:%d%s" % (port, path), timeout=timeout) as r:
            return json.load(r)
    except Exception:
        return None


def mac_in_use(mac):
    p = subprocess.run(["ps", "aux"], capture_output=True, text=True)
    return ("mac=%s" % mac) in p.stdout


def own_qemu_running():
    p = subprocess.run(["ps", "aux"], capture_output=True, text=True)
    for line in p.stdout.splitlines():
        if "c7-IoT-" in line and "grep" not in line:
            return True
    return False


def master_for(arm):
    return os.path.join(MASTER_ROOT, arm, "%s-master.img" % arm)


def start_gate(sid, mac, port):
    path = os.path.join(SESSIONS_DIR, sid, "host-sampler.log")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    err = open(os.path.join(SESSIONS_DIR, sid, "host-gate.log"), "w")
    p = subprocess.Popen(
        [sys.executable, GATE, "--log", path, "--port", str(port),
         "--our-mac", mac, "--our-name", "c7-", "--bind", "127.0.0.1",
         "--max-load", "16", "--max-busy", "0.50", "--cotenant-max", "100"],
        stdout=err, stderr=subprocess.STDOUT)
    for _ in range(50):
        if http_json(port, "/health") is not None:
            break
        time.sleep(0.2)
    return p


def wait_gate(port, timeout=7200):
    deadline = time.time() + timeout
    while time.time() < deadline:
        d = http_json(port, "/gate")
        if d and d.get("ok"):
            return True, d
        time.sleep(5)
    return False, d


def cache_drop(master):
    subprocess.run([sys.executable, CACHE_DROP, master],
                   capture_output=True)


def judge(boot_json, gate_port):
    """(valid, reasons, window) for one finished boot."""
    if not os.path.exists(boot_json):
        return False, ["content:no-boot-json"], {}
    d = json.load(open(boot_json))
    reasons = []
    t0 = d.get("t0_epoch")
    tend = d.get("t_end_epoch")
    win = http_json(gate_port, "/window?since=%s&until=%s"
                    % (t0 - 1 if t0 else 0, tend + 1 if tend else 0),
                    timeout=20) or {}
    if not d.get("ok"):
        reasons.append("content:" + (d.get("error") or "boot-failed"))
    if not win.get("samples"):
        reasons.append("no-host-samples")
    elif (win.get("max_qemu_other_cpu_pct") or 0) > 100:
        reasons.append("cotenant")
    if (d.get("cgroup_anon_bytes") or 0) > 16 * 1024**3:
        reasons.append("cgroup-anon")
    if (d.get("cgroup_memory_current_bytes") or 0) > 20 * 1024**3:
        reasons.append("cgroup-current")
    return (not reasons), reasons, win


def run_boot(arm, sid, kind, idx, attempt, mac, portal):
    out = os.path.join(SESSIONS_DIR, sid)
    overlay = os.path.join(OVERLAYS, "%s.qcow2" % sid)
    if kind == "first" and attempt > 1:
        try:
            os.unlink(overlay)
        except FileNotFoundError:
            pass
    tag = "%s-%s-%d" % (arm, kind, idx)
    jpath = os.path.join(out, "%s-attempt%d.json" % (tag, attempt))
    logdir = os.path.join(out, "logs")
    os.makedirs(logdir, exist_ok=True)
    cmd = [sys.executable, BOOT,
           "--master", master_for(arm), "--overlay", overlay,
           "--variant", arm, "--kind", kind, "--index", str(idx),
           "--outdir", logdir, "--json", jpath, "--mac", mac,
           "--ssh-port", "2399", "--cpuset", CPUSET, "--ssh-key", SSH_KEY,
           "--timeout-ssh", "600"]
    log("[%s] boot %s-%d attempt %d" % (sid, kind, idx, attempt))
    subprocess.run(cmd, stdout=open(os.path.join(logdir,
                                                 "%s-attempt%d.out" % (tag, attempt)), "w"),
                   stderr=subprocess.STDOUT)
    if not os.path.exists(jpath):
        return {"ok": False, "error": "boot-c7 produced no JSON"}, jpath
    return json.load(open(jpath)), jpath


CSV_FIELDS = ["sid", "block", "pos", "arm", "kind", "index", "attempt",
              "valid", "reasons", "ok", "ssh_ready_s", "seeded_s",
              "memavail_kb", "sunreclaim_kb", "cached_kb", "memtotal_kb",
              "psi_some", "psi_full", "oom_kill", "dmesg_kills",
              "seed_used_bytes", "seed_size_bytes", "conns_count",
              "conns_match", "failed_units", "mounts_squashfs",
              "mounts_erofs", "duration_s", "cotenant_max_pct", "load1_max",
              "host_samples", "mac", "started_utc", "master_sha256"]


def psi_from_raw(d):
    """Recover the two /proc/pressure/memory lines from the probe's raw line.

    The probe emits `UCD psi_memory some=some <fields> full=full <fields>`;
    the shell drops the quotes, so parse_pairs cannot keep the spaces.  The
    raw line is intact, so the analysis uses that.
    """
    for line in (d.get("guest") or {}).get("raw", []):
        m = re.search(r"psi_memory some=some (.+?) full=full (.+)$", line)
        if m:
            return "some " + m.group(1).strip(), "full " + m.group(2).strip()
    return "", ""


def row_for(sid, block, pos, arm, kind, idx, attempt, d, valid, reasons,
            win, conns_smoke, master_sha):
    mem = d.get("mem150") or {}
    psi = d.get("psi") or {}
    psi_some, psi_full = psi_from_raw(d)
    oom = d.get("oom") or {}
    seed = d.get("seed_df") or {}
    plain = d.get("plain") or {}
    mounts = plain.get("snaps_mounted") or ""
    conns = d.get("snap_connections") or []
    return {
        "sid": sid, "block": block, "pos": pos, "arm": arm, "kind": kind,
        "index": idx, "attempt": attempt,
        "valid": 1 if valid else 0, "reasons": ";".join(reasons),
        "ok": 1 if d.get("ok") else 0,
        "ssh_ready_s": d.get("ssh_ready_s"), "seeded_s": d.get("seeded_s"),
        "memavail_kb": mem.get("memavail_kb"),
        "sunreclaim_kb": mem.get("sunreclaim_kb"),
        "cached_kb": mem.get("cached_kb"),
        "memtotal_kb": mem.get("memtotal_kb"),
        "psi_some": psi_some, "psi_full": psi_full,
        "oom_kill": oom.get("oom_kill"),
        "dmesg_kills": oom.get("dmesg_kills"),
        "seed_used_bytes": seed.get("used_bytes"),
        "seed_size_bytes": seed.get("size_bytes"),
        "conns_count": len(conns),
        "conns_match": 1 if sorted(conns) == sorted(conns_smoke) else 0,
        "failed_units": plain.get("failed_units"),
        "mounts_squashfs": mounts.count("=squashfs"),
        "mounts_erofs": mounts.count("=erofs"),
        "duration_s": d.get("duration_s"),
        "cotenant_max_pct": win.get("max_qemu_other_cpu_pct"),
        "load1_max": win.get("max_load1"),
        "host_samples": win.get("samples") and len(win["samples"]),
        "mac": d.get("mac"), "started_utc": d.get("started_utc"),
        "master_sha256": master_sha,
    }


def append_rows(sid, rows):
    path = os.path.join(SESSIONS_DIR, sid, "runs.csv")
    new = not os.path.exists(path)
    with open(path, "a", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=CSV_FIELDS)
        if new:
            w.writeheader()
        for r in rows:
            w.writerow(r)


def git_commit(sid, status, detail):
    subprocess.run(["git", "-C", REPO, "add", "results/c7"], check=False)
    p = subprocess.run(["git", "-C", REPO, "diff", "--cached", "--quiet"])
    if p.returncode == 0:
        return
    msg = ("c7: session %s (%s)\n\n"
           "Pre-registered C.7 IoT check, plan.tsv order.  One fresh RAM\n"
           "overlay, 1 first boot + 2 later boots at 512 MB; validity per\n"
           "the Amendment 6 co-tenant rule with replacement (cap 3).\n\n"
           "%s\n" % (sid, status, detail))
    subprocess.run(["git", "-C", REPO, "commit", "-q", "-F", "-"],
                   input=msg.encode(), check=False)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--plan", default=PLAN)
    ap.add_argument("--only", default="", help="run one session id")
    args = ap.parse_args()
    if not SSH_KEY:
        ap.error("set C7_SSH_KEY or EROFS_SSH_KEY to the private key the image authorises")
    conns_smoke = ["network:console-conf:network->-"]
    missing_streak = 0
    with open(args.plan) as fh:
        rows = [r for r in csv.DictReader(fh, delimiter="\t")]
    for i, r in enumerate(rows):
        sid, arm = r["sid"], r["arm"]
        out = os.path.join(SESSIONS_DIR, sid)
        if args.only and sid != args.only:
            continue
        if os.path.exists(os.path.join(out, "COMPLETE")) or \
                os.path.exists(os.path.join(out, "MISSING")):
            log("[%s] already finished; skip" % sid)
            continue
        if own_qemu_running():
            log("[%s] another c7 qemu is running; refusing" % sid)
            return 4
        if mac_in_use(r["mac"]):
            log("[%s] MAC %s is in use; refusing" % (sid, r["mac"]))
            return 4
        os.makedirs(out, exist_ok=True)
        master = master_for(arm)
        master_sha = open(master + ".sha256").read().split()[0]
        cache_drop(master)
        portal = 19000 + i
        gate = start_gate(sid, r["mac"], portal)
        try:
            ok, gd = wait_gate(portal)
            if not ok:
                log("[%s] host not quiet for 2 h: %s" % (sid, gd))
                with open(os.path.join(HERE, "PAUSED-REPORT.txt"), "w") as fh:
                    fh.write("PAUSED before %s: host not quiet\n" % sid)
                return 3
            log("[%s] start arm=%s block=%s pos=%s mac=%s"
                % (sid, arm, r["block"], r["pos"], r["mac"]))
            session_rows = []
            seq = [("first", 1), ("later", 1), ("later", 2)]
            missing = []
            for kind, idx in seq:
                valid_this = False
                for attempt in range(1, 5):
                    d, jpath = run_boot(arm, sid, kind, idx, attempt,
                                        r["mac"], portal)
                    valid, reasons, win = judge(jpath, portal)
                    row = row_for(sid, r["block"], r["pos"], arm, kind, idx,
                                  attempt, d, valid, reasons, win,
                                  conns_smoke, master_sha)
                    session_rows.append(row)
                    log("[%s] %s-%d attempt %d valid=%s %s ssh=%s seeded=%s"
                        % (sid, kind, idx, attempt, int(valid),
                           ";".join(reasons), d.get("ssh_ready_s"),
                           d.get("seeded_s")))
                    if valid:
                        valid_this = True
                        break
                    contention = all(x in ("cotenant", "no-host-samples",
                                           "cgroup-anon", "cgroup-current")
                                     for x in reasons)
                    if not contention:
                        break
                    ok, _ = wait_gate(portal)
                    if not ok:
                        break
                if not valid_this:
                    missing.append("%s-%d" % (kind, idx))
            append_rows(sid, session_rows)
            status = "COMPLETE" if not missing else "MISSING"
            detail = "scheduled boots: " + ", ".join(
                "%s:%s" % (x, "missing" if x in missing else "valid")
                for x in ("first-1", "later-1", "later-2"))
            with open(os.path.join(out, "SUMMARY.txt"), "w") as fh:
                fh.write(detail + "\n")
            if status == "COMPLETE":
                open(os.path.join(out, "COMPLETE"), "w").write(
                    "complete %s\n" % time.strftime("%Y-%m-%dT%H:%M:%SZ",
                                                    time.gmtime()))
                missing_streak = 0
            else:
                open(os.path.join(out, "MISSING"), "w").write(
                    "missing: %s\n" % ", ".join(missing))
                missing_streak += 1
            log("[%s] %s: %s" % (sid, status, detail))
            git_commit(sid, status, detail)
            if missing_streak >= 3:
                with open(os.path.join(HERE, "PAUSED-REPORT.txt"), "w") as fh:
                    fh.write("PAUSED: 3 consecutive sessions with a missing "
                             "slot; last %s\n" % sid)
                log("PAUSED after %d missing slots" % missing_streak)
                return 3
        finally:
            gate.terminate()
            try:
                gate.wait(timeout=10)
            except subprocess.TimeoutExpired:
                gate.kill()
    log("runner done")
    return 0


if __name__ == "__main__":
    sys.exit(main())
