#!/bin/bash
# bench/ramdisk.sh -- host driver for the RAM-resident data-disk copy helper.
#
# The benchmark data disk is a qcow2 with ext4 inside, so its contents are
# only reachable from a guest.  This driver therefore boots ONE throwaway VM
# with both disks attached and lets bench/ramdisk-images.py move the images:
#
#   populate   data disk  = the ramdisk qcow2  (rw, formatted on first use)
#              extra disk = the NVMe data disk (read-only)
#              NVMe /mnt/nvme -> ramdisk /mnt/data, sha256 verified
#   archive    data disk  = the NVMe data disk (rw)
#              extra disk = the ramdisk qcow2 (rw)
#              ramdisk /mnt/nvme -> NVMe /mnt/data, sha256 verified
#
# The manifest is the session's image list (results/step6/images.tsv for set
# (b); the analogous set (c) list for session S).  No host sudo, no qemu-nbd:
# the copy happens inside a guest that already has both block devices.
#
# usage: bench/ramdisk.sh populate|archive --manifest FILE
#          [--ram-disk PATH] [--out DIR] [--tag NAME] [--keep]
#   defaults: ram disk /var/lib/ucd-ram/bench/data.qcow2 (48G sparse),
#             out dir  results/step6/ramdisk, tag = mode-<timestamp>
set -euo pipefail
EROFS_SNAPS_WORK=${EROFS_SNAPS_WORK:-$HOME/erofs-snaps-work}
here=$(cd "$(dirname "$0")" && pwd)
repo=$(dirname "$here")
VM_ROOT=${EROFS_VM_ROOT:-$EROFS_SNAPS_WORK/vm}
name=${BENCH_VM:-erofsbench}
dir=$VM_ROOT/$name
prep=$VM_ROOT/bench-prep-flat.qcow2
prep_vars=$VM_ROOT/bench-prep-VARS.fd
nvme_disk=${BENCH_NVME_DATA_DISK:-$dir/data.qcow2}
ram_dir=${UCD_RAM_DIR:-/var/lib/ucd-ram/bench}
ram_disk=$ram_dir/data.qcow2
out_root=$repo/results/step6/ramdisk
tag="" keep=0 manifest=""

mode=${1:-}
[[ $mode == populate || $mode == archive ]] ||
	{ echo "usage: ramdisk.sh populate|archive --manifest FILE [...]" >&2; exit 2; }
shift
while (($#)); do
	case $1 in
	--manifest) manifest=$2; shift 2 ;;
	--ram-disk) ram_disk=$2; shift 2 ;;
	--out) out_root=$2; shift 2 ;;
	--tag) tag=$2; shift 2 ;;
	--keep) keep=1; shift ;;
	*) echo "unknown option $1" >&2; exit 2 ;;
	esac
done
[[ -f $manifest ]] || { echo "no manifest $manifest" >&2; exit 2; }
[[ -f $nvme_disk ]] || { echo "no NVMe data disk $nvme_disk" >&2; exit 1; }
[[ -f $prep ]] || { echo "no $prep" >&2; exit 1; }
[[ -n $tag ]] || tag="$mode-$(date +%Y%m%d-%H%M%S)"
outdir=$out_root/$tag
mkdir -p "$outdir" "$(dirname "$ram_disk")"

mac=$(cat "$dir/mac")
# never launch on a MAC another qemu is already using (recorded in the report)
for pid in $(pgrep -x qemu-system-x86_64 2>/dev/null || true); do
	[[ -f $dir/qemu.pid && $(cat "$dir/qemu.pid" 2>/dev/null) == "$pid" ]] && continue
	if tr '\0' ' ' </proc/$pid/cmdline 2>/dev/null | grep -qi "mac=$mac"; then
		echo "MAC $mac is already in use by qemu pid $pid; refusing" >&2
		exit 1
	fi
done
[[ -f $dir/qemu.pid ]] && kill -0 "$(cat "$dir/qemu.pid")" 2>/dev/null &&
	{ echo "a VM of ours is already running (pid $(cat "$dir/qemu.pid"))" >&2; exit 1; }

# RAM gate: the ramdisk may have to grow by the manifest's total bytes.
manifest_bytes=$(awk -F'\t' 'NR>1 && $3 ~ /^[0-9]+$/ {s+=$3} END{print s+0}' "$manifest")
if [[ $mode == populate ]]; then need=$manifest_bytes; else need=0; fi
gate=$(python3 "$here/ramgate.py" --need-bytes "$need" --what "ramdisk-$mode")
echo "$gate"
python3 -c 'import json,sys; sys.exit(0 if json.loads(sys.argv[1])["ok"] else 3)' "$gate" ||
	{ echo "== RAM gate refused the $mode" >&2; exit 3; }

