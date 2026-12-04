# bench -- firefox launch-timing harness

Compares **how fast a snap starts** when its images are squashfs vs EROFS,
by swapping the images mounted at `/snap/<name>/<rev>` and timing the
appearance of the first firefox toplevel.  Arm definitions are the frozen
ones in `arms.conf`; this directory only measures them.

Everything runs against payload set (b): firefox plus its three content
providers (gnome-core26, gtk-common-themes, mesa-2604), installed from the
store at exactly the payload revisions.

> The early exploratory steps (Step 3a-3e, Step 6, Step S, Step 8) and their
> result directories, and the external VM-lab create/stop helpers, are
> **not** included in this archive.  The frozen arm definitions in
> `arms.conf` are included.  References to them below
> describe the development record; the scripts that are included are the
> ones the retained results and RETEST.md use.

## Files

| file | role |
| --- | --- |
| `prep-guest.sh` | run as root in the guest once: prepares the reusable VM state |
| `run.sh` | host driver: throwaway overlay, host cache pre-warm, gate, boot, sync, run, collect CSV, stop |
| `guest-run.py` | in-guest runner: schedule, mount swap, launch, capture, CSV, contention guard |
| `guest-launch.sh` | exec'd inside the run scope: writes the monotonic stamp, execs `snap run` |
| `timer-poll.py` | primary timer: polls `org.gnome.Shell.Introspect.GetWindows` as the user |
| `x11-poll.py` | fallback/paired X11 timer: tight poll of a viewable firefox toplevel (Step 3c) |
| `host-gate.py` | 1 Hz host contention sampler + pre-run gate API (Step 3c) |
| `host-meta.py` | host-noise snapshot (load, mpstat, free, other qemu) into `host.json` |
| `host-throttle.py` | QMP `block_set_io_throttle` on the data disk (slow-device profile) |
| `analyse.py` | statistics: per-arm summary, Welch/MWU/d/ratio CI/Holm, drift, power |
| `timer-diff.py` | paired-timer agreement statistics and tolerance verdict |
| `test_analyse.py` | unit tests for `analyse.py` (run with the numpy+scipy venv) |
| `test_cotenant.py` | Step 3e co-tenant guard tests (own-qemu exclusion, window join, `cotenant` reason) |

Results land in `results/step3c/<tag>/`: `runs.csv`, `meta.json`, `host.json`,
`host-sampler.log`, `host-gate.log`, `gate-tunnel.log`, `noise.json`,
`qemu-cmdline.txt`, `launch.txt`, `guest.log`.

## Step 6 additions (full 12-arm matrix, mixed mount modes)

Protocol: `results/step6/PROTOCOL.md` (pre-registered in the private development record).
Summary of the harness work:

* **Per-arm mount mode** (`--mount-mode`): besides `loop` / `noloop` for all
  arms, an explicit map is accepted, e.g.
  `A0:loop,A1:loop,A4:noloop,A9:noloop,A10:noloop`.  `mount_mode` is now a
  per-row column, so session F (production mount path: A0/A1 loop,
  A4/A9/A10 file-backed) can run in one session.  `noloop` on a squashfs
  arm is rejected: squashfs has no file-backed mount.
* **App-namespace verification** (`app_ns`, `app_ns_ok` columns): after the
  measured window the runner reads `/proc/<firefox-pid>/mountinfo`, i.e. the
  namespace snap-confine gave the application, and checks each
  `/snap/<name>/<rev>`: a `noloop` erofs arm must show the image *file* as
  the source and no loop device backed by that file; a loop arm must show a
  loop device whose `losetup BACK-FILE` is the image.  A mismatch makes the
  run `valid=0` (reason `app-ns-mismatch`).  `bench/test_step6.py` pins the
  verdict logic on synthetic mountinfo.
* **Warm mode for multi-arm schedules**: warm mode is one block per arm
  (shuffled) with `--warmup` priming runs first and `--n` production runs
  after them; every production warm run therefore follows a same-arm run.
  Before this change warm mode only accepted `--warmup` with a single arm.
  Priming runs are `warmup=1` and excluded, as in Step 3b.  Warm mode now
  requires `--warmup >= 1`.
* **A9/A10 image naming**: the frozen images carry their pcluster
  (`A9_P16384.img`); `image_path()` uses an untagged image if present,
  else exactly one `A9_P*.img`, and refuses an ambiguous sweep leftover.
  `guest/build-arms.sh frozen` builds just the frozen pclusters.

## Step 6 amendment 1 (B.1: harness, protocols, smoke)

