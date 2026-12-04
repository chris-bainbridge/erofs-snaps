#!/bin/bash
# guest-probe.sh -- measured-boot probe, run as root inside a UC Desktop VM
# by boot/bootrun.py over the serial console.
#
# It emits one "UCD <key>=<value> ..." line per observation on stdout (the
# serial console) and ends with "UCD PROBE-DONE", then powers the VM off.
#
# Definitions (see boot/README.md):
#   * every marker is a guest CLOCK_MONOTONIC/BOOTTIME time in seconds
#     (/proc/uptime or journal short-monotonic), so it can be mapped onto the
#     host clock with the three "clock" pairs printed at the start;
#   * session_ready is the JOURNAL time of the later of the user manager's
#     graphical-session.target and gnome-shell's "GNOME Shell started" record,
#     with the live poll below as cross-check/fallback;
#   * mem150 is sampled 150 s after session_ready (SETTLE);
#   * the cold read drops the page cache, then cats every regular file of
#     every squashfs/erofs mount, timing each mount and diffing
#     /proc/diskstats.

U=test
UIDS=$(id -u "$U" 2>/dev/null)
SETTLE=150
say() { echo "UCD $*"; }
mono() { awk '{printf "%.6f", $1}' /proc/uptime; }
memget() { awk -v k="$1:" '$1==k{print $2}' /proc/meminfo; }

# Only one probe per boot: the harness may retry the start command while an
# earlier attempt is still running (ssh session setup can take tens of
# seconds on a first boot), and two probes would fight over drop_caches.
# Silent on purpose: this process's stdout is the measurement file, and a
# second instance must not write anything into it.
mkdir /run/ucd-run.lock 2>/dev/null || exit 0

say probe_start mono="$(mono)" utc="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
say steal_start "$(awk '/^cpu /{print $9, $2+$3+$4+$5+$6+$7+$8+$9+$10+$11}' /proc/stat)"
say modeenv "$(tr '\n' ';' < /var/lib/snapd/modeenv 2>/dev/null)"
say kernel "$(uname -r)"
say cmdline "$(tr ' ' '_' < /proc/cmdline)"
for _i in 1 2 3; do
	say clock mono="$(mono)" epoch="$(date +%s.%N)"
	sleep 0.15
done

# ---- journal markers first (they are the authoritative ones) --------------
jmono() {   # jmono <grep-pattern> <journalctl args...>: monotonic + message
	local pat=$1
	shift
	journalctl -b --no-pager -o short-monotonic "$@" 2>/dev/null |
		sed -n 's/^\[ *\([0-9.]*\)\] \(.*\)/\1\t\2/p' |
		grep -m1 "$pat"
}
t_shell=$(journalctl -b --no-pager -o short-monotonic _COMM=gnome-shell \
	2>/dev/null |
	sed -n 's/^\[ *\([0-9.]*\)\].*GNOME Shell started.*/\1/p' | head -1)
t_user=$(jmono 'Reached target' --user-unit=graphical-session.target |
	cut -f1)
say journal gnome_shell_started "$t_shell"
say journal user_graphical_target "$t_user"
say journal gdm_session_opened \
	"$(jmono 'session opened' -u gdm)"

# ---- live session-ready poll (cross-check / fallback) ----------------------
# Skipped when the journal already has the shell record: polling then only
# adds latency and re-observes an event that already happened.  The poll does
# NOT ask the session bus: the UC base has no gdbus/dbus-send client
# (verified 2026-12-01), and the shell's readiness is already an exact
# journal record.
ready_live() {
	local sid t a
	[ -n "$UIDS" ] || return 1
	# the uid's *seat* session: a graphical session has two session records
	# (a seatless "manager" one and the real one), and the manager one has no
	# Type, so picking the first uid match always fails
	sid=$(loginctl list-sessions --no-legend 2>/dev/null |
		awk -v u="$UIDS" '$2==u && $4!="-"{print $1; exit}')
	[ -n "$sid" ] || return 1
	t=$(loginctl show-session "$sid" -p Type --value 2>/dev/null)
	a=$(loginctl show-session "$sid" -p Active --value 2>/dev/null)
	[ "$t" = wayland ] || return 1
	[ "$a" = yes ] || return 1
	pgrep -u "$UIDS" -x gnome-shell >/dev/null 2>&1 || return 1
	return 0
}

t_live=""
if [ -n "$t_shell" ]; then
	say ready_live mono=journal_already ticks=0
else
	say poll_start mono="$(mono)"
	i=0
	while [ "$i" -lt 300 ]; do
		i=$((i + 1))
		if ready_live; then
			t_live=$(mono)
			break
		fi
		sleep 0.2
	done
	say ready_live mono="${t_live:-none}" ticks="$i"
fi
stable=1
if [ -n "$t_live" ]; then
	for _k in 1 2 3 4 5 6 7 8 9 10; do
		ready_live || { stable=0; break; }
		sleep 0.2
	done
