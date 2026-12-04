#!/bin/bash
# build-variant.sh <V0|V0r|V1|...|V5> [--jobs N] [--workers N]
#                                      [--no-convert] [--dry-run] [--force]
#
# Build one Amendment-2 variant the Ubuntu Core Desktop way: through the
# project's own wrapper, `cd "$EROFS_UCD_REPO" && ./go-build gnome`.
#
# What a variant is (2026-12-01 user direction)
# ---------------------------------------------
# A variant is the *go-build inputs* with the container format of the seed
# snaps changed.  Nothing else differs:
#
#   inputs        the V0 image's own 26 seed blobs (c2/extract-seed.sh) for
#                 the 23 snaps the model pulls from the store/CI, the snaps/
#                 cache files for the base and gadget (build.sh re-packs and
#                 customises those itself), the EROFS-aware snapd snap and
#                 the EROFS-capable pc-kernel;
#   base/gadget   build.sh's own extraction + mksquashfs step, redirected by
#                 the c2/bin/mksquashfs PATH shim to pack-tree.sh so only the
#                 container changes (build.sh is never patched);
#   everything    passed as local (unasserted) blobs via build.sh's snap-path
#   else          flags (--no-build-snaps --base-snap --gadget-snap
#                 --snapd-snap --snap ...), forwarded through go-build, which
#                 still supplies the model account key, the autologin test
#                 user, the SSH keys and the build dir.  Every variant - V0r
#                 included - therefore seeds exactly the same *set* of snaps
#                 with the same provenance: local, unasserted, revision x1.
#
#   V0    is the plain baseline: `./go-build gnome` with no passthrough flags
#         (the CI component snaps plus the store snaps the model resolves),
#         the stock snapd and the stock pc-kernel.  This script can rebuild
#         it (--force) but normally it already exists from C.2e.
#   V0L   is the Amendment-3 decision baseline: every seed blob repacked into
#         squashfs with the compression and block size that blob ships with
#         (c2/sqfs-params.sh detects both per blob), plus the same EROFS
#         snapd and EROFS-capable pc-kernel as the EROFS arms.  Being
#         repacked, the blobs match no store revision, so the seed is all
#         local and unasserted exactly like V1-V5: the connection sets are
#         therefore comparable (106), which is what V0/V0r cannot be.
#   V0r   is the fairness baseline: V0's *shipped* formats, but with the same
#         EROFS repacked snapd and EROFS-capable pc-kernel every EROFS
#         variant carries, and the same all-unasserted seed provenance.
#   V1-V5 the Amendment-2 arms (c2/variants.conf).
#
# pc-kernel is squashfs in every variant (signed grub loop-mounts it in
# install mode; see the "Bootloader constraint" note in the original
# investigation record).
#
# Output: $C2_OUT/<V>/<V>-master.img (V0: $EROFS_SNAPS_WORK/c1/
# V0-gobuild.img), BUILD-RECORD.md, seed-audit.tsv, per-blob conversion
# proofs.  The go-build output directory is $C2_OUT/<V>/build (NVMe).
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
# shellcheck source=common.sh
source "${here}/common.sh"
# shellcheck source=variants.conf
source "${here}/variants.conf"

usage() {
	cat >&2 <<EOF
usage: build-variant.sh <variant> [--jobs N] [--workers N] [--no-convert]
                        [--dry-run] [--force]
EOF
	exit 2
}
[[ $# -ge 1 ]] || usage
variant=$1; shift
variant_valid "${variant}" || die "unknown variant ${variant}"
jobs=${C2_JOBS:-3}
workers=${C2_WORKERS:-8}
do_convert=1
dry_run=0
force=0
while [[ $# -gt 0 ]]; do
	case $1 in
	--jobs) jobs=$2; shift 2 ;;
	--workers) workers=$2; shift 2 ;;
	--no-convert) do_convert=0; shift ;;
	--dry-run) dry_run=1; shift ;;
	--force) force=1; shift ;;
	*) usage ;;
	esac
done
export C2_WORKERS=${workers}
export C2_VARIANT=${variant}