Pre-registered in the private development record, "Step 6 amendment 1 (2026-11-30)".
Everything below was committed before any attempt-3 or session S data.

* **Compress-hints semantics.**  Verified empirically and in
  `lib/compress_hints.c` (evidence: `results/step6/HINTS-SEMANTICS.md`):
  the **first** matching line wins; unmatched files get the `-C` pcluster
  and algorithm index 0; `-zlz4hc,12:zstd,level=15` is accepted (old
  `-z<alg>,<level>` form) with lz4hc at index 0 and zstd at index 1;
  pcluster 0 stores the file uncompressed; regexes match image-relative
  paths without a leading slash.  `hints/tiered.hints` implements the
  amendment's classes with the catch-all last, and each class was verified
  per file with `dump.erofs` (max extent = pcluster; on-disk total vs
  single-algorithm reference builds).
* **Arm AH** (tiered hints, set (c) only) in `arms.conf`:
  `mkfs.erofs-hintfix -zlz4hc,12:zstd,level=15 -C65536
  -Efragments,dedupe,ztailpacking --compress-hints=hints/tiered.hints`
  plus the usual `-T/--mkfs-time/-U`.  `c2/repack-snapd.sh` refuses AH unless
  `PAYLOAD_SET=c`.  The guest hintfix (git tag v1.9.1 + the one-line
  ordering fix) and the host build are byte-identical in source and in
  image output.
* **Validity rule fixes.**  `steal`, host busy and co-tenant (and load1 as
  a reported statistic) are judged on a **fixed 3 s window from exec**
  (`VALIDITY_WINDOW_S`, applied to both the guest CPU snapshot and the host
  sampler join), not the whole launch window; `steal_frac_launch` keeps the
  old value for information.  New **`swap`** reason, as narrowed by
  **amendment 1a** (amendment 1's host-wide pswpin/pswpout rule was
  withdrawn before use: it invalidated every smoke run on this shared host):
  a run is invalid iff our own qemu's `VmSwap` grows over the run window,
  or fincore/mincore finds a non-resident page of the RAM session's disk
  files (data disk + OS chain, before and after the run), or host
  `MemAvailable` < 8 GiB.  Host-wide `pswpin/pswpout` is logged as a
  covariate by `host-gate.py` and never invalidates.  `swap` rows are
  replayed in-block like `contention`/`cotenant`; the 50% cap is unchanged.
  Load1 has never been a validity criterion (only a gate) and no threshold
  was defined for it, so none was invented.  Unit tests:
  `bench/test_validity.py`, including a 6 s run with a co-tenant spike at
  4.5 s that must stay valid, a late VmSwap growth that must invalidate, and
  a host-wide-swap-only window that must stay valid.
* **RAM-resident storage.**  `bench/run.sh --storage ram` copies
  `bench-prep.qcow2` (sha256-verified) and the overlay into
  `/var/lib/ucd-ram/bench/session-<tag>/`, creates a fresh sparse data disk,
  attaches the NVMe data disk **read-only as a second extra disk**, and
  populates the data disk from `--images-manifest` inside the guest with
  per-file sha256 verification (`bench/ramdisk-images.py`).  Disks use
  `cache=writeback`; the host pre-warm is skipped; a pre-launch gate
  (`bench/ramgate.py`) refuses the session unless
  `MemAvailable >= need + 8 GiB` and the tmpfs has room.  The session
  directory is deleted on exit.  `bench/ramdisk.sh populate|archive` is the
  standalone helper for the same copies outside a session (it boots one
  helper VM with both disks; no host sudo, no qemu-nbd).
* **Named I/O profiles.**  `--profile ram|nvme|emmc` (aliases
  `normal`->ram, `throttle`->emmc) always issues
  `block_set_io_throttle` on the data disk: ram = all zeros,
  nvme = `bps_rd 3500000000, iops_rd 30000`, emmc = `bps_rd 150000000,
  iops_rd 2500`.  The result is verified from `query-block`, recorded in
  `host.json` and in every row's `profile` column.
* **Session S runner.**  `bench/guest-seed.py` (+ host wrapper
  `bench/run-seed.sh`) implements one S run: parallel mount of all 24 set
  (c) images, `find -xdev` + `stat` of every entry, `fc-cache` and
  `gtk-update-icon-cache` with all caches on guest tmpfs, unmount.  The
  composite metric is (a)+(b)+(c); per phase it stores wall time, data-disk
  read and write sectors, guest CPU ticks and Cached/Slab before/after.
  Configurations A0, A1, A6/A9/AH each loop and file-backed; W=3, N=30,
  seed 20261224, same guard/replacement rules.
