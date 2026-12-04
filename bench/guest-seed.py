#!/usr/bin/env python3
"""guest-seed.py -- Session S: seeding-proxy benchmark inside the bench guest.

One S run, after `echo 3 > /proc/sys/vm/drop_caches`:

  (a) mount all set (c) images of one configuration in parallel and measure
      the wall time until the last mount returns;
  (b) `find <all mounts> -xdev -printf ... | wc -l` and a `stat` of every
      entry;
  (c) fc-cache over the mounted font directories and gtk-update-icon-cache
      over the mounted icon themes.  Both caches are written outside the
      read-only images: FC_CACHEDIR/XDG_CACHE_HOME point at a guest tmpfs,
      and each icon theme is exposed through an overlayfs whose upper layer
      is also on tmpfs, so no image (and no data disk) is ever written;
  (d) unmount everything.

The composite metric is (a)+(b)+(c) wall time.  Per phase: wall time, data
disk read sectors and write sectors separately, guest CPU ticks, and
Cached/Slab before/after.

Scheduling, validity, pause and replacement rules are the Step 3e/P ones as
amended (fixed 3 s guard window from the start of phase (a), the `swap`
reason, in-block replacement capped at 50% of N); the guard helpers are
imported from bench/guest-run.py so both runners cannot drift.

Configurations (pre-registered): A0 loop, A1 loop, and A6/A9/AH each loop and
file-backed (noloop).  Images are the set (c) arm images built by
guest/build-set-c.sh / the B.2 build step.

usage (in the guest, as root):
  guest-seed.py --configs A0,A1,A6,A6-file,A9,A9-file,AH,AH-file \
                --n 30 --warmup 3 --seed 20261224 --profile nvme \
                --out /mnt/data/bench/seed-runs.csv --meta ...json
"""
import argparse
import csv
import glob
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from collections import deque

HERE = os.path.dirname(os.path.abspath(__file__))