go_build=${C2_GO_BUILD:-${C2_UCD_REPO}/go-build}
# The wrapper the non-V0 variants use.  go-build itself cannot assemble an
# EROFS seed: its ubuntu-image workdir shim hardcodes `exec
# /snap/bin/ubuntu-image` (the stock, EROFS-blind binary) after any PATH
# entry we add.  c2/build-erofs-image.sh is exactly go-build's argument set plus
# the patched ubuntu-image on PATH; see its header.
go_build_erofs=${here}/build-erofs-image.sh
snaps_cache=${C2_UCD_REPO}/snaps

shipped=0
[[ ${V_FORMAT[$variant]} == shipped ]] && shipped=1

if [[ ${variant} == V0 ]]; then
	outdir=${C2_V0_OUT:-$EROFS_SNAPS_WORK/c1}
	master=${C2_V0_GOBUILD_IMG:-${outdir}/V0-gobuild.img}
	build_dir=${outdir}/gobuild
else
	outdir=${C2_OUT}/${variant}
	master=${outdir}/${variant}-master.img
	# Amendment 4: everything the build creates - converted seed blobs, the
	# base/gadget unpack + re-pack trees, ubuntu-image's workdir and pc.img -
	# lives in one RAM scratch.  Only the finished sparse master is copied to
	# NVMe, once, throttled.  No unpacked tree is written to disk.
	ram=${C2_RAM_ROOT:-}
	[[ -n ${ram} ]] || die "C2_RAM_ROOT must point at a RAM-backed tmpfs scratch directory (Amendment 4)"
	[[ -d ${ram} ]] || die "C2_RAM_ROOT ${ram} does not exist"
	ram=$(cd "${ram}" && pwd)
	build_dir=${ram}/build
	export TMPDIR=${ram}/tmp
	mkdir -p "${build_dir}" "${TMPDIR}"
fi
mkdir -p "${outdir}"
if [[ ${force} == 0 && -f ${master} ]]; then
	die "${master} exists (use --force to rebuild)"
fi

# --- inputs -----------------------------------------------------------
if [[ ${variant} != V0 ]]; then
	[[ -f ${C2_SEED}/snaps/pc-kernel_3935.snap ]] ||
		SEED_MANIFEST=/dev/null C2_SEED="${C2_SEED}" "${here}/extract-seed.sh" ||
		die "cannot extract the V0 seed blobs (see c2/extract-seed.sh)"
	[[ -f ${C2_PC_KERNEL_SNAP} ]] || "${here}/rebuild-kernel-snap.sh"
	[[ -f ${C2_SNAPD_SNAP} ]] || die "no EROFS snapd snap ${C2_SNAPD_SNAP}"
fi
base_src=${snaps_cache}/core26-desktop-variant.snap
gadget_src=${snaps_cache}/pc-desktop.snap
[[ -f ${base_src} && -f ${gadget_src} ]] || die "snaps/ cache is incomplete (run ./build-snaps.sh)"
user_args=(--user "${EROFS_SNAPS_USER:-testuser}" --password "${EROFS_SNAPS_PASSWORD:?set EROFS_SNAPS_PASSWORD}" --autologin --root-password "${EROFS_SNAPS_ROOT_PASSWORD:?set EROFS_SNAPS_ROOT_PASSWORD}")

# V0L (Amendment 3): build.sh re-packs the customized base and gadget itself.
# Pack them with the compression and block size the *shipped* base/gadget
# blobs use (detected from the V0 seed image's own blobs), so V0L's container
# really is the shipped one.  Both are zstd/128K on this seed; a mismatch
# would mean the arm is not what it claims, so it is a hard error.
if [[ ${V_FORMAT[$variant]} == shipped-repack ]]; then
	base_sqfs=$("${here}/sqfs-params.sh" "${C2_SEED}"/systems/core26-desktop_*.snap)
	gadget_sqfs=$("${here}/sqfs-params.sh" "${C2_SEED}"/systems/pc-desktop_*.snap)
	[[ ${base_sqfs} == "${gadget_sqfs}" ]] ||
		die "base/gadget ship different squashfs parameters: '${base_sqfs}' vs '${gadget_sqfs}'"
	export C2_PACK_SQFS_PARAMS=${base_sqfs}
	echo "pack-tree parameters (base+gadget, as shipped): ${C2_PACK_SQFS_PARAMS}"
fi