fi
say ready_stable value="$stable"

# ---- choose the settle base ------------------------------------------------
# The base is the *reported* session-ready marker, i.e. the journal record
# (later of the user manager's graphical-session.target and gnome-shell's
# "GNOME Shell started"), never the live poll: the poll fires ~5 s early and
# observes a different event (process up, shell not finished), so anchoring
# the 150 s memory sample to it shifted the sample by the poll's latency
# (C.1 review finding).  The live poll is kept only as the documented
# fallback for an image whose journal record is missing, and the source is
# recorded either way.
base=""
src=none
if [ -n "$t_shell" ]; then
	base=$t_shell
	src=journal
fi
if [ -n "$t_user" ] && { [ -z "$base" ] ||
	awk -v a="$t_user" -v b="$base" 'BEGIN{exit !(a>b)}'; }; then
	base=$t_user
	src=journal-user-target
fi
if [ -z "$base" ] && [ -n "$t_live" ]; then
	base=$t_live
	src=live-poll-fallback
fi
say settle base="${base:-none}" source="$src" target_s="$SETTLE"

mem150_delay=""
if [ -n "$base" ]; then
	target=$(awk -v t="$base" -v s="$SETTLE" 'BEGIN{printf "%.3f", t+s}')
	while :; do
		now=$(mono)
		awk -v n="$now" -v g="$target" 'BEGIN{exit !(n>=g)}' && break
		sleep 1
	done
	mem150_delay=$(awk -v n="$(mono)" -v t="$base" 'BEGIN{printf "%.3f", n-t}')
else
	sleep "$SETTLE"
fi
say mem150 sunreclaim_kb="$(memget SUnreclaim)" memavail_kb="$(memget MemAvailable)" \
	cached_kb="$(memget Cached)" slab_kb="$(memget Slab)" shmem_kb="$(memget Shmem)" \
	anon_kb="$(memget AnonPages)" mono="$(mono)" anchor="${base:-none}" \
	delay_s="${mem150_delay:-none}"

# ---- cold read of every mounted snap --------------------------------------
diskread() { awk 'NF>14{print $3, $4, $6}' /proc/diskstats; }
sync
echo 3 > /proc/sys/vm/drop_caches
sleep 1
diskread > /run/ucd-disk-before
tf=0
tb=0
t_all0=$(date +%s%N)
# One read per *blob*: the same snap image is mounted more than once on UC
# (the base as / and as /snap/<base>/<rev>; the kernel snap from the seed
# copy and through a loop device), so mounts are deduplicated by the file
# behind them (losetup BACK-FILE for loop devices, the source path otherwise).
declare -A seen
while read -r src mnt fstype _rest; do
	case "$fstype" in squashfs | erofs) ;; *) continue ;; esac
	if [ "${src#/dev/loop}" != "$src" ]; then
		id=$(losetup -n -O BACK-FILE "$src" 2>/dev/null)
		id=${id:-$src}
	else
		id=$src
	fi
	[ -n "${seen[$id]:-}" ] && continue
	seen[$id]=$mnt
	t0=$(date +%s%N)
	n=$(find "$mnt" -xdev -type f 2>/dev/null | wc -l)
	b=$(find "$mnt" -xdev -type f -printf '%s\n' 2>/dev/null |
		awk '{s+=$1} END{printf "%.0f", s}')
	find "$mnt" -xdev -type f -exec cat {} + >/dev/null 2>&1 </dev/null
	t1=$(date +%s%N)
	say coldread mount="$mnt" fstype="$fstype" blob="$id" files="$n" \
		bytes="$b" \
		wall_s="$(awk -v a="$t0" -v b="$t1" 'BEGIN{printf "%.3f", (b-a)/1e9}')"
	tf=$((tf + n))
	tb=$((tb + b))
done < <(awk '$3=="squashfs"||$3=="erofs"{print $1, $2, $3}' /proc/mounts)
t_all1=$(date +%s%N)
say coldread_total files="$tf" bytes="$tb" \
	wall_s="$(awk -v a="$t_all0" -v b="$t_all1" 'BEGIN{printf "%.3f", (b-a)/1e9}')"
diskread > /run/ucd-disk-after
awk 'NR==FNR{r[$1]=$2; s[$1]=$3; next}
	{dr=$2-r[$1]; ds=$3-s[$1];
	 if (dr!=0 || ds!=0) printf "UCD diskdelta dev=%s reads=%d sectors=%d\n", $1, dr, ds}' \
	/run/ucd-disk-before /run/ucd-disk-after
say mem_after_coldread cached_kb="$(memget Cached)" sunreclaim_kb="$(memget SUnreclaim)" \
	memavail_kb="$(memget MemAvailable)"