def load_guest_run():
    spec = importlib.util.spec_from_file_location(
        "guest_run", os.path.join(HERE, "guest-run.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


gr = load_guest_run()

PAYLOAD_DIR = "/mnt/data/payloads"
WORK = "/mnt/data/work"
DATA_DISK = "vdb"
S_ROOT = "/run/bench-s"          # tmpfs (systemd /run); never the data disk
BFILE_ROOT = "/run/bench-s-img"  # file-backed mount points (plain dirs)

# set (c): the 24 Ubuntu Core Desktop seed snaps (README "Payload set (c)").
SET_C = [
    "accountsservice", "avahi", "bare", "bluez", "bolt", "core24", "core26",
    "core26-desktop-variant", "fprintd", "geoclue", "gnome-desktop-runtime",
    "gtk-common-themes", "kf6-core26", "network-manager", "pc-desktop",
    "pc-kernel", "pipewire", "plasma-core-desktop", "plasma-desktop-session",
    "provd", "snapd", "ubuntu-desktop-a11y", "ubuntu-desktop-init",
    "ubuntu-desktop-session",
]
CONFIGS = ["A0", "A1", "A6", "A6-file", "A9", "A9-file", "AH", "AH-file"]
SQUASHFS_ARMS = {"A0", "A1", "A2", "A3"}

COLUMNS = [
    "run", "block", "config", "arm", "mount_mode", "mounts_json",
    "warmup", "replacement",
    "profile", "seed", "payloads", "mounts_ok",
    "a_ms", "a_read_sectors", "a_write_sectors", "a_cpu_ticks",
    "a_cached_before_kb", "a_cached_after_kb",
    "a_slab_before_kb", "a_slab_after_kb", "a_mounts",
    "b_ms", "b_read_sectors", "b_write_sectors", "b_cpu_ticks",
    "b_cached_before_kb", "b_cached_after_kb",
    "b_slab_before_kb", "b_slab_after_kb", "b_entries",
    "c_ms", "c_read_sectors", "c_write_sectors", "c_cpu_ticks",
    "c_cached_before_kb", "c_cached_after_kb",
    "c_slab_before_kb", "c_slab_after_kb", "c_fontdirs", "c_iconthemes",
    "d_ms", "d_read_sectors", "d_write_sectors", "d_cpu_ticks",
    "d_cached_before_kb", "d_cached_after_kb",
    "d_slab_before_kb", "d_slab_after_kb",
    "composite_ms",
    "data_sectors_read", "data_sectors_written",
    "wait_s", "cotenant_wait_s", "steal_frac", "steal_frac_launch",
    "host_load1_max", "host_busy_mean", "host_qemu_other_cpu_pct",
    "host_qemu_other_cpu_max", "host_clock_offset_ms", "validity_window_s",
    "host_vmswap_delta_kb", "swap_nonresident_before", "swap_nonresident_after",
    "swap_residency_method",
    "host_pswpin_delta", "host_pswpout_delta", "host_mem_available_min_kb",
    "valid", "invalid_reason", "note",
]


def log(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def split_config(cfg):
    """'A6-file' -> ('A6', 'noloop'); 'A9' -> ('A9', 'loop')."""
    if cfg.endswith("-file"):
        return cfg[:-5], "noloop"
    return cfg, "loop"


def validate_configs(cfgs):
    for c in cfgs:
        arm, mode = split_config(c)
        if arm not in ("A0", "A1", "A6", "A9", "AH"):
            raise SystemExit(f"unknown S configuration {c!r}")
        if mode == "noloop" and arm in SQUASHFS_ARMS:
            raise SystemExit(f"{c}: squashfs has no file-backed mount")
    return cfgs


def shipped_snap(payload):
    cand = sorted(glob.glob(f"{PAYLOAD_DIR}/{payload}_*.snap"))
    if not cand:
        cand = sorted(glob.glob(f"{PAYLOAD_DIR}/{payload}.snap"))
    if len(cand) != 1:
        raise RuntimeError(f"{payload}: {len(cand)} shipped snaps "
                           f"({', '.join(cand)})")
    return cand[0]


# Optional manifest rows (results/stepS/images.tsv): (payload, arm) -> the
# image's path relative to the data-disk root.  Session S's set (c) images
# live under work-c/ (a `work/` tree holds the set (b) images a session P
# needs), so the path cannot be derived from the arm name alone.  Filled in
# by main() when --images-manifest is given; empty means derive as before.
MANIFEST_PATHS = {}


def manifest_image(payload, arm):
    rel = MANIFEST_PATHS.get((payload, arm))
    if not rel:
        return None
    path = "/mnt/data/" + rel
    if not os.path.isfile(path):
        raise RuntimeError(f"{arm}/{payload}: manifest path {path} missing")
    return path


def image_for(payload, arm):
    if arm == "A0":
        return shipped_snap(payload)
    path = manifest_image(payload, arm)
    if path:
        return path
    plain = f"{WORK}/{payload}/img/{arm}.img"
    if os.path.isfile(plain):
        return plain
    tagged = sorted(glob.glob(f"{WORK}/{payload}/img/{arm}_P*.img"))
    if len(tagged) == 1:
        return tagged[0]
    if not tagged:
        raise RuntimeError(f"missing image for {arm}/{payload}")
    raise RuntimeError(f"{arm}/{payload}: {len(tagged)} pcluster images")


def fstype(arm):
    return "squashfs" if arm in SQUASHFS_ARMS else "erofs"


def mount_plan(payloads, arm, mode):
    """Resolve each payload's image and mount mode for this configuration.

    The kernel snap is deliberately fixed to its shipped squashfs image in
    every configuration; the other payloads follow the selected arm/mode.
    """
    plan = []
    for payload in payloads:
        image_arm = "A0" if payload == "pc-kernel" else arm
        mount_mode = "loop" if payload == "pc-kernel" else mode
        plan.append({
            "payload": payload,
            "arm": image_arm,
            "image": image_for(payload, image_arm),
            "fstype": fstype(image_arm),
            "mount_mode": mount_mode,
        })
    return plan


# ------------------------------------------------------------------ phases

def disk_counters():
    """/sys/block/vdb/stat -> (read sectors, write sectors)."""
    with open(f"/sys/block/{DATA_DISK}/stat") as fh:
        f = fh.read().split()
    return int(f[2]), int(f[6])


def meminfo():
    out = {}
    with open("/proc/meminfo") as fh:
        for line in fh:
            k, v = line.split(":", 1)
            out[k] = int(v.split()[0])
    return out


def cpu_ticks():
    with open("/proc/stat") as fh:
        fields = [int(x) for x in fh.readline().split()[1:]]
    return sum(fields[:8])


class Phase:
    def __init__(self):
        self.t0 = None
        self.ms = 0.0
        self.read = self.write = 0
        self.cpu = 0
        self.cached_b = self.slab_b = 0
        self.cached_a = self.slab_a = 0
        self.extra = {}

    def start(self):
        self.cached_b = meminfo()["Cached"]
        self.slab_b = meminfo()["Slab"]
        self.cpu = cpu_ticks()
        self.read, self.write = disk_counters()
        self.t0 = time.monotonic()

    def stop(self):
        self.ms = (time.monotonic() - self.t0) * 1000.0
        self.read = disk_counters()[0] - self.read
        self.write = disk_counters()[1] - self.write
        self.cpu = cpu_ticks() - self.cpu
        mi = meminfo()
        self.cached_a, self.slab_a = mi["Cached"], mi["Slab"]

    def row(self, prefix, row):
        row[f"{prefix}_ms"] = f"{self.ms:.1f}"
        row[f"{prefix}_read_sectors"] = self.read
        row[f"{prefix}_write_sectors"] = self.write
        row[f"{prefix}_cpu_ticks"] = self.cpu
        row[f"{prefix}_cached_before_kb"] = self.cached_b
        row[f"{prefix}_cached_after_kb"] = self.cached_a
        row[f"{prefix}_slab_before_kb"] = self.slab_b
        row[f"{prefix}_slab_after_kb"] = self.slab_a
        for k, v in self.extra.items():
            row[f"{prefix}_{k}"] = v


def unmount_all(paths):
    for m in reversed(paths):
        for _ in range(3):
            if subprocess.run(["mountpoint", "-q", m]).returncode != 0:
                break
            subprocess.run(["umount", m], capture_output=True)


def clean_mounts(payloads):
    paths = [f"{S_ROOT}/{p}" for p in payloads]
    paths += [f"{BFILE_ROOT}/{p}" for p in payloads]
    paths += sorted(glob.glob(f"{S_ROOT}/ovl/*/merged"), reverse=True)
    unmount_all(paths)
    for d in (S_ROOT, BFILE_ROOT):
        if os.path.isdir(d):
            shutil.rmtree(d, ignore_errors=True)


def phase_a(plan):
    """Mount every payload image concurrently; wall = last return."""
    ph = Phase()
    for spec in plan:
        base = S_ROOT if spec["mount_mode"] == "loop" else BFILE_ROOT
        os.makedirs(f"{base}/{spec['payload']}", exist_ok=True)
    ph.start()
    procs = []
    for spec in plan:
        base = S_ROOT if spec["mount_mode"] == "loop" else BFILE_ROOT
        target = f"{base}/{spec['payload']}"
        opts = "ro,nodev" + (",loop" if spec["mount_mode"] == "loop" else "")
        procs.append((spec["payload"], target, subprocess.Popen(
            ["mount", "-t", spec["fstype"], "-o", opts,
             spec["image"], target],
            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)))
    ok = 0
    mounted = []
    failures = []
    for payload, target, p in procs:
        err = p.communicate()[1].decode(errors="replace").strip()
        if p.returncode == 0:
            ok += 1
            mounted.append(target)
        else:
            failures.append(f"{payload}:{err}")
    ph.stop()
    ph.extra = {"mounts": ok}
    return ph, ok, mounted, failures


def phase_b(mounts):
    ph = Phase()
    ph.start()
    quoted = " ".join("'" + m.replace("'", "'\\''") + "'" for m in mounts)
    out = subprocess.run(
        f"find {quoted} -xdev -printf '%p %y %s\\n' 2>/dev/null | wc -l",
        shell=True, capture_output=True, text=True)
    entries = int(out.stdout.strip() or 0)
    subprocess.run(
        f"find {quoted} -xdev -print0 2>/dev/null | "
        f"xargs -0 -r -n 200 stat -c '%n %s' >/dev/null",
        shell=True, capture_output=True, text=True)
    ph.stop()
    ph.extra = {"entries": entries}
    return ph, entries


def icon_theme_dirs(mounts):
    dirs = []
    for m in mounts:
        for d in sorted(glob.glob(f"{m}/usr/share/icons/*")):
            if os.path.isfile(os.path.join(d, "index.theme")):
                dirs.append(d)
    return dirs


def font_dirs(mounts):
    return [f"{m}/usr/share/fonts" for m in mounts
            if os.path.isdir(f"{m}/usr/share/fonts")]


def phase_c(mounts, scratch):
    ph = Phase()
    ph.start()
    fonts = font_dirs(mounts)
    if fonts:
        env = dict(os.environ,
                   FC_CACHEDIR=f"{scratch}/fontconfig",
                   XDG_CACHE_HOME=f"{scratch}/xdg-cache")
        os.makedirs(env["FC_CACHEDIR"], exist_ok=True)
        os.makedirs(env["XDG_CACHE_HOME"], exist_ok=True)
        subprocess.run(["fc-cache", "-f", *fonts], env=env,
                       capture_output=True, text=True)
    themes = icon_theme_dirs(mounts)
    ovl_root = f"{S_ROOT}/ovl"
    for i, theme in enumerate(themes):
        base = f"{ovl_root}/{i}"
        for d in ("upper", "work", "merged"):
            os.makedirs(f"{base}/{d}", exist_ok=True)
        p = subprocess.run(
            ["mount", "-t", "overlay", "overlay", "-o",
             f"lowerdir={theme},upperdir={base}/upper,workdir={base}/work",
             f"{base}/merged"], capture_output=True, text=True)
        if p.returncode != 0:
            continue
        subprocess.run(["gtk-update-icon-cache", "-f", "-t",
                        f"{base}/merged"], capture_output=True, text=True)
        subprocess.run(["umount", f"{base}/merged"], capture_output=True)
    ph.stop()
    ph.extra = {"fontdirs": len(fonts), "iconthemes": len(themes)}
    return ph


def phase_d(mounts):
    ph = Phase()
    ph.start()
    unmount_all(mounts)
    ph.stop()
    return ph


# --------------------------------------------------------------------- run

def run_one(opts, idx, block, cfg, pos, warmup=False, replacement=False):
    arm, mode = split_config(cfg)
    plan = mount_plan(opts.payloads, arm, mode)
    row = {c: "" for c in COLUMNS}
    row.update(run=idx, block=block, config=cfg, arm=arm, mount_mode=mode,
               mounts_json=json.dumps(plan, separators=(",", ":")),
               warmup=int(bool(warmup)), replacement=int(bool(replacement)),
               profile=opts.profile, seed=opts.seed,
               payloads=len(opts.payloads))
    invalid = []
    clean_mounts(opts.payloads)

    wait_s, cotenant_wait_s, gate_st = gr.gate_wait(opts)
    row["wait_s"] = f"{wait_s:.1f}"
    row["cotenant_wait_s"] = f"{cotenant_wait_s:.1f}"
    opts.gate_waited_total += wait_s
    opts.cotenant_waited_total += cotenant_wait_s
    if cotenant_wait_s > 0:
        opts.cotenant_waits += 1

    subprocess.run("sync; echo 3 > /proc/sys/vm/drop_caches", shell=True,
                   check=True)

    # amendment 1a (ii): residency of the RAM session's disk files before the
    # run (after the cache drop, so it cannot disturb what the run reads)
    res_before = gr.residency_status(opts)
    row["swap_residency_method"] = (res_before or {}).get("method", "")
    row["swap_nonresident_before"] = gr.residency_nonresident(res_before)

    # fixed guard window starts with phase (a): sample guest CPU at
    # t_a0 + VALIDITY_WINDOW_S in a thread, so the phases are not delayed
    s0 = gr.cpu_stat()
    t_a0_mono, t_a0_epoch = time.monotonic(), time.time()
    snap = {}

    def _guard_snapshot():
        delay = (t_a0_mono + gr.VALIDITY_WINDOW_S) - time.monotonic()
        if delay > 0:
            time.sleep(delay)
        snap["cpu"] = gr.cpu_stat()

    th = threading.Thread(target=_guard_snapshot, daemon=True)
    th.start()
    a, mounts_ok, mounted, failures = phase_a(plan)
    b, entries = phase_b(mounted)
    c = phase_c(mounted, f"{S_ROOT}/cache")
    d = phase_d(mounted)
    th.join()
    s_end = gr.cpu_stat()
    t_end_mono = time.monotonic()
    # amendment 1a (ii): residency after the run
    res_after = gr.residency_status(opts)
    row["swap_nonresident_after"] = gr.residency_nonresident(res_after)
    for ph, prefix in ((a, "a"), (b, "b"), (c, "c"), (d, "d")):
        ph.row(prefix, row)
    row["mounts_ok"] = mounts_ok
    row["b_entries"] = entries
    composite = a.ms + b.ms + c.ms
    row["composite_ms"] = f"{composite:.1f}"
    row["data_sectors_read"] = a.read + b.read + c.read + d.read
    row["data_sectors_written"] = a.write + b.write + c.write + d.write
    row["validity_window_s"] = f"{gr.VALIDITY_WINDOW_S:.1f}"

    if failures:
        invalid.append("mount-failed:" + failures[0][:60])
    if mounts_ok != len(opts.payloads):
        invalid.append(f"mounts-{mounts_ok}/{len(opts.payloads)}")
    if entries == 0:
        invalid.append("find-empty")

    # guard: guest steal over the fixed 3 s from phase (a), host window join
    offset = gate_st.get("offset_s", 0.0) if gate_st else 0.0
    row["host_clock_offset_ms"] = f"{1000.0 * offset:.1f}"
    hw = gr.host_window(opts, t_a0_epoch,
                        t_a0_epoch + gr.VALIDITY_WINDOW_S, offset)
    steal = None
    s_guard = snap.get("cpu")
    if s_guard is not None:
        dt = s_guard["total"] - s0["total"]
        if dt > 0:
            steal = (s_guard["steal"] - s0["steal"]) / dt
    row["steal_frac"] = "" if steal is None else f"{steal:.4f}"
    # the whole-run value, information only (no launch window in session S)
    dt_all = s_end["total"] - s0["total"]
    row["steal_frac_launch"] = ("" if dt_all <= 0 else
                                f"{(s_end['steal'] - s0['steal']) / dt_all:.4f}")
    if hw and hw.get("n"):
        row["host_load1_max"] = f"{hw['max_load1']:.2f}"
        row["host_busy_mean"] = f"{hw['mean_busy']:.3f}"
        row["host_qemu_other_cpu_pct"] = f"{hw['mean_qemu_other_cpu_pct']:.1f}"
        peak = gr.cotenant_peak(hw)
        row["host_qemu_other_cpu_max"] = "" if peak is None else f"{peak:.1f}"
    else:
        err = (hw or {}).get("error", "no samples")
        row["note"] = f"host-stats-missing:{err}"
    # amendment 1a (i)/(iii) over the WHOLE run; host-wide swap is covariate
    swap_win = gr.host_window(opts, t_a0_epoch,
                             t_a0_epoch + (t_end_mono - t_a0_mono), offset)
    if swap_win and swap_win.get("n"):
        for col, key in (("host_vmswap_delta_kb", "our_vmswap_delta_kb"),
                         ("host_pswpin_delta", "pswpin_delta"),
                         ("host_pswpout_delta", "pswpout_delta"),
                         ("host_mem_available_min_kb",
                          "min_mem_available_kb")):
            val = swap_win.get(key)
            row[col] = "" if val is None else val
    invalid.extend(gr.guard_reasons(
        hw, steal, steal_max=opts.steal_max, busy_max=opts.max_host_busy,
        cotenant_max=opts.max_cotenant_pct, swap_win=swap_win,
        residency_before=res_before, residency_after=res_after,
        require_residency=(opts.storage == "ram")))

    sectors = row["data_sectors_read"]
    if sectors < opts.cold_min_sectors:
        invalid.append(f"cold-read-{sectors}")

    time.sleep(opts.interrun_seconds)
    row["valid"] = int(not invalid)
    row["invalid_reason"] = ";".join(invalid)
    log(f"run {idx} block {block} {cfg} {mode}"
        f"{' warmup' if warmup else ''}{' replacement' if replacement else ''}"
        f": a {a.ms:.0f} b {b.ms:.0f} c {c.ms:.0f} d {d.ms:.0f} ms, "
        f"composite {composite:.0f} ms, mounts {mounts_ok}, entries {entries}, "
        f"read {row['data_sectors_read']} written "
        f"{row['data_sectors_written']} sectors, steal {row['steal_frac']}, "
        f"host busy {row['host_busy_mean']} other-qemu "
        f"{row['host_qemu_other_cpu_max']}%, "
        f"vmswap +{row['host_vmswap_delta_kb']} KiB, nonresident "
        f"{row['swap_nonresident_before']}/{row['swap_nonresident_after']}, "
        f"valid={row['valid']} {row['invalid_reason']}")
    return row


def cold_blocks(args, configs):
    import random
    rng = random.Random(args.seed)
    blocks = []
    for block in range(1, args.n + args.warmup + 1):
        order = configs[:]
        rng.shuffle(order)
        blocks.append({"block": block, "order": order,
                       "warmup": block <= args.warmup})
    return blocks


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--configs", default=",".join(CONFIGS))
    ap.add_argument("--payloads", default=",".join(SET_C),
                    help="comma list (subset for smoke tests)")
    ap.add_argument("--n", type=int, default=30, help="production blocks")
    ap.add_argument("--warmup", type=int, default=3, help="warm-up blocks")
    ap.add_argument("--seed", type=int, default=20261224)
    ap.add_argument("--profile", default="nvme")
    ap.add_argument("--storage", default="nvme", choices=("ram", "nvme"),
                    help="ram requires the amendment-1a residency check")
    ap.add_argument("--images-manifest", default="",
                    help="images.tsv whose optional `path` column names each "
                         "image relative to the data-disk root (set (c): "
                         "work-c/...); without it the path is derived")
    ap.add_argument("--out", default="/mnt/data/bench/seed-runs.csv")
    ap.add_argument("--meta", default="/mnt/data/bench/seed-meta.json")
    ap.add_argument("--host-meta", default="")
    ap.add_argument("--cold-min-sectors", type=int, default=10000)
    ap.add_argument("--interrun-seconds", type=float, default=5.0)
    ap.add_argument("--gate-urls",
                    default="http://%s:18081,http://127.0.0.1:18081"
                    % os.environ.get("EROFS_SNAPS_HOST_IP", "10.0.2.2"))
    ap.add_argument("--gate-poll", type=float, default=5.0)
    ap.add_argument("--gate-max-wait", type=float, default=3600.0)
    ap.add_argument("--max-host-load", type=float, default=16.0)
    ap.add_argument("--max-host-busy", type=float, default=0.50)
    ap.add_argument("--max-cotenant-pct", type=float, default=100.0)
    ap.add_argument("--steal-max", type=float, default=0.05)
    ap.add_argument("--max-replace-frac", type=float, default=0.5)
    ap.add_argument("--note", default="")
    args = ap.parse_args()

    args.configs = validate_configs(
        [c.strip() for c in args.configs.split(",") if c.strip()])
    args.payloads = [p.strip() for p in args.payloads.split(",") if p.strip()]
    if args.images_manifest:
        with open(args.images_manifest, newline="") as fh:
            for row in csv.DictReader(fh, delimiter="\t"):
                rel = (row.get("path") or "").strip()
                if rel:
                    MANIFEST_PATHS[(row["payload"].strip(),
                                    row["arm"].strip())] = rel
        log(f"manifest {args.images_manifest}: {len(MANIFEST_PATHS)} paths")
    if len(args.payloads) != len(SET_C):
        log(f"SMOKE: {len(args.payloads)}/{len(SET_C)} payloads "
            f"(not a production session)")
    args._gate_base = None
    args.gate_urls = [u.strip() for u in args.gate_urls.split(",") if u.strip()]
    args.gate_waited_total = 0.0
    args.cotenant_waited_total = 0.0
    args.cotenant_waits = 0
    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    os.makedirs(S_ROOT, exist_ok=True)
    os.makedirs(BFILE_ROOT, exist_ok=True)

    st = gr.gate_query(args)
    if st is None:
        sys.exit(f"host contention gate unreachable on {args.gate_urls}")
    log(f"host gate ok via {args._gate_base}: load1 {st['load1']}, "
        f"busy_10s {st['busy_10s']}, other-qemu_10s "
        f"{st.get('qemu_other_cpu_10s')}%")
    for cmd in ("fc-cache", "gtk-update-icon-cache", "find", "stat"):
        if shutil.which(cmd) is None:
            sys.exit(f"missing guest tool {cmd}")

    clean_mounts(args.payloads)
    blocks = cold_blocks(args, args.configs)
    replace_cap = int(args.max_replace_frac * args.n)
    meta = {
        "experiment": "S (seeding proxy)",
        "configs": args.configs,
        "payloads": args.payloads,
        "payload_count": len(args.payloads),
        "n": args.n, "warmup": args.warmup, "seed": args.seed,
        "profile": args.profile,
        "storage": args.storage,
        "images_manifest": args.images_manifest,
        "metric": "composite_ms = phase a + phase b + phase c wall time",
        "phases": {
            "a": "parallel mount of every image; wall until the last returns",
            "b": "find -xdev -printf + wc, then stat of every entry",
            "c": "fc-cache over mounted font dirs and gtk-update-icon-cache "
                 "over mounted icon themes; FC_CACHEDIR/XDG_CACHE_HOME and "
                 "overlay upper layers on tmpfs",
            "d": "unmount every mount",
        },
        "guard": "guest-run.py helpers: fixed 3 s window from the start of "
                 "phase (a), contention/cotenant/swap reasons, in-block "
                 "replacement cap 50% of N",
        "contention_guard": {
            "sampler": "bench/host-gate.py, 1 Hz",
            "validity_window_s": gr.VALIDITY_WINDOW_S,
            "max_host_load1": args.max_host_load,
            "max_host_busy_10s": args.max_host_busy,
            "max_qemu_other_cpu_pct": args.max_cotenant_pct,
            "steal_max_frac": args.steal_max,
            "replacement_cap_per_config": replace_cap,
        },
        "schedule": [{"block": b["block"], "configs": b["order"],
                      "warmup": int(b["warmup"])} for b in blocks],
        "replacements": {c: 0 for c in args.configs},
        "images": {},
    }
    for cfg in args.configs:
        arm, _ = split_config(cfg)
        for p in args.payloads:
            img = image_for(p, arm)
            meta["images"][f"{cfg}/{p}"] = {
                "path": img, "bytes": os.path.getsize(img),
                "sha256": gr.sha256(img)}
    if args.host_meta and os.path.exists(args.host_meta):
        with open(args.host_meta) as fh:
            meta["host"] = json.load(fh)
    with open(args.out, "w", newline="") as fh:
        csv.writer(fh).writerow(COLUMNS)

    replace_counts = {c: 0 for c in args.configs}
    idx = 0
    aborted = None
    log(f"starting S: {len(blocks)} blocks incl. {args.warmup} warm-up, "
        f"configs {args.configs}")
    for blk in blocks:
        queue = deque((c, False) for c in blk["order"])
        pos = 0
        while queue:
            cfg, is_repl = queue.popleft()
            pos += 1
            idx += 1
            try:
                row = run_one(args, idx, blk["block"], cfg, pos,
                              warmup=blk["warmup"], replacement=is_repl)
            except (gr.GateAbort, RuntimeError) as err:
                aborted = f"abort at run {idx}: {type(err).__name__}: {err}"
                log("ABORT: " + aborted)
                break
            with open(args.out, "a", newline="") as fh:
                csv.DictWriter(fh, fieldnames=COLUMNS).writerow(
                    {k: row.get(k, "") for k in COLUMNS})
            gr.update_session_meta(meta, args, replace_counts, idx)
            with open(args.meta, "w") as fh:
                json.dump(meta, fh, indent=1, default=str)
            if gr.should_replace(row, blk["warmup"]):
                replace_counts[cfg] += 1
                if replace_counts[cfg] > replace_cap:
                    aborted = (f"replacement cap exceeded for {cfg}: "
                               f"{replace_counts[cfg]} > {replace_cap} at run "
                               f"{idx}")
                    log("ABORT: " + aborted)
                    break
                log(f"invalid run {idx} ({cfg}); replacement "
                    f"{replace_counts[cfg]}/{replace_cap} queued")
                queue.append((cfg, True))
        if aborted:
            break

    clean_mounts(args.payloads)
    if aborted:
        meta["aborted"] = aborted
    meta["finished"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    with open(args.meta, "w") as fh:
        json.dump(meta, fh, indent=1, default=str)
    log(f"done: {idx} runs, gate waited {args.gate_waited_total:.0f} s, "
        f"replacements {replace_counts}"
        + (f"; ABORTED: {aborted}" if aborted else ""))
    if aborted:
        sys.exit(3)


if __name__ == "__main__":
    main()
