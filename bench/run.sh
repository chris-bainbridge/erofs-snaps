#!/bin/bash
# bench/run.sh -- host driver for the launch-timing benchmark.
#
# Boots a throwaway qcow2 overlay backed by the flattened bench-prep disk, waits for the
# GNOME session, runs the randomised schedule in the guest with
# bench/guest-run.py, copies CSV + metadata back into results/step3b/ (or
# --out-root), and destroys the overlay.  Both the flat master and data disk
# are never modified (the overlay is the only writable layer; VARS.fd is
# restored from the post-prep copy on every session).
#
# Step 3b noise reduction (pre-registered, see results/step3b/PROTOCOL.md):
#   * host page-cache pre-warm: the whole OS-disk image chain is read into
#     host RAM before the guest boots, so vda reads are served from RAM the
#     same way in every run instead of warming up over the session
#   * --warmup W leading blocks are recorded with warmup=1 (excluded)
#   * the guest writes a noise audit (running units + top CPU) per session
#   * host.json records load/mpstat/other-qemu at session start and end, and
#     the session is postponed while load1 > 24 on a 32-core host
#
# Step 3c contention guard (pre-registered, results/step3c/PROTOCOL.md):
#   * bench/host-gate.py samples the host at 1 Hz for the whole session
#     (load1, aggregate CPU busy from /proc/stat, non-ours qemu CPU%; the log
#     is kept as host-sampler.log) and answers the guest's gate queries
#   * the guest pauses before every run until load1 < 16 and the busy
#     fraction over the last 10 s < 0.50, and marks a run invalid if its own
#     launch window shows steal > 5% or host busy > 0.50
#   * an SSH reverse tunnel to 127.0.0.1:<port> is opened as a fallback path
#     to the gate server (the host address $host_ip is tried first)
#
# usage:
#   bench/run.sh --arms A0,A1,A1b,A4 --n 3 --mode cold --seed 1
#                [--warmup W] [--profile normal|throttle]
#                [--timer introspect|paired] [--mount-mode loop|noloop|MAP]
#                [--cold-min-sectors N] [--warm-max-sectors N]
#                [--max-replace-frac F] [--steal-max F]
#                [--settle-seconds S] [--tag NAME] [--out-root DIR] [--keep]
#   (MAP is a per-arm list such as A0:loop,A1:loop,A4:noloop,A9:noloop,A10:noloop;
#    warm mode needs --warmup >= 1: the priming runs of every arm block.)
set -euo pipefail
EROFS_SNAPS_WORK=${EROFS_SNAPS_WORK:-$HOME/erofs-snaps-work}
host_ip=${EROFS_SNAPS_HOST_IP:-10.0.2.2}
here=$(cd "$(dirname "$0")" && pwd)
repo=$(dirname "$here")
VM_ROOT=${EROFS_VM_ROOT:-$EROFS_SNAPS_WORK/vm}
name=${BENCH_VM:-erofsbench}
dir=$VM_ROOT/$name
prep=$VM_ROOT/bench-prep.qcow2
prep_vars=$VM_ROOT/bench-prep-VARS.fd
sysdisk=$dir/session-overlay.qcow2