# ---- post-hoc evidence ----------------------------------------------------
say analyze_boot "$(systemd-analyze 2>/dev/null | tr '\n' '|')"
for u in snapd.seeded.service graphical.target multi-user.target \
	gdm.service systemd-user-sessions.service snapd.service; do
	say unit "$u" mono="$(systemctl show -p ActiveEnterTimestampMonotonic --value "$u" 2>/dev/null)" \
		result="$(systemctl show -p Result --value "$u" 2>/dev/null)" \
		active="$(systemctl show -p ActiveState --value "$u" 2>/dev/null)"
done
say analyze_critical "$(systemd-analyze critical-chain --no-pager graphical.target 2>/dev/null |
	tr '\n' '|')"
say analyze_blame "$(systemd-analyze blame --no-pager 2>/dev/null | head -12 | tr '\n' '|')"
say snaps_total "$(snap list 2>/dev/null | tail -n +2 | wc -l)"
say snaps_mounted "$(awk '$3=="squashfs"||$3=="erofs"{printf "%s=%s,", $2, $3}' /proc/mounts)"
say snaps_dir_mb "$(du -sm /var/lib/snapd/snaps 2>/dev/null | cut -f1)"
# C.2e: the seed's connection set and the assertion status of each snap.
# A locally built (unasserted) snap has no snap-id, so every connection a
# store snap declaration would have enabled (or that the gadget asks for by
# snap-id) is absent: this is the evidence for the "27 connections" item.
say snap_connections_count value="$(snap connections 2>/dev/null | tail -n +2 | wc -l)"
say snap_connections "$(snap connections 2>/dev/null | tail -n +2 |
	awk '{print $1":"$2"->"$4}' | sort | paste -sd, -)"
say snap_list "$(snap list --color=never 2>/dev/null | tail -n +2 |
	awk '{print $1"/"$2"/"$3"/"$5}' | paste -sd, -)"
say avc_denied value="$(journalctl -b --no-pager 2>/dev/null | grep -c 'apparmor="DENIED"')"
say snap_blob_bytes "$(find /var/lib/snapd/snaps -name '*.snap' -printf '%s\n' 2>/dev/null |
	awk '{s+=$1} END{printf "%.0f", s}')"
say seed_mounts "$(awk '$3=="vfat"{print $2}' /proc/mounts | paste -sd, -)"
# Seed-partition usage per boot (Amendment 3): the gadget declares
# ubuntu-seed as 7000M and the size budget is compared against what the seed
# set actually occupies, so df -B1 of every vfat mount is recorded - in run
# mode that includes /run/mnt/ubuntu-seed, /boot/efi and
# /var/lib/snapd/seed.
while read -r _src mnt fstype _rest; do
	[ "$fstype" = vfat ] || continue
	set -- $(df -B1 "$mnt" 2>/dev/null | tail -1)
	[ $# -ge 4 ] || continue
	say seed_df mount="$mnt" size_bytes="$2" used_bytes="$3" avail_bytes="$4"
done < /proc/mounts
say ip "$(ip -4 -o addr show scope global 2>/dev/null | awk '{print $2":"$4}' | paste -sd, -)"
# systemd prefixes failed units with a "●" glyph; strip it before taking the
# unit name (the glyph alone used to be recorded as the whole failed set).
say failed_units "$(systemctl list-units --failed --no-legend 2>/dev/null |
	sed 's/^[^[:alnum:]_]*//' | awk '{print $1}' | paste -sd, -)"
say seedsvc "$(journalctl -b --no-pager -o short-monotonic -u snapd.seeded 2>/dev/null | tail -4 | tr '\n' '|')"
# the journal markers are re-read here: the probe may have started before the
# session events happened, and these are the markers the report uses
say journal_final gnome_shell_started "$(journalctl -b --no-pager \
	-o short-monotonic _COMM=gnome-shell 2>/dev/null |
	sed -n 's/^\[ *\([0-9.]*\)\].*GNOME Shell started.*/\1/p' | head -1)"
say journal_final user_graphical_target "$(journalctl -b --no-pager \
	-o short-monotonic --user-unit=graphical-session.target 2>/dev/null |
	sed -n 's/^\[ *\([0-9.]*\)\].*Reached target.*/\1/p' | head -1)"
say journal_final gdm_session_opened "$(journalctl -b --no-pager \
	-o short-monotonic -u gdm 2>/dev/null |
	sed -n 's/^\[ *\([0-9.]*\)\].*session opened.*/\1/p' | head -1)"
say steal_end "$(awk '/^cpu /{print $9, $2+$3+$4+$5+$6+$7+$8+$9+$10+$11}' /proc/stat)"
say PROBE-DONE mono="$(mono)"
# Do NOT power off here.  The harness fetches the output file first and only
# then asks the guest to power off: the probe used to power off by itself, and
# when ssh session setup was slow (first-boot seeding, cold-read load) the
# harness never got to read /run/ucd/probe.out, which is tmpfs and dies with
# the guest.  The output is persisted under /var/log (ubuntu-data) so it can
# also be recovered from the overlay offline.
touch /run/ucd/probe.done
sync