# --- V0: the plain baseline ------------------------------------------
if [[ ${variant} == V0 ]]; then
	cmd=(env UCD_BUILD_DIR="${build_dir}" "${go_build}" gnome)
	# go-build supplies --desktop, the model account key, the dev SSH keys,
	# the autologin test account and the build
	# dir; nothing else is passed, so this is exactly the recorded C.2e
	# baseline command.
	if ((dry_run)); then
		printf 'dry run: %q ' "${cmd[@]}"; echo
		exit 0
	fi
	"${cmd[@]}" >"${outdir}/gobuild-run.log" 2>&1 ||
		{ tail -30 "${outdir}/gobuild-run.log" >&2; die "V0 go-build failed"; }
	cp --sparse=always "${build_dir}/pc.img" "${master}.new.$$"
	mv -f "${master}.new.$$" "${master}"
	(cd "${outdir}" && sha256sum "$(basename "${master}")" >"$(basename "${master}").sha256")
	echo "built ${master}"
	exit 0
fi

# --- V0r..V5: same inputs, variant container format -------------------
# Snaps the build supplies itself instead of copying a seed blob:
#   pc-kernel  the EROFS-capable rebuild (always squashfs)
#   snapd      the EROFS repack of the CI snapd snap
#   base, gadget  primed from the snaps/ cache and re-packed by build.sh
# Match on the snap-name prefix (a blob's file name carries its version).
is_supplied() {
	case $(basename "$1") in
	pc-kernel_* | core26-desktop_* | pc-desktop_* | snapd_* | snapd-*) return 0 ;;
	esac
	return 1
}