arms=A0,A1,A1b,A4 n=3 mode=cold seed=1 timer=introspect mount_mode=loop
cold_min=10000 warm_max=2048 settle=20 tag="" keep=0 extra=()
warmup=0 profile=normal out_root=$repo/results/step3b
max_load=16 max_busy=0.50 gate_port=18081 gate_poll=5 gate_max_wait=3600
steal_max=0.05 replace_frac=0.5 cotenant_max=100
# Step 6 amendment 1: RAM-resident storage (tmpfs) instead of the NVMe disk
storage=nvme ram_dir=${UCD_RAM_DIR:-/var/lib/ucd-ram/bench}
images_manifest="" nvme_disk=""
experiment=p
seed_configs="A0,A1,A6,A6-file,A9,A9-file,AH,AH-file"
seed_payloads="accountsservice,avahi,bare,bluez,bolt,core24,core26,core26-desktop-variant,fprintd,geoclue,gnome-desktop-runtime,gtk-common-themes,kf6-core26,network-manager,pc-desktop,pc-kernel,pipewire,plasma-core-desktop,plasma-desktop-session,provd,snapd,ubuntu-desktop-a11y,ubuntu-desktop-init,ubuntu-desktop-session"
while (($#)); do
	case $1 in
	--arms) arms=$2; shift 2 ;;
	--n) n=$2; shift 2 ;;
	--mode) mode=$2; shift 2 ;;
	--seed) seed=$2; shift 2 ;;
	--timer) timer=$2; shift 2 ;;
	--mount-mode) mount_mode=$2; shift 2 ;;
	--warmup) warmup=$2; shift 2 ;;
	--profile) profile=$2; shift 2 ;;
	--out-root) out_root=$2; shift 2 ;;
	--max-load) max_load=$2; shift 2 ;;
	--max-busy) max_busy=$2; shift 2 ;;
	--cotenant-max) cotenant_max=$2; shift 2 ;;
	--steal-max) steal_max=$2; shift 2 ;;
	--max-replace-frac) replace_frac=$2; shift 2 ;;
	--gate-port) gate_port=$2; shift 2 ;;
	--gate-max-wait) gate_max_wait=$2; shift 2 ;;
	--cold-min-sectors) cold_min=$2; shift 2 ;;
	--warm-max-sectors) warm_max=$2; shift 2 ;;
	--settle-seconds) settle=$2; shift 2 ;;
	--tag) tag=$2; shift 2 ;;
	--storage) storage=$2; shift 2 ;;
	--ram-dir) ram_dir=$2; shift 2 ;;
	--images-manifest) images_manifest=$2; shift 2 ;;
	--nvme-data-disk) nvme_disk=$2; shift 2 ;;
	--experiment) experiment=$2; shift 2 ;;
	--configs) seed_configs=$2; shift 2 ;;
	--payloads) seed_payloads=$2; shift 2 ;;
	--keep) keep=1; shift ;;
	*) echo "unknown option $1" >&2; exit 2 ;;
	esac
done
[[ -n $tag ]] || tag="pilot-$(date +%Y%m%d-%H%M%S)"
case $experiment in
p|seed) ;;
*) echo "unknown --experiment $experiment (p|seed)" >&2; exit 2 ;;
esac
case $storage in
nvme|ram) ;;
*) echo "unknown --storage $storage (nvme|ram)" >&2; exit 2 ;;
esac
outdir=$out_root/$tag
mkdir -p "$outdir"

[[ -f $prep ]] || { echo "no $prep (run bench/prep-guest.sh first)" >&2; exit 1; }
[[ -f $prep_vars ]] || { echo "no $prep_vars" >&2; exit 1; }
nvme_disk=${nvme_disk:-$dir/data.qcow2}
[[ -f $nvme_disk ]] || { echo "no data disk $nvme_disk" >&2; exit 1; }
[[ -f $dir/qemu.pid ]] && kill -0 "$(cat "$dir/qemu.pid")" 2>/dev/null &&
	{ echo "a VM of ours is already running (pid $(cat "$dir/qemu.pid"))" >&2; exit 1; }