* **S analysis.**  `analyse.py --group-column config --metric composite_ms
  --sizes FILE` adds the S decision rule (ratio <= 0.85, Holm p < 0.001
  across the 6 EROFS configurations, |d| >= 0.8, size excluding pc-kernel
  <= 110% of A0).  Unit tests: `bench/test_seed.py`.
* **Protocols.**  `results/step6/P/PROTOCOL-attempt3.md` (seed 20261223,
  nvme, ramdisk, new validity rules) and `results/stepS/PROTOCOL.md`
  (seed 20261224, 8 configurations, phases, metrics, decision rule).
* **Smoke (not data).**  `results/step6/smoke-P/` (one P block on the nvme
  profile from a RAM boot) and `results/stepS/smoke-S/` (one S block, 3
  payloads).  Both confirmed the columns, profile, swap columns and RAM
  path; on this host every smoke run was `swap`-invalid, which is a real
  operational warning for the production sessions.

## Step 6 amendment 1a additions (B.2: builds, RAM storage, manifests)

* **`swap` reason narrowed** (see "Step 6 amendment 1a" above): our qemu's
  `VmSwap` growth over the run window, non-resident pages of the RAM
  session's disk files (`/residency`: `fincore --json` + a direct `mincore`
  over each file's `SEEK_DATA` extents), or host `MemAvailable` < 8 GiB.
  `host-gate.py --residency-dir <ram session dir>` serves the scan;
  host-wide pswpin/pswpout stays a covariate.
* **`--storage ram|nvme`** in `guest-run.py`/`guest-seed.py`: a RAM session
  *requires* a residency answer, an NVMe session records none.
* **Manifests may carry a `path` column.**  `bench/ramdisk-images.py`
  copies `path` verbatim (rooted at the data-disk root) and
  `bench/guest-seed.py --images-manifest FILE` resolves each payload's image
  through it.  This is what keeps set (c) images (`work-c/<payload>/img/…`)
  from overwriting the set (b) Step 6 images (`work/<payload>/img/…`) that a
  session P still needs; both live on the same NVMe data disk.  Manifests
  without the column (Step 6) behave exactly as before.
* **`check-images-sha.py <manifest> <sha256sum-output>`** re-verifies images
  in place from the guest's `sha256sum` listing (used to confirm the 48
  Step 6 P images after the rebuild).
* **`guest/build-stepS.sh <payload>`** builds one set (c) payload at a time
  on the RAM disk (`/dev/vdb`, cache=writeback): `unsquashfs` -> A0 shipped
  copy + A1 + A6 + A9(P=16384) + AH -> `verify-payload.sh` against the tree
  -> `fsck.erofs` -> archive to `work-c/<payload>/img/` on the NVMe disk
  (`/dev/vdc`) with the sha256 re-verified after the copy -> delete the tree
  and images -> `fstrim`.  Rows go to `/mnt/nvme/stepS/rows/<payload>.tsv`
  (columns `arm payload bytes sha256 verify fsck build_seconds storage
  path`); logs to `/mnt/nvme/stepS/logs/<payload>/`.
* **`guest/build-ref-nvme.sh <payload> <arm>…`** is the Step 7 build-time
  reference: the same build on the NVMe disk only (`cache=none`), row
  `storage=nvme`, for comparing build seconds with the RAM builds of the
  same images (sha256 must be equal).
* **`arms.conf` fix**: `ARM_SETS` and `ARM_HINTS` were used but never
  declared, so the first AH build crashed with `AH: unbound variable` under
  `set -u`.  Declared both; the smoke build (`bare`) then produced the same
  8192-byte EROFS images as the frozen set (c) sizes.

Protocol: `results/step3e/PROTOCOL.md`.  Summary:

* **Co-tenant detection fixed**: our own qemu is excluded by PID
  (`--our-pid-file <vm dir>/qemu.pid`, re-read every sample), by MAC
  (`--our-mac`, case-insensitive) **and** by qemu `-name` (`--our-name`).
  Step 3c/3d matched the MAC only; `bench/test_cotenant.py` pins the cases
  that broke (no `mac=` token, upper-case MAC, stale `mac` file) and the
  cotenant case.
* **Co-tenant pause**: the pre-run gate (warm-up included) also waits until
  the other-qemu CPU% averaged over the last 10 s is `< --cotenant-max` (100
  = one full host CPU).  `wait_s` stays the total; `cotenant_wait_s` is the
  part blocked on that condition.  One wait > `--gate-max-wait` (now 3600 s)
  aborts the session.
