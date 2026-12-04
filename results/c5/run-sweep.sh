#!/bin/bash
# run-sweep.sh -- resumable driver for the pre-registered C.5 boot sweep.
#
# Reads results/c5/plan.tsv (fixed seed, 5 blocks x 7 arms, one session per
# arm per block) and runs one session per file line:
#
#   one fresh qcow2 RAM overlay -> 1 first boot -> 2 later boots on it
#   (boot/run-boots.sh --first 1 --later 2 --replace-cap 4 --destroy)
#
# A scheduled boot that is invalid for a host-contention reason is replaced
# (up to 3 replacements = replace-cap 4 attempts).  Failed replacements and
# content failures are kept in the session's runs.csv; the slot is then
# recorded MISSING and is never retried, so the arm's N falls by one and the
# report says so.
#
# Resumability: a session whose STATUS says COMPLETE or MISSING is skipped.
# The CSV, logs and STATUS are committed after every session, so a crash
# loses at most the session in flight.
#
# Order is plan.tsv's order, i.e. the pre-registered seeded randomisation.
# One VM at a time.  MACs are verified free before each session.
set -uo pipefail

# Archive note: every path below is overridable so a re-run does not depend
# on the original machine-specific locations.  Defaults are the
# values the 2026-12 sweep used; behaviour is unchanged.
EROFS_SNAPS_WORK=${EROFS_SNAPS_WORK:-$HOME/erofs-snaps-work}
EROFS_SNAPS_RAM=${EROFS_SNAPS_RAM:-${TMPDIR:-/tmp}/erofs-snaps-ram}
repo=${C5_REPO:-$(cd "$(dirname "$0")/../.." && pwd)}
plan=${C5_PLAN:-$repo/results/c5/plan.tsv}
sessions=${C5_SESSIONS:-$repo/results/c5/sessions}
progress=${C5_PROGRESS:-$repo/results/c5/PROGRESS.txt}
paused=${C5_PAUSED:-$repo/results/c5/PAUSED-REPORT.txt}
ssh_key=${C5_SSH_KEY:-${EROFS_SSH_KEY:-}}
[[ -n $ssh_key ]] || { echo "set C5_SSH_KEY or EROFS_SSH_KEY to the private key the image authorises" >&2; exit 2; }
overlay_root=${C5_OVERLAY_ROOT:-$EROFS_SNAPS_RAM/c5-boots}
overlays=$overlay_root/overlays
master_root=${C5_MASTER_ROOT:-$EROFS_SNAPS_WORK/c3}
v0_master=${C5_V0_MASTER:-$EROFS_SNAPS_WORK/c1/V0-gobuild.img}
missing_streak=0
slot=0

mkdir -p "$sessions" "$repo/results/c5/logs" "$overlays"
log=${C5_LOG:-$repo/results/c5/logs/runner.log}
exec >>"$log" 2>&1
echo "=== runner start $(date -u +%Y-%m-%dT%H:%M:%SZ) pid $$ ==="

master_for() {
	case $1 in
	V0) echo "$v0_master" ;;
	*) echo "$master_root/$1/$1-master.img" ;;
	esac
}

mac_free() { # no qemu anywhere may use this MAC
	local mac=$1
	ps aux | grep -v grep | grep -q "mac=$mac" && return 1
	return 0
}

no_own_qemu() {
	ps aux | grep -v grep | grep -q "ucd-erofs-" && return 1
	return 0
}

commit_session() {
	local sid=$1 status=$2 detail=$3
	git -C "$repo" add results/c5 >/dev/null
	if git -C "$repo" diff --cached --quiet; then
		return 0
	fi
	{
		echo "c5: session $sid ($status)"
		echo
		echo "Pre-registered C.5 sweep, plan.tsv order.  One fresh RAM overlay,"
		echo "1 first boot + 2 later boots; validity per Amendment 3 co-tenant"
		echo "rule with replacement (cap 3 per slot)."
		echo
		echo "$detail"
	} | git -C "$repo" commit -q -F -
	echo "committed $sid"
}

run_session_once() { # out master arm mac portal
	local out=$1 master=$2 arm=$3 mac=$4 portal=$5
	# Amendment 3: the master's page cache is evicted before the session (the
	# harness repeats the drop before and after every boot).
	python3 "$repo/boot/cache-drop.py" "$master" 2>/dev/null || true
	"$repo/boot/run-boots.sh" \
		--variant "$arm" --master "$master" --out "$out" \
		--first 1 --later 2 --label C5 --mac "$mac" \
		--ssh-key "$ssh_key" --replace-cap 4 --destroy \
		--overlay-dir "$overlays/$(basename "$out")" --portal "$portal" \
		>>"$out/harness.log" 2>&1
}