# ------------------------------------------------------- RAM-resident storage
# Step 6 amendment 1c: the data disk and a per-session copy of the flat OS disk
# live on the host tmpfs (/var/lib/ucd-ram/bench), both cache=writeback (on
# tmpfs the page cache *is* the device), so the shared NVMe and host page
# cache eviction cannot leak into the measurement.  The host pre-warm step is
# then meaningless and is skipped.  A pre-launch free-RAM gate refuses the
# session unless MemAvailable >= need + 8 GiB and the tmpfs has room.
ram_session=""
prewarm=1
source_data_disk=$dir/data.qcow2
data_cache=none
if [[ $storage == ram ]]; then
	mkdir -p "$ram_dir"
	ram_session=$ram_dir/session-$tag
	# a re-run with the same tag starts from a clean session directory
	rm -rf "$ram_session"
	mkdir -p "$ram_session"
	prewarm=0
	data_cache=writeback
	# per-session copy of the fully flattened prepared OS disk; QEMU must not
	# follow an NVMe backing file during a RAM-resident run.
	ram_prep_master=$VM_ROOT/bench-prep-flat.qcow2
	[[ -f $ram_prep_master ]] || {
		echo "no flattened OS disk $ram_prep_master" >&2; exit 1; }
	ram_prep=$ram_session/bench-prep-flat.qcow2
	ram_vars=$ram_session/VARS.fd
	ram_ovmf=$ram_session/OVMF_CODE_4M.secboot.fd
	ram_data=$ram_session/data.qcow2
	copy_bytes=$(( $(stat -c %s "$ram_prep_master") + \
		$(stat -c %s /usr/share/OVMF/OVMF_CODE_4M.secboot.fd) + 4 * 1024**3 ))
	gate=$(python3 "$here/ramgate.py" --need-bytes "$copy_bytes" \
		--tmpfs "$ram_dir" --what "session-$tag")
	echo "$gate"
	python3 -c 'import json,sys; sys.exit(0 if json.loads(sys.argv[1])["ok"] else 3)' \
		"$gate" || { echo "== RAM gate refused session $tag" >&2; exit 3; }
	echo "== copying bench-prep-flat.qcow2 (sha256-verified) to $ram_prep"
	cp --sparse=always "$ram_prep_master" "$ram_prep"
	a=$(sha256sum "$ram_prep_master" | cut -d' ' -f1)
	b=$(sha256sum "$ram_prep" | cut -d' ' -f1)
	[[ $a == "$b" ]] || { echo "prep copy sha256 mismatch" >&2; exit 1; }
	cp -f "$prep_vars" "$ram_vars"
	cp -f /usr/share/OVMF/OVMF_CODE_4M.secboot.fd "$ram_ovmf"
	prep=$ram_prep
	prep_vars=$ram_vars
	sysdisk=$ram_session/overlay.qcow2
	[[ -f $ram_data ]] || qemu-img create -q -f qcow2 "$ram_data" 48G
	source_data_disk=$ram_data
	# Stage source images through a short-lived helper VM before the actual
	# session.  The benchmark VM then has no NVMe data disk open at all.
	if [[ -n $images_manifest ]]; then
		BENCH_NVME_DATA_DISK="${nvme_disk:-$dir/data.qcow2}" \
			"$here/ramdisk.sh" populate --manifest "$images_manifest" \
			--ram-disk "$ram_data" --out "$outdir/staging" --tag "$tag-images"
	fi
fi

ip_file=$dir/ip
mac=$(cat "$dir/mac")
ssh_opts=(-o BatchMode=yes -o StrictHostKeyChecking=no
	-o "UserKnownHostsFile=$dir/known_hosts" -o ConnectTimeout=10)
sshx() { ssh "${ssh_opts[@]}" "root@$ip" "$@"; }
scp_from() { scp -q "${ssh_opts[@]}" "root@$ip:$1" "$2"; }

gate_pid="" tunnel_pid=""
stop_gate() {
	if [[ -n ${tunnel_pid:-} ]]; then
		kill "$tunnel_pid" 2>/dev/null || true
		tunnel_pid=""
	fi
	if [[ -n ${gate_pid:-} ]]; then
		kill "$gate_pid" 2>/dev/null || true
		gate_pid=""
	fi
	return 0
}

