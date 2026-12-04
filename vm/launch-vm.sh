#!/bin/bash
# Launch a VM with an extra virtio data disk.
#
# A VM-lab start_qemu() helper may have a fixed drive list and the
# q35 machine has no pcie-root-port, so virtio-blk cannot be hot-plugged
#.
# This script is start_qemu() copied verbatim plus one -drive, and is
# used after the VM lab's create helper has made a state directory with
# the base image named by EROFS_BASE_IMAGE
# has created the state directory (boot it once, stop it, add the data
# disk, relaunch with this script).
#
# usage: launch-vm.sh <name> [data-disk]
#
# CPU pinning: the guest is 4 vCPU / 8 GiB.  Every qemu thread
# is confined at launch to EROFS_VM_CPU_SET (default 6,11,14,26 - four host
# cores that were idle in `mpstat -P ALL 1 3` when the set was chosen),
# and after startup each KVM vCPU thread is additionally pinned 1:1 to
# one of those cores.  Set EROFS_VM_CPU_SET="" to disable pinning.
#
# System disk: EROFS_VM_SYS_DISK overrides $dir/overlay.qcow2, which is how
# a benchmark session boots from a throwaway overlay backed by
# bench-prep.qcow2 instead of the persistent overlay.
#
# RAM-resident storage:
#   EROFS_VM_DATA_CACHE   cache mode of the data disk (default `none`;
#                       `writeback` when the disk lives on tmpfs, where the
#                       page cache is the device)
#   EROFS_VM_EXTRA_DISK   optional third virtio disk (used by the ramdisk
#                       image copy helper to expose the NVMe data disk to the
#                       guest); read-only unless EROFS_VM_EXTRA_DISK_RW=1
set -euo pipefail
name=${1:?usage: launch-vm.sh <name> [data-disk]}
root=${EROFS_VM_ROOT:-$HOME/erofs-snaps-work/vm}
dir=$root/$name
disk=${2:-$dir/data.qcow2}
sys=${EROFS_VM_SYS_DISK:-$dir/overlay.qcow2}
cpuset=${EROFS_VM_CPU_SET-6,11,14,26}
smp=${EROFS_VM_SMP:-4}
memory=${EROFS_VM_MEMORY_MB:-8192}
data_cache=${EROFS_VM_DATA_CACHE:-none}
[[ -f $disk ]] || { echo "no data disk $disk" >&2; exit 1; }
[[ -f $sys ]] || { echo "no system disk $sys" >&2; exit 1; }
case $data_cache in
none) drive="file=$disk,if=virtio,format=qcow2,cache=none,aio=io_uring" ;;
writeback) drive="file=$disk,if=virtio,format=qcow2,cache=writeback,aio=io_uring" ;;
*) echo "unknown EROFS_VM_DATA_CACHE $data_cache (none|writeback)" >&2; exit 1 ;;
esac
extra=()
if [[ -n ${EROFS_VM_EXTRA_DISK:-} ]]; then
	[[ -f $EROFS_VM_EXTRA_DISK ]] || {
		echo "no extra disk $EROFS_VM_EXTRA_DISK" >&2; exit 1; }
	if [[ ${EROFS_VM_EXTRA_DISK_RW:-0} == 1 ]]; then
		extra=(-drive "file=$EROFS_VM_EXTRA_DISK,if=virtio,format=qcow2,cache=none")
	else
		extra=(-drive "file=$EROFS_VM_EXTRA_DISK,if=virtio,format=qcow2,cache=none,readonly=on")
	fi
fi
mac=$(cat "$dir/mac")
EROFS_VM_OVMF_CODE=${EROFS_VM_OVMF_CODE:-/usr/share/OVMF/OVMF_CODE_4M.secboot.fd}
EROFS_VM_VARS_FILE=${EROFS_VM_VARS_FILE:-$dir/VARS.fd}
EROFS_VM_BRIDGE_HELPER=/usr/lib/qemu/qemu-bridge-helper
rm -f "$dir/qemu.pid"
launch=(qemu-system-x86_64)
if [[ -n $cpuset ]]; then
	launch=(taskset -c "$cpuset" "${launch[@]}")
fi
"${launch[@]}" \
	-name "erofs-$name" \
	-enable-kvm \
	-machine q35 \
	-cpu host \
	-smp "$smp" \
	-m "$memory" \
	-drive "if=pflash,format=raw,readonly=on,file=$EROFS_VM_OVMF_CODE" \
	-drive "if=pflash,format=raw,file=$EROFS_VM_VARS_FILE" \
	-drive "file=$sys,if=virtio,format=qcow2" \
	-drive "$drive" \
	"${extra[@]}" \
	-device virtio-vga \
	-display none \
	-monitor none \
	-netdev "bridge,br=qemubr0,id=net0,helper=$EROFS_VM_BRIDGE_HELPER" \
	-device "virtio-net-pci,netdev=net0,mac=$mac" \
	-qmp "unix:$dir/qmp.sock,server=on,wait=off" \
	-serial "file:$dir/serial.log" \
	-pidfile "$dir/qemu.pid" \
	-daemonize \
	>>"$dir/qemu.log" 2>&1
for _ in $(seq 1 60); do
	[[ -s $dir/qemu.pid ]] && break
	sleep 1
done
[[ -s $dir/qemu.pid ]] || { echo "qemu did not start, see $dir/qemu.log" >&2; exit 1; }
pid=$(cat "$dir/qemu.pid")

# Per-vCPU pinning.  This qemu build does not name its vCPU threads
# (every thread's comm is "qemu-system-x86"), so the thread ids come from
# QMP query-cpus-fast and each vCPU is pinned 1:1 to one core of $cpuset.
pinned=""
if [[ -n $cpuset ]]; then
	IFS=, read -r -a cores <<<"$cpuset"
	pinned=$(python3 - "$dir/qmp.sock" "${cores[@]}" <<'PY'
import json, socket, subprocess, sys

sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
sock.settimeout(30)
sock.connect(sys.argv[1])
stream = sock.makefile("rwb")


def greeting():
    while True:
        msg = json.loads(stream.readline())
        if "QMP" in msg:
            return msg


def cmd(obj):
    stream.write(json.dumps(obj).encode() + b"\n")
    stream.flush()
    while True:
        msg = json.loads(stream.readline())
        if "event" in msg:
            continue
        if "return" in msg or "error" in msg:
            return msg


greeting()
cmd({"execute": "qmp_capabilities"})
reply = cmd({"execute": "query-cpus-fast"})
cores = [int(c) for c in sys.argv[2:]]
out = []
for i, cpu in enumerate(reply.get("return", [])):
    tid = cpu.get("thread-id")
    core = cores[i % len(cores)]
    if tid and subprocess.run(["taskset", "-pc", str(core), str(tid)],
                              capture_output=True).returncode == 0:
        out.append(f"vcpu{cpu.get('cpu-index')}/{tid}->{core}")
print(" ".join(out))
PY
)
fi
echo "qemu pid $pid, mac $mac, ip $(cat "$dir/ip")"
echo "system disk $sys"
if [[ -n $cpuset ]]; then
	echo "cpu set $cpuset; vcpu pins: ${pinned:-none found}"
fi