inputs=${ram}/inputs
workroot=${ram}/work
mkdir -p "${inputs}" "${workroot}"
# Stale blobs from an earlier build of the same variant must not linger: they
# were passed to ubuntu-image by the input glob and made it reject the seed
# ("local snap accountsservice is repeated in options", V4 2026-12-01).
# Every input is rebuilt from the seed blobs anyway.
if [[ ${do_convert} == 1 ]]; then
	rm -f "${inputs}"/*-"${variant}".snap "${inputs}"/*-"${variant}".snap.*
fi
declare -a convert_pairs=() all_pairs=()
for f in "${C2_SEED}"/snaps/*.snap "${C2_SEED}"/systems/*.snap; do
	is_supplied "${f}" && continue
	name=$(basename "${f}" .snap)
	convert_pairs+=("${f}|${inputs}/${name}-${variant}.snap")
done
convert_pairs+=("${C2_SNAPD_SNAP}|${inputs}/snapd-${variant}.snap")
all_pairs=("${convert_pairs[@]}")

if [[ ${do_convert} == 0 ]]; then
	declare -a stale=()
	for pair in "${convert_pairs[@]:-}"; do
		[[ -n ${pair:-} ]] || continue
		out=${pair##*|}
		[[ -f ${out} && ${out} -nt ${pair%%|*} ]] || stale+=("${pair}")
	done
	convert_pairs=("${stale[@]:-}")
fi

declare -a snap_args=()
snap_args+=(--snap "${C2_PC_KERNEL_SNAP}")

build_flags=(
	--no-build-snaps
	--base-snap "${base_src}"
	--gadget-snap "${gadget_src}"
	--snapd-snap "${inputs}/snapd-${variant}.snap"
	# build.sh (2026-12-01) now hard-fails when a local --snap input is
	# byte-identical to a store revision and it cannot rewrite the seed
	# entry, which is exactly the shipped-format V0r arm: its 23 "converted"
	# blobs are copies of the seed blobs, so ubuntu-image resolves 12-15 of
	# them to store revisions, writes them into the shared ::/snaps with
	# their declarations, and only the ones it also places in
	# systems/<label>/snaps can be rewritten (c2/unassert-seed.sh does that
	# below).  V0r is the product-faithful arm: store-identical blobs keep
	# their snap-ids and declarations, which is why it reports the same
	# connection count as V0.  EROFS variants never match a store digest,
	# so the flag is a no-op for them.
	--allow-store-asserted-snaps
)

if ((dry_run)); then
	echo "dry run: ${variant} (${V_FORMAT[$variant]} ${V_PARAMS[$variant]})"
	echo "go-build: ${go_build} gnome ${build_flags[*]} ${snap_args[*]}"
	echo "build dir: ${build_dir}"
	echo "convert (${#convert_pairs[@]}):"
	for pair in "${convert_pairs[@]:-}"; do
		[[ -n ${pair:-} ]] && echo "  ${pair%%|*} -> ${pair##*|}"
	done
	exit 0
fi

# --- 1. convert (or copy) every seed blob ----------------------------
if [[ ${#convert_pairs[@]} -gt 0 && -n ${convert_pairs[0]:-} ]]; then
	echo "converting ${#convert_pairs[@]} snaps to ${variant} (${jobs} jobs x ${workers} workers)"
	start=$(now_ns)
	# Pass the per-job parameters through the environment: splicing them
	# into the quoted bash -c text produced an unbalanced quote at the end
	# of the line (a syntax error introduced with the failed-conversion
	# check, found when V5 was first built after it: `bash -n` failed).
	export C2_CONVERT_WORKERS=$workers C2_CONVERT_VARIANT=$variant
	export C2_CONVERT_SCRIPT=$here/convert-snap.sh
	export C2_CONVERT_WORKROOT=$workroot/work
	printf '%s\0' "${convert_pairs[@]}" |
		xargs -0 -n1 -P "${jobs}" bash -c '
			pair=$1; src=${pair%%|*}; out=${pair##*|}
			sec=$(C2_WORKERS=$C2_CONVERT_WORKERS \
				"$C2_CONVERT_SCRIPT" "$C2_CONVERT_VARIANT" "$src" "$out" \
				"$C2_CONVERT_WORKROOT/$(basename "$out" .snap)") || exit 1
			echo "$sec $(basename "$out" .snap)"
		' _ >"${outdir}/convert-times.txt"
	end=$(now_ns)
	echo "conversion wall time: $(elapsed "${start}" "${end}") s"
	# Defence in depth: convert-snap.sh writes the streaming metadata diff to
	# <blob>.verify and exits non-zero on a mismatch, but a failure inside a
	# command substitution can be swallowed by the wrapping shell (it was, on
	# the V5 build of 2026-12-02: that image was assembled around a blob whose
	# tail-packed file was zero-filled).  Never assemble an image unless every
	# converted blob's diff is empty.
	if ((do_convert)); then
		bad=$(find "${inputs}" -maxdepth 1 -name "*-${variant}.snap.verify" -size +0 | head -5)
		[[ -z ${bad} ]] || die "conversion verification failed: ${bad}"
	fi
else
	echo "every converted blob is up to date"
fi

# The converted blob list only exists after step 1, so build the --snap
# argument list here, not up front.  Use the exact list this build produced
# (all_pairs), never a glob of the directory: a stale blob from an earlier
# build of this variant made ubuntu-image reject the seed as a duplicate.
for pair in "${all_pairs[@]:-}"; do
	[[ -n ${pair:-} ]] || continue
	f=${pair##*|}
	[[ -f ${f} ]] || die "missing converted blob ${f}"
	is_supplied "${f}" && continue
	snap_args+=(--snap "${f}")
done

# --- 2. build through go-build --------------------------------------
# EROFS variants need: the EROFS-capable ubuntu-image (c2/bin, snapd
# replace), erofs-utils on PATH for image.Prepare, and the mksquashfs shim
# that redirects build.sh's base/gadget packs to pack-tree.sh.  Shipped
# variants need only the shim (which passes mksquashfs through untouched).
path_prefix=${here}/bin:${C2_EROFS_TOOLS}/bin:${C2_EROFS_TOOLS}/sbin

# ubuntu-image drops its unpack workdir under TMPDIR and does not remove
# it; note what exists now so only our own new one is deleted afterwards.
ui_before=$(ls -d ${TMPDIR:-/tmp}/ubuntu-image-* 2>/dev/null || true)

build_start=$(now_ns)
(
	cd "${C2_UCD_REPO}" || die "no ubuntu-core-desktop tree"
	env PATH="${path_prefix}:${PATH}" \
		C2_VARIANT="${variant}" \
		C2_WORKERS="${workers}" \
		C2_REAL_MKSQUASHFS=/usr/bin/mksquashfs \
		UCD_BUILD_DIR="${build_dir}" \
		"${go_build_erofs}" "${build_flags[@]}" "${snap_args[@]}"
) >"${outdir}/build.log" 2>&1 || {
	tail -30 "${outdir}/build.log" >&2
	die "${variant}: go-build failed"
}
build_end=$(now_ns)
build_s=$(elapsed "${build_start}" "${build_end}")
while read -r d; do
	[[ -n ${d} ]] || continue
	[[ " ${ui_before} " == *" ${d} "* ]] && continue
	rm -rf -- "${d}"
done < <(ls -d ${TMPDIR:-/tmp}/ubuntu-image-* 2>/dev/null || true)

# The seed must hold local (unasserted) snaps: ubuntu-image resolves a
# locally passed --snap against the store when the bytes match a published
# revision, and a store-resolved accountsservice is refused at install time
# by the base declaration's "polkit: allow-installation: false".  Its
# assertions database is dropped too, so that a shipped-format arm and an
# EROFS arm seed the same *unasserted* snap set: without that, the shipped
# arm's store blobs keep their snap-ids (and the plugs and gadget endpoints
# that come with them) while a repacked blob never can, and the two arms
# differ by 27 connections for a reason that has nothing to do with the
# container format.
"${here}/unassert-seed.sh" "${build_dir}/pc.img"

# ubuntu-image and the unassert rewrite materialise zero-filled partition
# space as real blocks in the RAM image: the 2026-12-01 V4 build charged
# 7.34 GB in the tmpfs for a 2.2 GB payload.  Collapsing those zero extents
# to holes is a pure RAM operation and keeps the single NVMe copy at the
# payload size (Amendment 4: the master write is ~2 GB, not 7 GB).
alloc_before=$(stat -c %b "${build_dir}/pc.img")
fallocate -d "${build_dir}/pc.img" ||
	die "cannot collapse the zero extents of ${build_dir}/pc.img"
alloc_after=$(stat -c %b "${build_dir}/pc.img")
echo "pc.img allocated blocks: ${alloc_before} -> ${alloc_after} (512 B units)"

# Amendment 4: the image was assembled in RAM; write it to NVMe exactly
# once, sparse-preserving and capped at C2_COPY_RATE_MB (40 MB/s).  An
# interrupted copy leaves <master>.new.$$, never a plausible truncated
# master (rename only after a complete copy + fsync).
python3 "${C2_SPARSE_COPY}" --rate "${C2_COPY_RATE_MB}" \
	"${build_dir}/pc.img" "${master}.new.$$" ||
	die "copying ${build_dir}/pc.img to ${master} failed"
mv -f "${master}.new.$$" "${master}"
(cd "${outdir}" && sha256sum "$(basename "${master}")" >"$(basename "${master}").sha256")
# The image build leaves ~20 GB of its own page cache in this task's 24 GiB
# memory cgroup (the C.2e throttling incident); drop it before the next
# variant starts so concurrent builds and the measured boots begin clean.
python3 "${SNAP_EROFS_DIR}/boot/cache-drop.py" "${master}" "${build_dir}/pc.img" \
	2>>"${outdir}/cache-drop.log" || true

# --- 3. record -------------------------------------------------------
{
	echo "# ${variant} build record"
	echo
	echo "built:     $(date -u +%Y-%m-%dT%H:%M:%SZ)"
	echo "variant:   ${variant} (${V_FORMAT[$variant]} ${V_PARAMS[$variant]})"
	echo "master:    ${master}"
	echo "sha256:    $(cut -d' ' -f1 "${master}.sha256")"
	echo "size:      $(stat -c %s "${master}") B"
	echo "allocated: $(stat -c %b "${master}") blocks x 512 B = $(( $(stat -c %b "${master}") * 512 )) B on NVMe (the bytes this build wrote)"
	echo "scratch:   ${ram} (RAM scratch: converted blobs, build trees, ubuntu-image"
	echo "           workdir and pc.img; master copied out once, sparse-preserving,"
	echo "           at C2_COPY_RATE_MB=${C2_COPY_RATE_MB} MB/s - Amendment 4)"
	echo
	echo "## build path (UC Desktop go-build)"
	echo
	echo "wrapper:   ${go_build_erofs} (go-build's exact build.sh argument set)"
	echo "           go-build itself cannot assemble an EROFS seed: its"
	echo "           ubuntu-image workdir shim ends in exec /snap/bin/ubuntu-image,"
	echo "           the stock EROFS-blind binary.  See c2/build-erofs-image.sh."
	echo "command:   PATH=${path_prefix}:\$PATH C2_VARIANT=${variant} \\"
	echo "           UCD_BUILD_DIR=${build_dir} \\"
	echo "           ./c2/build-erofs-image.sh ${build_flags[*]} ${snap_args[*]}"
	echo "tree:      ${C2_UCD_REPO} $(git -C "${C2_UCD_REPO}" rev-parse HEAD)"
	echo "snaps/ cache: same files V0 used (see c2/V0-gobuild-provenance.txt)"
	echo "build.sh wall time (go-build + ubuntu-image): ${build_s} s"
	echo
	echo "## seed snap sources"
	echo
	echo "base:      ${base_src} (build.sh re-packs it; container: ${V_FORMAT[$variant]})"
	echo "gadget:    ${gadget_src} (build.sh re-packs it; container: ${V_FORMAT[$variant]})"
	echo "snapd:     $(basename "${inputs}/snapd-${variant}.snap") $(sha256sum "${inputs}/snapd-${variant}.snap" | cut -d' ' -f1)"
	echo "pc-kernel: $(sha256sum "${C2_PC_KERNEL_SNAP}" | cut -d' ' -f1) ($(stat -c %s "${C2_PC_KERNEL_SNAP}") B, squashfs, EROFS initramfs)"
	echo "snapd Go binaries:"
	[[ -f ${C2_SNAPD_PROVENANCE:-/nonexistent} ]] &&
		sed 's/^/           /' "${C2_SNAPD_PROVENANCE}" ||
		echo "           (no PROVENANCE next to the binaries)"
	echo "snapd tree: $(git -C "${C2_SNAPD_REPO}" rev-parse HEAD) ($(git -C "${C2_SNAPD_REPO}" rev-parse --abbrev-ref HEAD))"
	echo "ubuntu-image: ${here}/bin/ubuntu-image $(sha256sum "${here}/bin/ubuntu-image" | cut -d' ' -f1)"
	sed 's/^/           /' "${here}/bin/ubuntu-image.provenance" 2>/dev/null
	echo "mkfs:      $("${MKFS_EROFS}" --version 2>&1 | head -1)"
	echo "erofs-utils: ${C2_EROFS_COMMIT} (tarball ${C2_EROFS_TARBALL_SHA256})"
	echo
	echo "## conversions"
	echo
	if [[ -f ${outdir}/convert-times.txt ]]; then
		echo "job_seconds snap"
		sort -k2 "${outdir}/convert-times.txt"
		echo
		echo "conversion total: $(awk '{s+=$1} END {printf "%.1f", s}' "${outdir}/convert-times.txt") s of CPU-parallel work"
	else
		echo "none (blobs copied unchanged: ${V_FORMAT[$variant]})"
	fi
	if [[ ${V_FORMAT[$variant]} == shipped-repack ]]; then
		echo
		echo "## squashfs parameters used per blob (V0L: as shipped)"
		echo
		for f in "${inputs}"/*-"${variant}".snap; do
			[[ -f ${f}.cmd ]] || continue
			printf '%-34s %s\n' "$(basename "${f}" .snap)" \
				"$(sed -n 's/.*mksquashfs.*/&/p' "${f}.cmd")"
		done
		echo "base/gadget: ${C2_PACK_SQFS_PARAMS} (build.sh re-packs those two)"
		echo "note: a squashfs image does not record its compressor level, so"
		echo "      each blob is repacked at the tool default for its"
		echo "      compressor (-mkfs-time is fixed, so rebuilds are identical)."
	fi
} >"${outdir}/BUILD-RECORD.md"

# --- 4. seed audit ---------------------------------------------------
"${here}/verify-seed.sh" "${master}" "${inputs}" "${build_dir}" "$(dirname "${C2_PC_KERNEL_SNAP}")" \
	>"${outdir}/seed-audit.tsv" 2>"${outdir}/seed-audit.log" ||
	die "${variant}: seed audit failed, see ${outdir}/seed-audit.log"

echo "built ${master}"