stop_vm() {
	[[ -f $dir/qemu.pid ]] || return 0
	local pid
	pid=$(cat "$dir/qemu.pid")
	kill -0 "$pid" 2>/dev/null || return 0
	echo "== stopping vm $pid"
	"$here/../vm/qmp.py" "$dir/qmp.sock" \
		'{"execute":"system_powerdown"}' >/dev/null 2>&1 || true
	for _ in $(seq 1 60); do
		kill -0 "$pid" 2>/dev/null || return 0
		sleep 1
	done
	echo "== vm $pid ignored the power button; killing"
	kill "$pid" 2>/dev/null || true
	sleep 3
	kill -9 "$pid" 2>/dev/null || true
	for _ in $(seq 1 10); do
		kill -0 "$pid" 2>/dev/null || return 0
		sleep 1
	done
	return 0
}

cleanup() {
	local rc=$?
	set +e
	echo "== cleanup: sampler, tunnel, vm"
	stop_gate
	stop_vm
	if [[ $keep == 1 ]]; then
		echo "== keeping $sysdisk (--keep)"
	else
		rm -f "$sysdisk"
	fi
	if [[ -n ${ram_session:-} ]]; then
		if [[ $keep == 1 ]]; then
			echo "== keeping RAM session dir $ram_session (--keep)"
		else
			rm -rf "$ram_session"
			echo "== removed RAM session dir $ram_session"
		fi
	fi
	if [[ -f $dir/qemu.pid ]] && kill -0 "$(cat "$dir/qemu.pid")" 2>/dev/null; then
		echo "!! qemu $(cat "$dir/qemu.pid") is still alive after cleanup" >&2
	fi
	exit $rc
}
trap cleanup EXIT INT TERM

# ------------------------------------------------------- contention guard (a)
# 1 Hz host sampler + gate API; read-only /proc access to other VMs.  The
# log stays in the session directory as host-sampler.log.
python3 "$here/host-gate.py" --log "$outdir/host-sampler.log" \
	--bind "127.0.0.1,$host_ip" --port "$gate_port" --our-mac "$mac" \
	--our-name "erofs-$name" --our-pid-file "$dir/qemu.pid" \
	--residency-dir "$ram_session" \
	--residency-files "$ram_session/qemu-block-files.json" \
	--max-load "$max_load" --max-busy "$max_busy" \
	--cotenant-max "$cotenant_max" \
	>"$outdir/host-gate.log" 2>&1 &
gate_pid=$!
# Fail fast if the sampler could not start: if another service already owns
# --gate-port, /gate would answer 404 forever and the pre-boot wait would
# sit there until --gate-max-wait (wasted a 30 min wait on 2026-11-29:
# gtk4-broadwayd on 18081).
sleep 1
if ! kill -0 "$gate_pid" 2>/dev/null; then
	echo "host contention sampler failed to start:" >&2
	cat "$outdir/host-gate.log" >&2
	echo "pick a free --gate-port (e.g. ss -ltn | grep $gate_port)" >&2
	exit 1
fi

gate_json() { python3 - "$@" <<'PY'
import json, urllib.request, sys
url = sys.argv[1]
try:
    with urllib.request.urlopen(url, timeout=3) as r:
        print(r.read().decode())
except Exception as err:            # noqa: BLE001
    print(json.dumps({"ok": False, "error": str(err)}))
PY
}

# Pre-registered pause rule (b) also applies before boot.  A single wait
# longer than 30 min aborts the session.
waited=0
while :; do
	st=$(gate_json "http://127.0.0.1:$gate_port/gate")
	ok=$(python3 -c 'import json,sys; print(int(bool(json.loads(sys.argv[1]).get("ok"))))' "$st")
	if [[ $ok == 1 ]]; then
		break
	fi
	echo "== host gate closed before boot: $st (waited ${waited}s)"
	sleep "$gate_poll"
	waited=$((waited + gate_poll))
	if ((waited >= gate_max_wait)); then
		echo "host still contended after ${waited}s; aborting session" >&2
		exit 1
	fi
done
echo "== host gate open: load1 $(cut -d' ' -f1 /proc/loadavg) (waited ${waited}s)"