# ---- main loop ------------------------------------------------------------
# The plan is read on fd 3: a child (ssh/qemu/probe) that inherits stdin would
# otherwise swallow the remaining plan lines (it did: the first run ended
# after one session with "runner done").
exec 3<"$plan"
while IFS=$'\t' read -r -u 3 block pos arm mac sid; do
	[[ $block == \#* || $block == block ]] && continue
	slot=$((slot + 1))
	out=$sessions/$sid
	if [[ -f $out/COMPLETE || -f $out/MISSING ]]; then
		echo "[$sid] already finished ($(cat "$out"/COMPLETE "$out"/MISSING 2>/dev/null | head -1)); skip"
		continue
	fi
	master=$(master_for "$arm")
	[[ -f $master ]] || { echo "[$sid] MISSING MASTER $master" >&2; exit 4; }
	# An interrupted session (no marker) is kept for evidence and rerun from
	# scratch: appending a second attempt to its runs.csv would corrupt it.
	if [[ -f $out/runs.csv ]]; then
		mv "$out" "$out.attempt-$(date -u +%Y%m%dT%H%M%SZ)"
		echo "[$sid] previous partial attempt kept as $(basename "$out".attempt-*)"
	fi
	if ! mac_free "$mac"; then
		echo "[$sid] MAC $mac is in use; refusing to start" >&2
		exit 4
	fi
	if ! no_own_qemu; then
		echo "[$sid] another ucd-erofs qemu is running; refusing" >&2
		exit 4
	fi
	portal=$((18471 + slot))
	mkdir -p "$out"
	# Pre-registered stop rule: do not start a session while a cotenant's
	# qemu is above 100% of a CPU (it would be invalid by the co-tenant rule
	# and burn a replacement).  Wait up to 2 h, then pause and report.
	if ! python3 "$repo/results/c5/host-quiet.py" --max-wait 7200 \
		>>"$repo/results/c5/logs/host-quiet.log" 2>&1; then
		{
			echo "PAUSED $(date -u +%Y-%m-%dT%H:%M:%SZ): host not quiet for 2 h"
			echo "before $sid; last state:"
			tail -5 "$repo/results/c5/logs/host-quiet.log"
		} >"$paused"
		echo "PAUSED: host contended for 2 h; see $paused" >&2
		exit 3
	fi
	echo "[$sid] $(date -u +%Y-%m-%dT%H:%M:%SZ) arm=$arm block=$block pos=$pos mac=$mac master=$master"
	run_session_once "$out" "$master" "$arm" "$mac" "$portal"
	rc=$?
	if [[ $rc != 0 ]]; then
		# A host-gate timeout or harness failure: keep the partial attempt and
		# retry this session once after the host is quiet again.
		echo "[$sid] run-boots exited $rc; keeping partial attempt and retrying" >&2
		mv "$out" "$out.attempt-$(date -u +%Y%m%dT%H%M%SZ)"
		if ! python3 "$repo/results/c5/host-quiet.py" --max-wait 7200 \
			>>"$repo/results/c5/logs/host-quiet.log" 2>&1; then
			{
				echo "PAUSED $(date -u +%Y-%m-%dT%H:%M:%SZ): host not quiet for 2 h"
				echo "before retrying $sid; last state:"
				tail -5 "$repo/results/c5/logs/host-quiet.log"
			} >"$paused"
			exit 3
		fi
		mkdir -p "$out"
		run_session_once "$out" "$master" "$arm" "$mac" "$portal"
		rc=$?
		if [[ $rc != 0 ]]; then
			echo "[$sid] run-boots failed twice (rc=$rc); stopping for inspection" >&2
			exit 5
		fi
	fi

	# Session verdict: the LAST attempt of each scheduled boot (first,
	# later-1, later-2) must be valid.  Missing rows are recorded, not retried.
	verdict=$(python3 - "$out" <<'PY'
import csv, json, os, sys
out = sys.argv[1]
rows = list(csv.DictReader(open(os.path.join(out, "runs.csv"))))
groups = {}
for r in rows:
    groups.setdefault((r["kind"], r["index"]), []).append(r)
lines, ok = [], True
for key in (("first", "1"), ("later", "1"), ("later", "2")):
    rs = groups.get(key, [])
    if not rs:
        lines.append("%s-%s: absent" % key)
        ok = False
        continue
    last = rs[-1]
    good = last["valid"] == "1"
    ok = ok and good
    lines.append("%s-%s: rows=%d last_valid=%s reasons=%s session=%.3f coldread=%.3f conns=%s" % (
        key[0], key[1], len(rs), last["valid"], last["valid_reasons"] or "-",
        float(last["session_ready_s"] or 0), float(last["coldread_wall_s"] or 0),
        last["conns"]))
print(("COMPLETE" if ok else "MISSING") + "|" + "; ".join(lines))
PY
)
	status=${verdict%%|*}
	detail=${verdict#*|}
	printf '%s\n' "$detail" >"$out/SUMMARY.txt"
	if [[ $status == COMPLETE ]]; then
		echo "complete $(date -u +%Y-%m-%dT%H:%M:%SZ)" >"$out/COMPLETE"
		missing_streak=0
	else
		echo "missing slot: $detail" >"$out/MISSING"
		missing_streak=$((missing_streak + 1))
	fi
	echo "[$sid] $status: $detail" | tee -a "$progress"
	commit_session "$sid" "$status" "$detail"
	# >2 h of contention-only failures: stop and report instead of burning
	# more replacements (pre-registered stop).
	if ((missing_streak >= 3)); then
		{
			echo "PAUSED $(date -u +%Y-%m-%dT%H:%M:%SZ): $missing_streak consecutive"
			echo "sessions ended with a missing slot.  Last: $sid"
			echo "$detail"
			echo
			echo "Check cotenant_max_pct in the session runs.csv / host-sampler.log."
			echo "Restart with $0 after the host is quiet; finished slots are skipped."
		} >"$paused"
		echo "PAUSED after $missing_streak missing slots; see $paused" >&2
		exit 3
	fi
done

echo "=== runner done $(date -u +%Y-%m-%dT%H:%M:%SZ) ==="