* **Co-tenant validity**: any host sample joined to the launch window with
  `host_qemu_other_cpu_pct > 100` makes the row `valid=0`, reason `cotenant`;
  the row is kept and replaced at the end of the same block (50% cap).
* `analyse.py --null-pass-sims/--null-pass-reps`: simulated probability that
  a true null passes the criterion at the observed per-arm SDs (`--n-target`)
  and the **observed control-arm mean**, 10,000 normal-model simulations,
  2,000 bootstrap resamples each.  The model's absolute mean matters: the
  criterion is on the ratio of means, so the SDs enter through CV = sd/mean.

## Step 3c additions (contention guard and the fallback timer)

Protocol and pre-registered values: `results/step3c/PROTOCOL.md`; outcome
`results/step3c/RESULTS.md`.  Summary:

* **Host sampler** (`host-gate.py`, started by `run.sh`): one sample per
  second into `host-sampler.log` -- epoch, iso, load1, load5, aggregate CPU
  busy `(total-idle-iowait)/total` from `/proc/stat` deltas, and the summed
  CPU% of qemu processes that are **not** ours (read-only `/proc`; other VMs
  are never signalled, reniced or re-pinned).  It also serves `/health`,
  `/stats`, `/gate` and `/window?since=&until=` over HTTP on
  `127.0.0.1:<port>` and `$EROFS_SNAPS_HOST_IP:<port>` (default
  `10.0.2.2`); `run.sh` additionally opens an
  SSH reverse tunnel so the guest can reach the loopback endpoint when the
  host firewall drops the bridge address.
* **Pause rule**: before every run (warm-up included) the guest waits until
  `load1 < --max-host-load` (16) and busy over the last 10 s <
  `--max-host-busy` (0.50), polling every 5 s.  The wait is recorded per row
  (`wait_s`); one wait longer than `--gate-max-wait` (1800 s) aborts the
  session with the rows so far.  The same rule gates the pre-boot wait.
* **Per-run guard columns**: `steal_frac` (guest `/proc/stat` steal delta over
  total guest CPU time in the launch window), `host_load1_max`,
  `host_busy_mean`, `host_qemu_other_cpu_pct` (host samples overlapping the
  window, joined with the measured host/guest clock offset) and
  `host_clock_offset_ms`.
* **Validity**: `steal_frac > 0.05`, host busy > 0.50 in the launch window, or
  a missing host join make the row `valid=0` with a `contention*` reason.  The
  row is kept; the scheduler appends a replacement of the same arm at the end
  of the same block, capped at 50% of N per arm (`--max-replace-frac`), above
  which the session aborts.  Replaced rows carry `replacement=1`.
* **Tight-poll X11 timer** (`x11-poll.py`): `xdotool search --sync` retries
  with `usleep(500000)` (cmd_search.c), so its timestamp is up to 500 ms late.
  The replacement runs the same `xdotool search --onlyvisible --class
  firefox` without `--sync` every 5 ms and stamps `CLOCK_MONOTONIC` itself, so
  the paired timer and the primary timer share one start stamp.  Per run it
  records `x11_polls`, `x11_period_ms` and the timestamp in `t_xdotool_ms`.
  `--timer xdotool` (Xvfb) uses the same poller.

## Step 3b additions (noise reduction and statistics)

Protocol and pre-registered values: `results/step3b/PROTOCOL.md`.  Summary:

* **Host cache pre-warm** (`run.sh`): before boot the host reads the whole
  OS-disk qcow2 chain (`regular26.qcow2`, `bench-prep.qcow2`, the overlay)
  into RAM (`cat > /dev/null`), because the OS disk is `cache=writeback` and
  Step 3a's 30% within-session drift tracked its host page cache warming.
  Bytes/seconds go into `host.json` (`host_prewarm`).
* **Warm-up** (`--warmup W`): the first W blocks (cold mode) or first W runs
  (warm mode, one arm only) are recorded with `warmup=1` and excluded from
  analysis; `meta.json` declares `warmup_runs` up front.
* **Guest noise audit** (`guest-run.py`): `noise.json` records
  `systemctl list-units --state=running` (system + user) and the top CPU
  consumers over 10 s before the session; known-noise unit prefixes are
  reported as `unexpected_noise_units`.
* **Host noise + load gate** (`host-meta.py`): `host.json` records
  `host_noise.start`/`.end` (loadavg, `uptime`, `free -g`, `mpstat -P ALL`,
  every qemu pid/name/MAC with ours marked); the driver waits while
  load1 > `--max-load` (default 24) and records the total wait.