echo "== session $tag: creating throwaway overlay from flat OS disk"
rm -f "$sysdisk"
qemu-img create -q -f qcow2 -b "$prep" -F qcow2 "$sysdisk" >/dev/null
cp -f "$prep_vars" "$dir/VARS.fd"

hostjson=$outdir/host.json
{
	printf '{\n'
	printf ' "tag": "%s",\n' "$tag"
	printf ' "date": "%s",\n' "$(date -Is)"
	printf ' "mac": "%s",\n' "$mac"
	printf ' "host_loadavg_at_start": "%s",\n' "$(cut -d' ' -f1-3 /proc/loadavg)"
	printf ' "load_gate_max_load1": %s,\n' "$max_load"
	printf ' "load_gate_max_busy_10s": %s,\n' "$max_busy"
	printf ' "load_gate_waited_s": %s,\n' "$waited"
	printf ' "contention_guard": {"sampler": "bench/host-gate.py", "sample_hz": 1, "max_load1": %s, "max_busy_10s": %s, "max_qemu_other_cpu_pct_10s_mean": %s, "cotenant_invalid_peak_pct": %s, "gate_poll_s": %s, "gate_max_wait_s": %s, "steal_max_frac": %s, "replacement_cap_frac": %s, "gate_port": %s, "sampler_log": "host-sampler.log", "our_qemu_exclusion": "pid file + mac + -name", "swap_rule": "amendment 1a: our qemu VmSwap growth over the run, or a non-resident page of the RAM session disk files (fincore+mincore, before/after), or MemAvailable < 8 GiB; host-wide pswpin/pswpout are covariates only", "residency_dir": "%s"},\n' \
		"$max_load" "$max_busy" "$cotenant_max" "$cotenant_max" "$gate_poll" "$gate_max_wait" "$steal_max" "$replace_frac" "$gate_port" "${ram_session:-}"
	printf ' "qemu_cpu_set": "%s",\n' "${EROFS_VM_CPU_SET-6,11,14,26}"
	printf ' "bench_prep": "%s",\n' "$prep"
	printf ' "data_disk": "%s",\n' "$source_data_disk"
	printf ' "storage": "%s",\n' "$storage"
	printf ' "data_disk_cache": "%s",\n' "$data_cache"
	printf ' "ram_session_dir": "%s",\n' "${ram_session:-}"
	printf ' "images_manifest": "%s",\n' "$images_manifest"
	printf ' "host_prewarm": %s,\n' "$([[ $prewarm == 1 ]] && echo true || echo false)"
	printf ' "host_cpus": %s,\n' "$(nproc)"
	printf ' "host_kernel": "%s",\n' "$(uname -r)"
	printf ' "profile": "%s",\n' "$profile"
	printf ' "protocol": {"n": %s, "warmup_blocks": %s, "mode": "%s", "seed": %s, "timer": "%s", "mount_mode": "%s", "arms": "%s", "experiment": "%s"},\n' \
		"$n" "$warmup" "$mode" "$seed" "$timer" "$mount_mode" "$arms" "$experiment"
	printf ' "protocol_note": "one block = one cold run of each arm; warm = consecutive runs per arm; the first warmup_blocks blocks (cold) are flagged warmup=1 and excluded from analysis"\n'
	printf '}\n'
} >"$hostjson"
python3 "$here/host-meta.py" "$hostjson" start

# ----------------------------------------------------- OS-disk cache pre-warm
# The OS disk (vda) still uses cache=writeback, so its reads are served from
# host RAM once the qcow2 chain is resident.  Reading the chain before boot
# makes that true from the first run of the session instead of the third
# block (Step 3a: 3.7 s -> 2.3 s drift over 12 runs).
# Step 6 amendment 1: skipped when the whole session is RAM-resident (tmpfs),
# where the pre-warm has no effect by construction.
if [[ $prewarm == 0 ]]; then
	echo "== RAM-resident session: host OS-disk pre-warm skipped"
