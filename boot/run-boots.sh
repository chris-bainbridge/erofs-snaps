#!/bin/bash
# run-boots.sh -- unattended measured boots of an Ubuntu Core Desktop image.
#
# One CSV row per boot, one timestamped serial log per boot, fresh qcow2
# overlay per first boot, the same overlay re-booted for "later" boots.
#
# Protocol knobs (see boot/README.md):
#   * 4 vCPU / 8 GiB, qemu threads confined to $CPUSET, vCPUs pinned 1:1;
#   * OS disk: qcow2 overlay in a RAM scratch, cache=unsafe (Amendment 4a,
#     the host rule for disposable RAM overlays), backing file =
#     the variant master (raw, read-only on NVMe);
#   * host contention guard: bench/host-gate.py (load1 < 16, busy < 0.50,
#     other qemu < 100%) must say "ok" before every boot; the sampler log is
#     kept next to the CSV and load1/cotenant values are recorded per run;
#   * serial console capture with host-relative timestamps
#     (boot/<tag>-serial.log), guest probe output parsed into the CSV.
#
# usage: run-boots.sh --master IMG [options]
#   --variant V0         variant label (default V0)
#   --out DIR            results directory (default results/step8/pilot)
#   --first N            number of fresh-overlay first boots (default 2)
#   --later M            number of later boots, round-robin over the first
#                        overlays (default 3)
#   --label NAME         label recorded in the CSV (default "PILOT")
#   --mac MAC            VM MAC (default 52:54:00:5a:00:11; must be free)
#   --cpuset LIST        host cores for qemu+vCPU pinning (default 6,11,14,26)
#   --ssh-port PORT      hostfwd for ssh (default 2299)
#   --ssh-key FILE        root ssh private key (default: the harness key the
#                        C.1 image baked in; go-build images need
#                        $EROFS_SSH_KEY)
#   --timeout-ssh N       seconds to wait for run-mode root ssh (default 600;
#                        a heavily contended host can take much longer)
#   --replace-cap N      attempts per scheduled boot when a run is invalid
#                        for a host-contention reason (default 3)
#   --portal PORT        host-gate.py port (default 18471)
#   --skip-gate          do not wait for the contention gate (NOT for data)
#   --destroy            delete the overlays when the session ends
#   --overlay-dir DIR    where the qcow2 overlays live (Amendment 4: a RAM
#                        scratch, e.g. a tmpfs; default $out/overlays)
set -euo pipefail

here=$(cd "$(dirname "$0")" && pwd)
repo=$(cd "$here/.." && pwd)

variant=V0
master=""
out=""
n_first=2
n_later=3
label=PILOT
mac=52:54:00:5a:00:11
cpuset=6,11,14,26
ssh_port=2299
portal=18471
# --ssh-key: private key whose public half the image authorises for root ssh.
# The default in boot/bootrun.py is the harness key baked by the C.1 build;
# an image built by the project's own go-build authorises dev/authorized_keys
# instead, so such images need the matching key passed here.
ssh_key=""
timeout_ssh=600
# Amendment 3: invalid (contended) boots are kept and replaced, up to this
# many attempts per scheduled boot.
replace_cap=3

skip_gate=0
destroy=0

while [[ $# -gt 0 ]]; do
	case $1 in
	--variant) variant=$2; shift 2 ;;
	--master) master=$2; shift 2 ;;
	--out) out=$2; shift 2 ;;
	--first) n_first=$2; shift 2 ;;
	--later) n_later=$2; shift 2 ;;
	--label) label=$2; shift 2 ;;
	--mac) mac=$2; shift 2 ;;
	--cpuset) cpuset=$2; shift 2 ;;
	--ssh-port) ssh_port=$2; shift 2 ;;
	--ssh-key) ssh_key=$2; shift 2 ;;
	--timeout-ssh) timeout_ssh=$2; shift 2 ;;
	--replace-cap) replace_cap=$2; shift 2 ;;
	--portal) portal=$2; shift 2 ;;
	--skip-gate) skip_gate=1; shift ;;
	--destroy) destroy=1; shift ;;
	--overlay-dir) overlay_dir=$2; shift 2 ;;
	-h | --help)
		awk 'NR > 1 { if ($0 ~ /^set -euo/) exit; print }' "$0"
		exit 0
		;;
	*)
		echo "unknown argument: $1" >&2
		exit 2
		;;
	esac
done

[[ -n $master ]] || { echo "--master is required" >&2; exit 2; }
[[ -f $master ]] || { echo "no master image $master" >&2; exit 2; }
out=${out:-$repo/results/step8/pilot}
# Amendment 4: qcow2 overlays are writable churn, so they live in a RAM
# scratch by default when the caller passes one (--overlay-dir), never on NVMe.
overlay_dir=${overlay_dir:-$out/overlays}
mkdir -p "$out/logs" "$overlay_dir"
csv=$out/runs.csv
if [[ ! -s $csv ]]; then
	cat >"$csv" <<'EOF'