* **Profile column** (`--profile`): every row carries the host I/O profile it
  was measured under.  `--profile throttle` applies `block_set_io_throttle` to
  the data disk only (bps_rd=150 MB/s, iops_rd=2500, everything else 0) and
  records the applied limits in `host.json`; `analyse.py` refuses to mix
  profiles in one analysis.
* **Paired timer** (`--timer paired`): firefox forced to X11 on the session's
  Xwayland, with Introspect and xdotool started before the launch stamp, so
  the two timestamps share one start (`t_introspect_ms`, `t_xdotool_ms`);
  `launch_ms` stays the Introspect value.
* **`--out-root DIR`**: where `results/<tag>/` lands (default
  `results/step3b`).

`analyse.py` input is one or more `runs.csv`; it uses only `valid=1` and
`warmup=0` rows and reports per-arm N/mean/SD/median/IQR/p95/p99/Shapiro p,
Welch and Mann-Whitney p, Cohen's d, mean diff ms and %, bootstrap 95% CI of
the ratio of means (10,000 resamples, fixed seed), Holm-adjusted Welch p, the
order-index drift regression, and the noncentral-t power for a 10% effect at
alpha=0.001.  It needs numpy+scipy:

```
$EROFS_SNAPS_WORK/venv/bin/python -m unittest bench/test_analyse.py
$EROFS_SNAPS_WORK/venv/bin/python bench/analyse.py \
    results/step3b/aa-null/runs.csv --control A1 --arms A1b
```

Step 3d adds `--tost-margin M` (0.03 = +-3%): it reports the bootstrap
`1-2*alpha_tost` (90% by default) percentile CI of the ratio of means and the
parametric TOST, and prints PASS/FAIL for the pre-registered criterion (Welch
p > 0.05 **and** the 90% ratio CI inside `[1-M, 1+M]`).  See
`results/step3d/PROTOCOL.md`.

## VM and host CPU pinning

The VM is a VM-lab overlay of `$EROFS_BASE_IMAGE`, 4 vCPU /
8 GiB, q35, virtio-vga, with an extra virtio data disk
(`cache=none,aio=io_uring`) holding the images.

`vm/launch-vm.sh` confines every qemu thread to four host cores
(default `6,11,14,26`, chosen from an idle `mpstat -P ALL 1 3`) and then
pins each KVM vCPU thread 1:1 to one of them (thread ids come from QMP
`query-cpus-fast`; this qemu does not name its vCPU threads).  `EROFS_VM_CPU_SET=""`
disables pinning; the set in use is recorded in `results/step3/*/host.json`.

## bench-prep.qcow2 -- the reusable prepared state

Created once, then never written again: every session boots a throwaway
overlay whose backing file is `bench-prep.qcow2`.

```
# host
export EROFS_VM_ROOT=$EROFS_SNAPS_WORK/vm
# create and stop the VM with your VM lab's helpers (not included)
qemu-img create -f qcow2 $EROFS_VM_ROOT/erofsbench/data.qcow2 12G
cd $EROFS_SNAPS_REPO && ./vm/launch-vm.sh erofsbench     # first boot with data disk
# copy payloads + harness in
rsync -a -e "$SSH" $EROFS_SNAPS_WORK/payloads/*.snap \
      $EROFS_SNAPS_WORK/payloads/*.assert root@$ip:/mnt/data/payloads/
rsync -a --exclude .git --exclude '*.snap' ./ root@$ip:/root/snap-erofs/
# guest: prepare everything, build the arm images, then power off
ssh root@$ip 'bash /root/snap-erofs/bench/prep-guest.sh'
ssh root@$ip 'cd /root/snap-erofs && ARMS="A1 A1b A4" ./guest/build-arms.sh arms > /mnt/data/work-arms.tsv'
ssh root@$ip 'systemctl poweroff'
# host: snapshot the overlay and its UEFI variable store
cp --sparse=always $EROFS_VM_ROOT/erofsbench/overlay.qcow2 $EROFS_VM_ROOT/bench-prep.qcow2
cp $EROFS_VM_ROOT/erofsbench/VARS.fd $EROFS_VM_ROOT/bench-prep-VARS.fd
```

`prep-guest.sh` (idempotent) does:

1. ext4 data disk on `/dev/vdb` at `/mnt/data` (+ fstab by label)
2. erofs-utils, squashfs-tools, Xvfb, xdotool, mesa-utils
3. firefox 9263 + gnome-core26 35 + gtk-common-themes 1535 + mesa-2604 123,
   asserted from the payload `.assert` files, `snap refresh --hold` forever