else
	chain=()
	base=$(cat "$dir/base" 2>/dev/null || true)
	[[ -n $base && -f $base ]] && chain+=("$base")
	chain+=("$prep" "$sysdisk")
	pw_start=$(date +%s.%N)
	pw_bytes=0
	for f in "${chain[@]}"; do
		cat "$f" >/dev/null
		pw_bytes=$((pw_bytes + $(stat -c %s "$f")))
	done
	pw_end=$(date +%s.%N)
	python3 - "$hostjson" "$pw_bytes" "$pw_start" "$pw_end" "${chain[@]}" <<'PY'
import json, sys
meta = json.load(open(sys.argv[1]))
meta["host_prewarm"] = {
    "files": sys.argv[5:],
    "bytes": int(sys.argv[2]),
    "seconds": round(float(sys.argv[4]) - float(sys.argv[3]), 2),
    "note": "cat <file> >/dev/null of the whole qcow2 chain before boot",
}
json.dump(meta, open(sys.argv[1], "w"), indent=1)
print(f"== pre-warmed OS-disk chain: {int(sys.argv[2])/1e9:.2f} GB in "
      f"{float(sys.argv[4])-float(sys.argv[3]):.1f} s")
PY
fi

# pre-launch RAM gate (again: the copies above have consumed tmpfs)
if [[ $storage == ram ]]; then
	# The flat OS and any manifested images have already been copied into
	# tmpfs; only reserve space for the session overlay's growth here.
	need=$((4 * 1024**3))
	gate=$(python3 "$here/ramgate.py" --need-bytes "$need" --tmpfs "$ram_dir" \
		--what "session-$tag-overlay-growth")
	echo "$gate"
	python3 -c 'import json,sys; sys.exit(0 if json.loads(sys.argv[1])["ok"] else 3)' \
		"$gate" || { echo "== RAM gate refused the launch" >&2; exit 3; }
fi

env EROFS_VM_ROOT=$VM_ROOT EROFS_VM_SYS_DISK=$sysdisk \
	EROFS_VM_DATA_CACHE=$data_cache \
	EROFS_VM_OVMF_CODE="${ram_ovmf:-/usr/share/OVMF/OVMF_CODE_4M.secboot.fd}" \
	EROFS_VM_VARS_FILE="${ram_vars:-$dir/VARS.fd}" \
	"$repo/vm/launch-vm.sh" "$name" "$source_data_disk" | tee "$outdir/launch.txt"

# record the exact qemu command line and vCPU pinning while it runs
if [[ -s $dir/qemu.pid ]]; then
	qpid=$(cat "$dir/qemu.pid")
	tr '\0' ' ' </proc/"$qpid"/cmdline >"$outdir/qemu-cmdline.txt"
	python3 - "$hostjson" "$outdir/qemu-cmdline.txt" <<'PY'
import json, sys
meta = json.load(open(sys.argv[1]))
meta["qemu_cmdline"] = open(sys.argv[2]).read().strip()
json.dump(meta, open(sys.argv[1], "w"), indent=1)
PY
fi

if [[ $storage == ram ]]; then
	python3 "$here/qemu_blocks.py" --qmp-socket "$dir/qmp.sock" \
		--ram-root /var/lib/ucd-ram --manifest "$ram_session/qemu-block-files.json" \
		| tee "$outdir/qemu-block-files.log"
fi

# ------------------------------------------------------------ I/O profile
# Step 6 amendment 1: named profiles are always applied (ram zeroes every
# limit so nothing leaks between sessions) and the canonical name is what
# lands in host.json and in every row's `profile` column.
case $profile in
normal) profile=ram ;;
throttle) profile=emmc ;;
ram|nvme|emmc) ;;
*) echo "unknown --profile $profile (ram|nvme|emmc)" >&2; exit 2 ;;
esac
echo "== applying data-disk I/O profile '$profile'"
throttle_json=$(python3 "$here/host-throttle.py" "$dir/qmp.sock" \
	"$source_data_disk" "$profile") || {
	echo "profile application failed: $throttle_json" >&2; exit 1; }