variant,kind,index,label,valid,started_utc,duration_s,ssh_ready_s,probe_start_s,seeded_s,graphical_target_s,session_ready_s,session_ready_source,ready_live_s,gnome_shell_s,user_graphical_target_s,coldread_wall_s,coldread_files,coldread_bytes,coldread_sectors,sunreclaim_kb,memavail_kb,cached_kb,cached_after_coldread_kb,image_sha256,mac,ip,qemu_cmdline_file,host_load1_before,host_load1_max,cotenant_max_pct,steal_frac,errors,notes,conns,avcs,failed_units,mounts_squashfs,mounts_erofs,valid_reasons,cotenant_samples_over,coldread_sectors_alldev,coldread_disk_dev,mem150_anchor_s,mem150_delay_s,mem150_anchor_source,probe_start_after_marker_s,marker_seen_s,probe_wait_source,cgroup_anon_start_bytes,cgroup_memory_current_bytes,cgroup_memory_high_bytes,cotenant_samples,seed_used_bytes,seed_size_bytes,seed_avail_bytes
EOF
fi

image_sha=$(sha256sum "$master" | cut -d' ' -f1)
echo "$image_sha  $master" >"$out/image.sha256"
{
	echo "variant: $variant"
	echo "master: $master"
	echo "master_sha256: $image_sha"
	echo "label: $label"
	echo "mac: $mac"
	echo "cpuset: $cpuset"
	echo "first: $n_first later: $n_later"
	echo "tree: $(git -C "$repo" rev-parse HEAD 2>/dev/null || echo unknown)"
	echo "started_utc: $(date -u +%Y-%m-%dT%H:%M:%SZ)"
	uname -r
} >"$out/manifest.txt"

# ---- host contention sampler/gate -----------------------------------------
gate_log=$out/host-gate.log
sampler_log=$out/host-sampler.log
python3 "$repo/bench/host-gate.py" \
	--log "$sampler_log" --port "$portal" \
	--our-mac "$mac" --our-name "ucd-erofs-$variant-" \
	--bind 127.0.0.1 --max-load 16 --max-busy 0.50 \
	>"$gate_log" 2>&1 &
gate_pid=$!
cleanup() {
	kill "$gate_pid" 2>/dev/null || true
	if [[ $destroy == 1 ]]; then rm -rf "$overlay_dir"; fi
}
trap cleanup EXIT
for _ in $(seq 1 50); do
	curl -sf "http://127.0.0.1:$portal/health" >/dev/null && break
	sleep 0.2
done
if ! curl -sf "http://127.0.0.1:$portal/health" >/dev/null; then
	echo "host-gate is not answering on 127.0.0.1:$portal:" >&2
	cat "$gate_log" >&2
	exit 1
fi

wait_gate() {
	local deadline=$((SECONDS + 3600))
	while ((SECONDS < deadline)); do
		local body
		body=$(curl -sf "http://127.0.0.1:$portal/gate" || echo '{}')
		if printf '%s' "$body" | grep -q '"ok": *true'; then
			return 0
		fi
		sleep 5
	done
	echo "gate never opened within 60 min" >&2
	return 1
}