4. background noise off: snapd refresh/repair timers, apt-daily*,
   unattended-upgrades, packagekit, apport, motd-news, man-db,
   fwupd-refresh, update-notifier, e2scrub, ua-timer, tracker/localsearch
   miners; `APT::Periodic::Enable "0"`
5. desktop: idle-delay 0, screen lock and idle activation off, sleep
   inactive = nothing, notification banners off, animations off, night
   light/location off, `gnome-initial-setup-done` marker
6. fixed display mode 1920x1080@60 on `Virtual-1` via `~/.config/monitors.xml`
   (QEMU advertises 5120x2160 as preferred; software rendering at that size
   is pointless here).  Renderer is llvmpipe.
7. the unsafe-mode extension (below)
8. the firefox template profile: `~/bench/profile-template`, initialised by
   one launch, `user.js` disables first-run/welcome/default-browser/update/
   telemetry/region/captive-portal/search-suggest/pocket/accounts noise
9. restart gdm and verify: Introspect answers, resolution, store mounts,
   snap revisions, `glxinfo -B` renderer

Autologin already exists in the base image (`testuser`, uid 1000, GDM autologin
into the GNOME Wayland session on tty2); no new test user was created.

## Mount swap (what actually works)

The four snap mount units are pulled in at boot.  Per session:

```
systemctl stop snap-firefox-9263.mount            # + the three providers
systemctl mask --runtime <unit>                   # /run/systemd/system symlink
while mountpoint -q /snap/<name>/<rev>; do umount /snap/<name>/<rev>; done
```

`systemctl mask` (without `--runtime`) **fails**: snapd's unit files live in
`/etc/systemd/system`, so a mask would have to replace the file; a runtime
mask is picked up instead.

Images are mounted once per arm into a staging tree and then bound onto the
snap paths:

```
mount --bind /mnt/data/bench-mounts /mnt/data/bench-mounts
mount --make-private /mnt/data/bench-mounts        # mount --move needs this; we bind, not move
mount -t squashfs -o ro,nodev,loop <img> /mnt/data/bench-mounts/A1/firefox
mount -t erofs    -o ro,nodev,loop <img> /mnt/data/bench-mounts/A4/firefox
mount --bind /mnt/data/bench-mounts/A1/firefox /snap/firefox/9263
/usr/lib/snapd/snap-discard-ns firefox             # before the swap
```

Both formats are mounted **through a loop device** (`-o loop`) so the I/O
path is identical; `--mount-mode noloop` implements the secondary EROFS
file-backed mount (`-o ro,nodev` without `loop`), and a per-arm map mixes
the two in one session (Step 6, session F).

**snapd interference found and handled** (this cost most of the step):

* mount units are `LazyUnmount=yes`.  The `systemctl stop` at session start
  can therefore complete *minutes* later and detaches whatever is mounted at
  the path at that moment -- which was our fresh image.  The runner now
  waits until every path is really unmounted (forcing `umount -l` if needed)
  and then sleeps 0.5 s before the first run.
* `snap-discard-ns` teardown is asynchronous too (`run-snapd-ns-*.mnt.mount`
  stop); if it lands after a swap it detaches the new mounts.  It now runs
  before the swap and the runner waits for the namespace to be gone.
* snapd reads `/snap/firefox/9263/meta/snap.yaml` on every launch; during a
  swap gap it logs "cannot find installed snap ... missing file" and its
  bookkeeping races the swap.  Bind mounts (no gap) are used for that reason.
* `snap run` does *not* remount or replace the images: verified by reading
  `/proc/<firefox-pid>/mountinfo`, which shows
  `... /snap/firefox/9263 ro,nodev,relatime master:277 - erofs /dev/loop20`.
* systemd 259 starts a mount unit whose `Where` is already a mount point as
  a no-op, so the store images never come back underneath our mounts.

Per run the runner records `findmnt` fstype/source/options for all four
paths, resolves the loop backing file with `losetup`, counts mount layers in
`/proc/self/mountinfo`, and re-verifies after the run.  A run whose mounts
change is kept in the CSV with `valid=0`.

Restore: `restore_store()` (default at the end of every schedule) unmounts
our layers, `systemctl unmask --runtime`, `systemctl start <unit>` for all
four, and discards the namespace.  Verified working in-session.

## Timer