echo "$throttle_json"
python3 - "$hostjson" "$throttle_json" <<'PY'
import json, sys
meta = json.load(open(sys.argv[1]))
meta["throttle"] = json.loads(sys.argv[2])
meta["profile"] = json.loads(sys.argv[2])["profile"]
json.dump(meta, open(sys.argv[1], "w"), indent=1)
PY

echo "== waiting for ssh"
for _ in $(seq 1 90); do
	ip=$(cat "$ip_file" 2>/dev/null || true)
	[[ -n $ip ]] && sshx true 2>/dev/null && break
	sleep 2
done
# DHCP can hand the guest a different address than $dir/ip records
# (launch-vm.sh only prints the file, it never refreshes it).  Before
# giving up, sweep the bridge read-only and match our pinned MAC in the
# ARP table; other VMs are only ever pinged, never touched.
resolve_ip_by_mac() {
	local iface=${EROFS_VM_BRIDGE:-qemubr0} subnet base found
	subnet=$(ip -4 -o addr show dev "$iface" 2>/dev/null |
		awk '{print $4; exit}')
	[[ -n $subnet ]] || return 1
	base=${subnet%.*/*}
	for i in $(seq 1 254); do
		ping -c1 -W1 "$base.$i" >/dev/null 2>&1 &
	done
	wait
	found=$(ip -4 neigh show dev "$iface" |
		awk -v m="$mac" 'tolower($3) == tolower(m) {print $1; exit}')
	[[ -n $found ]] && echo "$found"
}
if ! sshx true 2>/dev/null; then
	found=$(resolve_ip_by_mac || true)
	if [[ -n $found && $found != "$ip" ]]; then
		echo "== guest answers on $found (mac $mac); ip file said $ip"
		echo "$found" >"$ip_file"
		ip=$found
	fi
fi
sshx true || { echo "guest never answered ssh" >&2; exit 1; }
echo "== guest $ip up: $(sshx 'uname -r')"

# Path to the gate server from inside the guest: the host address
# ($host_ip) first, and an SSH reverse tunnel on the guest's loopback as the
# fallback in case a host firewall blocks the host address.
ssh "${ssh_opts[@]}" -N -o ExitOnForwardFailure=yes -o ServerAliveInterval=15 \
	-R "$gate_port:127.0.0.1:$gate_port" "root@$ip" \
	>"$outdir/gate-tunnel.log" 2>&1 &
tunnel_pid=$!

echo "== syncing harness into the guest"
rsync -a --delete --exclude .git --exclude results \
	--exclude '*.snap' -e "ssh ${ssh_opts[*]}" \
	"$repo/" "root@$ip:/root/snap-erofs/" >/dev/null
scp -q "${ssh_opts[@]}" "$hostjson" "root@$ip:/root/bench-host.json"

# ------------------------------------------------- RAM data-disk preparation
# The ramdisk data disk may be brand new (no filesystem) or stale; mount it,
# then populate it from the read-only NVMe disk with the manifest's images,
# each verified against images.tsv before and after the copy (Step 6
# amendment 1: the NVMe disk stays the source of truth).
if [[ $storage == ram ]]; then
	set +e
	sshx "python3 /root/snap-erofs/bench/ramdisk-images.py ensure \
		--ensure-data-disk /dev/vdb"
	ensure_rc=$?
	set -e
	[[ $ensure_rc == 0 ]] || {
		echo "ramdisk data disk could not be mounted (rc=$ensure_rc)" >&2
		exit 1; }
	if [[ -n $images_manifest ]]; then
		# The images were SHA-verified by the staging helper before boot.  Do not
		# attach the NVMe archive disk to the benchmark QEMU process.
		echo "== RAM images staged before session launch"
	fi
fi

echo "== running schedule"
set +e
manifest_arg=()
[[ -n $images_manifest ]] && manifest_arg=(--images-manifest /root/ramdisk-manifest.tsv)
if [[ $experiment == seed ]]; then
	sshx "python3 /root/snap-erofs/bench/guest-seed.py \
		--configs $seed_configs --payloads $seed_payloads \
		--n $n --seed $seed --warmup $warmup --profile $profile \
		--storage $storage \
		${manifest_arg[*]:-} \
		--cold-min-sectors $cold_min \
		--gate-urls http://$host_ip:$gate_port,http://127.0.0.1:$gate_port \
		--gate-poll $gate_poll --gate-max-wait $gate_max_wait \
		--max-host-load $max_load --max-host-busy $max_busy \
		--max-cotenant-pct $cotenant_max \
		--steal-max $steal_max --max-replace-frac $replace_frac \
		--out /mnt/data/bench/seed-runs-$tag.csv \
		--meta /mnt/data/bench/seed-meta-$tag.json \
		--host-meta /root/bench-host.json" 2>&1 | tee "$outdir/guest.log"
else
	sshx "python3 /root/snap-erofs/bench/guest-run.py \
		--arms $arms --n $n --mode $mode --seed $seed \
		--timer $timer --mount-mode $mount_mode \
		--warmup $warmup --profile $profile --storage $storage \
		--cold-min-sectors $cold_min --warm-max-sectors $warm_max \
		--settle-seconds $settle \
		--gate-urls http://$host_ip:$gate_port,http://127.0.0.1:$gate_port \
		--gate-poll $gate_poll --gate-max-wait $gate_max_wait \
		--max-host-load $max_load --max-host-busy $max_busy \
		--max-cotenant-pct $cotenant_max \
		--steal-max $steal_max --max-replace-frac $replace_frac \
		--out /mnt/data/bench/runs-$tag.csv --meta /mnt/data/bench/meta-$tag.json \
		--host-meta /root/bench-host.json" 2>&1 | tee "$outdir/guest.log"
fi
rc=${PIPESTATUS[0]}
set -e

if [[ $experiment == seed ]]; then
	scp_from "/mnt/data/bench/seed-runs-$tag.csv" "$outdir/seed-runs.csv" || true
	scp_from "/mnt/data/bench/seed-meta-$tag.json" "$outdir/seed-meta.json" || true
	scp_from "/mnt/data/bench/seed-runs-$tag.csv" "$outdir/runs.csv" || true
	scp_from "/mnt/data/bench/seed-meta-$tag.json" "$outdir/meta.json" || true
else
scp_from "/mnt/data/bench/runs-$tag.csv" "$outdir/runs.csv" || true
scp_from "/mnt/data/bench/meta-$tag.json" "$outdir/meta.json" || true
scp_from "/mnt/data/bench/noise-$tag.json" "$outdir/noise.json" || true
fi

# record the gate state at session end, then stop the tunnel and sampler
st=$(gate_json "http://127.0.0.1:$gate_port/gate")
python3 - "$hostjson" "$st" <<'PY'
import json, sys
meta = json.load(open(sys.argv[1]))
try:
    meta["host_gate_end"] = json.loads(sys.argv[2])
except ValueError:
    meta["host_gate_end"] = {"error": sys.argv[2]}
json.dump(meta, open(sys.argv[1], "w"), indent=1)
PY
stop_gate
sampler_lines=$(wc -l <"$outdir/host-sampler.log" 2>/dev/null || echo 0)
echo "== host sampler: $sampler_lines samples in $outdir/host-sampler.log"

echo "== results in $outdir"
[[ -f $outdir/runs.csv ]] && column -s, -t <"$outdir/runs.csv" | cut -c1-160 || true
python3 "$here/host-meta.py" "$hostjson" end "${qpid:-0}"
exit "$rc"