if [[ $mode == populate && ! -f $ram_disk ]]; then
	echo "== creating ramdisk data disk $ram_disk (48G sparse)"
	qemu-img create -q -f qcow2 "$ram_disk" 48G
fi

overlay=$ram_dir/helper-overlay.qcow2
vars_copy=$ram_dir/helper-VARS.fd
rm -f "$overlay"
qemu-img create -q -f qcow2 -b "$prep" -F qcow2 "$overlay" >/dev/null
cp -f "$prep_vars" "$vars_copy"

stop_vm() {
	[[ -f $dir/qemu.pid ]] || return 0
	local pid
	pid=$(cat "$dir/qemu.pid")
	kill -0 "$pid" 2>/dev/null || return 0
	echo "== stopping helper vm $pid"
	"$here/../vm/qmp.py" "$dir/qmp.sock" '{"execute":"system_powerdown"}' \
		>/dev/null 2>&1 || true
	for _ in $(seq 1 60); do
		kill -0 "$pid" 2>/dev/null || return 0
		sleep 1
	done
	kill "$pid" 2>/dev/null || true
	sleep 3
	kill -9 "$pid" 2>/dev/null || true
	return 0
}
cleanup() {
	local rc=$?
	set +e
	stop_vm
	rm -f "$overlay"
	if [[ $keep == 1 ]]; then
		echo "== keeping $overlay (--keep)"
	else
		echo "== removed helper overlay $overlay"
	fi
	exit $rc
}
trap cleanup EXIT INT TERM

ip_file=$dir/ip
ssh_opts=(-o BatchMode=yes -o StrictHostKeyChecking=no
	-o "UserKnownHostsFile=$dir/known_hosts" -o ConnectTimeout=10)
sshx() { ssh "${ssh_opts[@]}" "root@$ip" "$@"; }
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

echo "== booting helper VM ($mode)"
if [[ $mode == populate ]]; then
	data_disk=$ram_disk extra=$nvme_disk rw=0
else
	data_disk=$nvme_disk extra=$ram_disk rw=1
fi
echo "   data disk  $data_disk"
echo "   extra disk $extra (rw=$rw)"
EROFS_VM_ROOT=$VM_ROOT EROFS_VM_SYS_DISK=$overlay \
	EROFS_VM_DATA_CACHE=writeback EROFS_VM_EXTRA_DISK=$extra \
	EROFS_VM_EXTRA_DISK_RW=$rw \
	"$repo/vm/launch-vm.sh" "$name" "$data_disk" | tee "$outdir/launch.txt"
qpid=$(cat "$dir/qemu.pid")
tr '\0' ' ' </proc/"$qpid"/cmdline >"$outdir/qemu-cmdline.txt"

ip=""
found=$(resolve_ip_by_mac || true)
if [[ -n $found ]]; then
	echo "== helper guest answers on $found (mac $mac)"
	echo "$found" >"$ip_file"
	ip=$found
fi
for attempt in $(seq 1 90); do
	[[ -n $ip ]] && sshx true 2>/dev/null && break
	if (( attempt % 10 == 0 )); then
		found=$(resolve_ip_by_mac || true)
		if [[ -n $found && $found != "$ip" ]]; then
			echo "== helper guest answers on $found (mac $mac); ip file said $ip"
			echo "$found" >"$ip_file"
			ip=$found
		fi
	fi
	sleep 2
done
sshx true || { echo "helper guest never answered ssh" >&2; exit 1; }
echo "== helper guest $ip up"

rsync -a --delete --exclude .git --exclude results --exclude '*.snap' \
	-e "ssh ${ssh_opts[*]}" "$repo/" "root@$ip:/root/snap-erofs/" >/dev/null
scp -q "${ssh_opts[@]}" "$manifest" "root@$ip:/root/ramdisk-manifest.tsv"

args=("$mode" --manifest /root/ramdisk-manifest.tsv
      --report "/root/ramdisk-$mode.tsv")
if [[ $mode == populate ]]; then
	args+=(--ensure-data-disk /dev/vdb --extra-dev /dev/vdc)
else
	args+=(--src /mnt/data --dst /mnt/nvme --extra-dev /dev/vdc)
fi
set +e
sshx "python3 /root/snap-erofs/bench/ramdisk-images.py ${args[*]}"
rc=$?
set -e
scp -q "${ssh_opts[@]}" "root@$ip:/root/ramdisk-$mode.tsv" \
	"$outdir/ramdisk-$mode.tsv" || true
if [[ -f $outdir/ramdisk-$mode.tsv ]]; then
	echo "== report $outdir/ramdisk-$mode.tsv"
	column -t -s$'\t' "$outdir/ramdisk-$mode.tsv" | cut -c1-140 || true
fi
echo "== $mode exit status $rc"
exit $rc