**Primary: Introspect.**  `org.gnome.Shell.Introspect.GetWindows` is a
*hard* `AccessDenied` without unsafe mode in GNOME Shell 50.1, and the old
`org.gnome.shell` `introspect` gsettings key no longer exists.  Unsafe mode
is turned on by a trivial shell extension, `bench-unsafe@snap-erofs`
(installed by `prep-guest.sh`, enabled through dconf + `enabled-extensions`):

```js
enable()  { global.context.unsafe_mode = true; }
disable() { global.context.unsafe_mode = false; }
```

Trap worth recording: with `"session-modes": ["user"]` in its metadata the
shell silently keeps the extension **disabled**, because the Ubuntu session
runs `gnome-shell --mode=ubuntu`; the key must be absent.  With it absent,
`GetWindows` answers and lists the window as
`app-id=firefox_firefox.desktop`, `wm-class=firefox_firefox`.

The poller runs **as the user**: the session bus refuses root's connection
("The connection is closed").  It polls every 5 ms, stamps
`CLOCK_MONOTONIC` immediately after the call that first sees a firefox
window, and the launcher stamps the same clock immediately before
`snap run`, so `launch_ms = t_window - t_stamp` excludes process startup up
to the launcher and includes everything `snap run` does.

**Fallback: Xvfb + xdotool.**  `Xvfb :99 -screen 0 1920x1080x24 -ac` as the
user, firefox run with `MOZ_ENABLE_WAYLAND=0` and `DISPLAY=:99`, timed with
`bench/x11-poll.py`: the tight poll of `xdotool search --onlyvisible --class
firefox` described under Step 3c above (before Step 3c it used `search
--sync`, whose 500 ms retry sleep biased the timestamp by ~210 ms -- see
`results/step3c/RESULTS.md`).

Cross-check (arm A1, 10 cold runs each, interleaved, seed 11, still with
`--sync`): introspect 2573 +- 196 ms, xdotool 2772 +- 247 ms, difference
+200 ms (+7.8%).  The X11/Xvfb path does somewhat less OS-disk I/O (185k vs
196k sectors) and starts firefox's toolkit differently, so the Step 3a gap
was a mix of timer and display-path effects; Step 3c showed that on one
display path (Xwayland) the timer loop accounted for ~91% of it.

## Launch protocol (pre-registered)

Per run:

1. kill firefox (every uid-1000 process whose cmdline contains
   `/snap/firefox/`), wait until none is left and (for the Introspect timer)
   until no firefox window is reported
2. `snap-discard-ns firefox`, wait for the namespace to be gone
3. swap mounts to this arm, verify
4. restore a fresh copy of the template profile to
   `~/bench/profile-run`, `chown` to the user
5. COLD: `sync; echo 3 > /proc/sys/vm/drop_caches`  (WARM: skipped)
6. snapshot `/sys/block/vdb/stat`, `/sys/block/vda/stat`, `/proc/meminfo`
7. start the timer, launch
   `snap run firefox --new-instance --profile ~/bench/profile-run about:blank`
   as the user through `su`, with `XDG_RUNTIME_DIR`, `DBUS_SESSION_BUS_ADDRESS`,
   `WAYLAND_DISPLAY=wayland-0` (or `DISPLAY=:99` + `MOZ_ENABLE_WAYLAND=0`)
8. snapshot the same counters, read the cgroup stats of the scope snapd
   created for the app
9. kill firefox, re-verify the mounts, wait 5 s (inter-run settle)

`systemd-run --user --machine=<user>@.host --scope` was tried and cannot
work (the user manager refuses to move the login-session process into the
new scope).  It is also unnecessary: `snap run` re-executes itself into
`snap.firefox.firefox-<uuid>.scope`, and cgroup stats are read from there
via `/proc/<pid>/cgroup`.

Session settle: wait until the session bus answers `GetWindows` and
`/proc/loadavg` 1-min <= 0.8, then 20 s (the design's fixed settle time
after session ready).

## Per-run capture (columns in runs.csv)

`run, block, arm, mode, mount_mode, timer, arm_pos, warmup, replacement,
profile, launch_ms, t_introspect_ms, t_xdotool_ms, window_found, polls,
x11_polls, x11_period_ms, t_settle_load, wait_s, cotenant_wait_s, steal_frac,
host_load1_max, host_busy_mean, host_qemu_other_cpu_pct,
host_qemu_other_cpu_max, host_clock_offset_ms, validity_window_s,
host_vmswap_delta_kb, swap_nonresident_before, swap_nonresident_after,
swap_residency_method, host_pswpin_delta, host_pswpout_delta,
host_mem_available_min_kb, data_sectors_read, data_reads,
os_sectors_read, os_reads, cgroup_unit, cgroup_cpu_usec,
cgroup_memory_peak_kb, cgroup_io_rbytes, mem_cached_before_kb,
mem_cached_after_kb, mem_anon_before_kb, mem_anon_after_kb,
mem_slab_before_kb, mem_slab_after_kb, uptime_s, fs_firefox,
fs_gnome_core26, fs_gtk_common_themes, fs_mesa_2604, mounts_stable, app_ns,
app_ns_ok, valid, invalid_reason, note`

