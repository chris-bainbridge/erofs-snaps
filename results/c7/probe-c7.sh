#!/bin/bash
# probe-c7.sh -- headless Ubuntu Core 26 probe for the C.7 IoT check.
#
# Runs as root (boot-c7.py starts it with sudo).  It starts only after
# run-mode SSH is up; it sleeps 150 s before sampling memory, so the sample
# is at the SSH-ready marker + 150 s + the (recorded) probe startup delay and
# no probe work lands in the measured boot window.
say() { echo "UCD $*"; }
mono() { awk '{printf "%.6f", $1}' /proc/uptime; }
memget() { awk -v k="$1:" '$1==k{print $2}' /proc/meminfo; }

say probe_start mono="$(mono)" utc="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
for _i in 1 2 3; do
	say clock mono="$(mono)" epoch="$(date +%s.%N)"
	sleep 0.15
done
say modeenv "$(tr '\n' ';' < /var/lib/snapd/modeenv 2>/dev/null)"
say kernel "$(uname -r)"
say ip "$(ip -4 -o addr show scope global 2>/dev/null | awk '{print $2":"$4}' | paste -sd, -)"

# Passive wait: 150 s from probe start.  Nothing here loads the guest.
sleep 150
say mem150 memavail_kb="$(memget MemAvailable)" sunreclaim_kb="$(memget SUnreclaim)" \
	cached_kb="$(memget Cached)" memtotal_kb="$(memget MemTotal)" \
	slab_kb="$(memget Slab)" mono="$(mono)" delay_s=150
psi_some=$(grep '^some' /proc/pressure/memory 2>/dev/null)
psi_full=$(grep '^full' /proc/pressure/memory 2>/dev/null)
say psi_memory some="$psi_some" full="$psi_full"
say oom oom_kill="$(awk '/^oom_kill /{print $2}' /proc/vmstat 2>/dev/null)" \
	dmesg_kills="$(dmesg 2>/dev/null | grep -c 'Out of memory: Killed process')" \
	dmesg_oom="$(dmesg 2>/dev/null | grep -c 'oom-kill:')"
say seeded active="$(systemctl is-active snapd.seeded.service)" \
	mono="$(awk '/ActiveEnterTimestampMonotonic/{
		sub(/^[^=]*=/, ""); if ($1+0 > 0) printf "%.6f", $1/1000000}' \
		< <(systemctl show -p ActiveEnterTimestampMonotonic snapd.seeded.service))" \
	state="$(systemctl show -p ActiveState --value snapd.seeded.service)"

say snap_changes "$(snap changes 2>/dev/null | tail -n +2 | paste -sd'|' -)"
say snap_connections_count value="$(snap connections 2>/dev/null | tail -n +2 | wc -l)"
snap connections 2>/dev/null | tail -n +2 |
	awk '{print $1":"$2"->"$4}' | sort | while read -r c; do
		say snap_connections "$c"
	done
say snap_list "$(snap list --color=never 2>/dev/null | tail -n +2 |
	awk '{print $1"/"$2"/"$3"/"$5}' | paste -sd, -)"
say snaps_mounted "$(awk '$3=="squashfs"||$3=="erofs"{printf "%s=%s,", $2, $3}' /proc/mounts)"
say failed_units "$(systemctl list-units --failed --no-legend 2>/dev/null |
	sed 's/^[^[:alnum:]_]*//' | awk '{print $1}' | paste -sd, -)"
say seed_df "$(df -B1 /run/mnt/ubuntu-seed 2>/dev/null | tail -1 | awk '{print "size_bytes="$2" used_bytes="$3" avail_bytes="$4}')"
say PROBE-DONE mono="$(mono)"
touch /run/c7/probe.done
sync