boot_one() {
	local kind=$1 idx=$2 overlay=$3 attempt=${4:-1} tag
	tag="$variant-$kind-$idx"
	[[ $attempt -gt 1 ]] && tag="$tag-r$attempt"
	local dir=$out/logs/$tag
	# The per-boot directory must exist before ANY redirect below: bootrun.log
	# (and the stub boot.json) are created here, and a missing directory used
	# to abort the whole batch under `set -e` (C.2e killed the V4 session).
	mkdir -p "$dir"
	# Placeholder JSON first, so an interrupted/killed bootrun still leaves a
	# row behind for mkrow.py (it used to be written only after bootrun).
	printf '{"variant": "%s", "kind": "%s", "index": %s, "ok": false, "mac": "%s", "error": "bootrun did not finish", "warnings": ["stub-boot-json"]}\n' \
		"$variant" "$kind" "$idx" "$mac" >"$dir/boot.json"
	if [[ $skip_gate == 0 ]]; then
		wait_gate
	fi
	# Evict our own page cache for the images before sampling memory.current:
	# 21.5 GB images otherwise leave this cgroup at memory.high before qemu
	# even starts (see boot/cache-drop.py and c2/STATUS.md C.2f).  Amendment 3
	# requires the same pre-staged state before *every* boot, so the drop is
	# recorded per boot and repeated after the boot as well.
	drop_pre=$(python3 "$here/cache-drop.py" "$master" ${overlay:+"$overlay"} 2>&1 >/dev/null | tr '\n' ' ')
	# host metadata before the boot, including this task's cgroup memory
	# (memory.current, memory.stat anon/file/shmem/slab, memory.high)
	python3 "$here/rules.py" init --meta "$dir/hostmeta.json" \
		--master "$master" --drop "$drop_pre"
	local t_start=$SECONDS
	"$here/bootrun.py" \
		--master "$master" --overlay "$overlay" \
		--variant "$variant" --kind "$kind" --index "$idx" \
		--outdir "$dir" --json "$dir/boot.json" \
		--mac "$mac" --cpuset "$cpuset" --ssh-port "$ssh_port" \
		${ssh_key:+--ssh-key "$ssh_key"} \
		--timeout-ssh "$timeout_ssh" \
		>>"$dir/bootrun.log" 2>&1 || true

	if [[ ! -s $dir/boot.json ]]; then
		printf '{"variant": "%s", "kind": "%s", "index": %s, "ok": false, "error": "bootrun produced no JSON", "mac": "%s"}\n' \
			"$variant" "$kind" "$idx" "$mac" >"$dir/boot.json"
	fi
	# Post-boot drop: the boot just read the master through the host page
	# cache, so leave the same pre-staged state for the next boot.  Recorded
	# next to the pre-boot drop.
	drop_post=$(python3 "$here/cache-drop.py" "$master" ${overlay:+"$overlay"} 2>&1 >/dev/null | tr '\n' ' ')
	python3 - "$dir/hostmeta.json" "$drop_post" <<'PY'
import json, sys
meta, drop_post = sys.argv[1:3]
d = json.load(open(meta))
d["cache_drop_post"] = drop_post.strip()
json.dump(d, open(meta, "w"), indent=1, sort_keys=True)
PY
	# Annotate hostmeta with the host samples that overlap this boot (max
	# load1, max/over-count of the co-tenant qemu CPU) and judge validity:
	# boot/rules.py, the same functions the unit tests pin (Amendment 3).
	python3 "$here/rules.py" hostmeta --sampler "$sampler_log" \
		--boot "$dir/boot.json" --meta "$dir/hostmeta.json"
	python3 "$here/rules.py" judge "$dir/boot.json" "$dir/hostmeta.json" \
		"$sampler_log" >"$dir/validity.json"
	BOOT_VALID=$(python3 -c 'import json,sys;print(1 if json.load(open(sys.argv[1]))["valid"] else 0)' \
		"$dir/validity.json")
	BOOT_REASONS=$(python3 -c 'import json,sys;d=json.load(open(sys.argv[1]));print(";".join(d["reasons"]))' \
		"$dir/validity.json")
	UCD_SAMPLER=$sampler_log LABEL=$label python3 "$here/mkrow.py" \
		"$dir/boot.json" "$dir/hostmeta.json" \
		"$dir/$tag-qemu-cmdline.txt" "$image_sha" >>"$csv"
	echo "[$tag] $((SECONDS - t_start))s valid=$BOOT_VALID ${BOOT_REASONS:+($BOOT_REASONS)}: $(tail -1 "$csv" | cut -c1-160)"
}

# One scheduled boot, with replacement.  Amendment 3: a boot whose window
# contained a cotenant's qemu above 100% CPU (Step 3e rule) or that
# started with this task's cgroup already over its anonymous-memory gate is
# INVALID; its row is kept and the boot is re-run, up to --replace-cap
# attempts, each of which waits for a clean gate first.  A non-contention
# failure (no session, probe timeout) is a result, not an artefact, and is
# never replaced.
schedule_boot() {
	local kind=$1 idx=$2 overlay=$3 attempt
	for attempt in $(seq 1 "$replace_cap"); do
		# a re-scheduled first boot must start from a never-booted image
		if [[ $attempt -gt 1 && $kind == first ]]; then rm -f "$overlay"; fi
		boot_one "$kind" "$idx" "$overlay" "$attempt"
		[[ $BOOT_VALID == 1 ]] && return 0
		case $BOOT_REASONS in
		*cotenant* | *cgroup-* | *no-host-samples*)
			echo "[$variant-$kind-$idx] invalid ($BOOT_REASONS): row kept, waiting for a clean gate before replacement attempt $((attempt + 1))/$replace_cap" >&2
			;;
		*) return 0 ;;
		esac
	done
	echo "[$variant-$kind-$idx] still invalid after $replace_cap attempts (kept in the CSV)" >&2
	return 0
}

# ---- plan ------------------------------------------------------------------
echo "variant $variant: $n_first first boots, then $n_later later boots (replace_cap $replace_cap)"
for i in $(seq 1 "$n_first"); do
	ov=$overlay_dir/$variant-first-$i.qcow2
	rm -f "$ov"
	schedule_boot first "$i" "$ov"
done
for j in $(seq 1 "$n_later"); do
	src=$(((j - 1) % n_first + 1))
	schedule_boot later "$j" "$overlay_dir/$variant-first-$src.qcow2"
done

echo "CSV: $csv"
column -s, -t <"$csv" | cut -c1-200