`cgroup_io_rbytes` is empty: the user slice has no io controller, so
`io.stat` does not exist.  Data-disk sectors are the authoritative I/O
measure; the `OS disk` columns cover vda (the system disk).  `replacement`
and the six guard columns exist since Step 3c (`PROTOCOL.md` there).

## Validity rules (pre-registered)

* COLD run valid iff `data_sectors_read >= 10000` (5 MiB), i.e. the launch
  really read from the device.  Pilot cold runs read 613k-790k sectors
  (300-390 MiB), two orders of magnitude above the threshold.
* WARM run valid iff `data_sectors_read <= 2048` (1 MiB).  Pilot warm runs
  read exactly 0.
* plus: a firefox window was seen, mounts verified before and after, and no
  stack.
* Step 3c: contention (`contention*` reason) invalidates a run; such rows are
  kept and replaced inside the same block (cap 50% of N per arm).
* Step 3e: the same applies to `cotenant` (other-qemu burst in the launch
  window), and the pre-run gate also waits on the other-qemu 10 s mean.
* Step 6 amendment 1a: `swap` invalidates a run iff our own qemu's `VmSwap`
  grew over the run window, fincore/mincore found a non-resident page of the
  RAM session's disk files (before/after), or host `MemAvailable` < 8 GiB.
  `swap` rows are replayed in-block; host-wide pswpin/pswpout is a covariate.
* Invalid runs are recorded, never dropped.

## Schedule

`--mode cold`: `--n` blocks, each block one run of every arm in a shuffled
order (seed recorded).  `--mode warm`: one block per arm (shuffled), each
block `--warmup` priming runs followed by `--n` production runs, so a warm
run always follows a run of the same arm (Step 6).  Since Step 3c a cold
block retries (at its own end) any run the contention guard invalidated, so
every arm ends a cold session with `--n` valid production runs.

## Usage

```
bench/run.sh --arms A1,A1b,A0,A4 --n 3 --mode cold --seed 3 --tag pilot-cold
bench/run.sh --arms A1 --n 3 --mode warm --seed 3 --tag pilot-warm
bench/run.sh --arms A1 --n 20 --mode cold --seed 11 \
             --timer introspect,xdotool --tag timer-crosscheck
# Step 3b
bench/run.sh --arms A1,A1b --n 30 --warmup 3 --mode cold --seed 20261129 \
             --tag aa-null
bench/run.sh --arms A1 --n 15 --warmup 1 --mode cold --timer paired \
             --seed 20261130 --tag timer-paired
bench/run.sh --arms A1 --n 5 --warmup 2 --mode cold --profile throttle \
             --seed 20261127 --tag throttle-check
# Step 3c (contention guard is always on; --out-root keeps the results apart)
bench/run.sh --arms A1,A1b --n 30 --warmup 6 --mode cold --seed 20261130 \
             --out-root results/step3c --tag aa-rerun
bench/run.sh --arms A1 --n 15 --warmup 1 --mode cold --timer paired \
             --seed 20261130 --out-root results/step3c --tag timer-paired
# Step 3e (co-tenant guard, N=60)
bench/run.sh --arms A1,A1b --n 60 --warmup 6 --mode cold --seed 20261202 \
             --out-root results/step3e --tag aa-cotenant
```

`--timer a,b` alternates the timer on every run (Step 3a cross-check);
`--timer paired` polls both timers on every run against the session's
Xwayland.  `--mount-mode noloop` selects the EROFS file-backed mount for
A4..A10, and a per-arm map (`A0:loop,A1:loop,A4:noloop,A9:noloop,A10:noloop`)
mixes the two paths in one session (Step 6, session F); the contention-guard
options (`--max-load`, `--max-busy`, `--gate-port`, `--gate-poll`,
`--gate-max-wait`, `--steal-max`, `--max-replace-frac`) default to the
pre-registered Step 3c values.

Session W (warm regression, all 12 arms) needs priming runs, so it is
`--mode warm --warmup 1 --n 10`: each arm block is one priming run plus ten
production runs.
