#!/bin/bash
# build-arm.sh <IoT-xz|IoT-zstd>
#
# Build one C.7 IoT arm from the official ubuntu-core-26-amd64 seed blobs.
# Every squashfs seed blob (including pc-kernel and the pc gadget) is
# repacked with the arm's container settings; contents are unchanged and
# proven equal with the streaming manifest check from C.3
# (c2/convert-snap.sh's recipe).
#
#   IoT-xz    each blob with its shipped compression and block size
#             (all five ship xz/128K)                    = C.3 V0L recipe
#   IoT-zstd  squashfs zstd, 128K block                  = C.3 V1 recipe
#
# Everything is assembled in the caller's RAM scratch; the finished master is
# copied to NVMe once, sparse-preserving, at <= C2_COPY_RATE_MB MB/s.
set -euo pipefail
EROFS_SNAPS_WORK=${EROFS_SNAPS_WORK:-$HOME/erofs-snaps-work}
EROFS_SNAPS_RAM=${EROFS_SNAPS_RAM:-${TMPDIR:-/tmp}/erofs-snaps-ram}
here=$(cd "$(dirname "$0")" && pwd)
repo=$(cd "${here}/../.." && pwd)
# shellcheck source=../../c2/common.sh
source "${repo}/c2/common.sh"

arm=${1:-}
case ${arm} in
IoT-xz) params_from=shipped ;;
IoT-zstd) params_from=zstd ;;
*) echo "usage: $0 <IoT-xz|IoT-zstd>" >&2; exit 2 ;;
esac

seed=${C7_SEED:-$EROFS_SNAPS_RAM/c7/seed-official}
ram=${C7_RAM_ROOT:-$EROFS_SNAPS_RAM/c7}
out=${C7_OUT:-$EROFS_SNAPS_WORK/c7/${arm}}
model_dir=${C7_MODEL_DIR:-${here}/model}
account_key=${C2_MODEL_ACCOUNT_KEY:-${EROFS_ACCOUNT_KEY:?set EROFS_ACCOUNT_KEY}}
copy_rate=${C2_COPY_RATE_MB:-40}
export C2_TAR_TOOLS=${C7_TAR_TOOLS:-${ram}/tar-tools}
export C2_RAM_ROOT=${ram}

[[ -d ${seed}/snaps ]] || { echo "no seed blobs at ${seed}/snaps" >&2; exit 2; }
[[ -f ${model_dir}/model.model ]] || { echo "no signed model" >&2; exit 2; }
[[ -x ${C2_TAR_TOOLS}/usr/bin/sqfs2tar ]] || { echo "no sqfs2tar in ${C2_TAR_TOOLS}" >&2; exit 2; }

work=${ram}/work-${arm}
inputs=${work}/inputs
ui=${work}/ui
mkdir -p "${inputs}" "${ui}" "${out}"
rm -rf "${ui}" "${work}/ext"
mkdir -p "${ui}"
rm -f "${inputs}"/*.snap "${inputs}"/*.snap.*

# --- 1. repack every seed blob (streamed; no tree is written to disk) ------
repack_one() {
	local src=$1
	local dst=$2
	local sqfs
	local log="${inputs}/$(basename "$2").build.log"
	if [[ ${params_from} == shipped ]]; then
		sqfs=$("${repo}/c2/sqfs-params.sh" "${src}")
	else
		sqfs="-comp zstd -b 131072"
	fi
	printf 'sqfs2tar -r . %q | mksquashfs - %q -tar -noappend -no-progress %s %s\n' \
		"${src}" "${dst}" "${sqfs}" "${V_SQFS_REPRO:-}" >"${dst}.cmd"
	start=$(date +%s%N)
	sqfs2tar -r . "${src}" |
		mksquashfs - "${dst}" -tar -noappend -no-progress ${sqfs} \
			-mkfs-time 1700000000 >>"${log}" 2>&1 || {
			tail -20 "${log}" >&2
			echo "repack failed: ${src}" >&2
			exit 1
		}
	end=$(date +%s%N)
	# A: streamed manifest of the source; C: extract the result and manifest.
	sqfs2tar -r . "${src}" | python3 "${repo}/c2/tar-manifest.py" >"${dst}.manifest"
	unsquashfs -q -d "${work}/ext" "${dst}" >>"${log}" 2>&1
	python3 "${repo}/c2/manifest.py" "${work}/ext" >"${work}/ext.manifest"
	if ! diff -u "${dst}.manifest" "${work}/ext.manifest" >"${dst}.verify"; then
		head -40 "${dst}.verify" >&2
		echo "metadata mismatch: ${src}" >&2
		exit 1
	fi
	rm -rf "${work}/ext" "${work}/ext.manifest"
	echo "$(awk -v s="${start}" -v e="${end}" 'BEGIN{printf "%.2f",(e-s)/1e9}') $(basename "${dst}") ${sqfs}"
}

# The fakeroot session preserves tar-stored ownership in mksquashfs/unsquashfs;
# ubuntu-image itself runs outside it (see c2/build-erofs-image.sh).
if [[ -z ${FAKEROOTKEY:-} ]]; then
	export FAKEROOT_MODE=1
	exec fakeroot -- "$0" "$@"
fi

: >"${out}/repack-times.txt"
for src in "${seed}"/snaps/*.snap; do
	base=$(basename "${src}" .snap)
	# A snap file name carries name_revision; keep that in the output.
	if [[ -n ${C7_PC_KERNEL:-} && ${base} == pc-kernel_* ]]; then
		# The signed grub in install mode loop-mounts the kernel snap with
		# its own squashfs driver, which has no zstd support.  A zstd
		# kernel snap is unbootable ("error: unknown filesystem" in grub),
		# so pc-kernel is a constant across arms: the xz repack (the same
		# blob IoT-xz uses).  This is the C.5 V1/V0L bootloader constraint.
		cp -- "${C7_PC_KERNEL}" "${inputs}/${base}.snap"
		echo "0.00 ${base}.snap kept:${C7_PC_KERNEL}" | tee -a "${out}/repack-times.txt"
		continue
	fi
	repack_one "$src" "${inputs}/${base}.snap" | tee -a "${out}/repack-times.txt"
done

# --- 2. assemble the image with stock ubuntu-image -------------------------
# Everything is local and unasserted under one dangerous core26 model; the
# system-user assertion creates the harness user on first boot.
mapfile -t snaps < <(printf '%s\n' "${inputs}"/*.snap | sort)
snap_args=()
for f in "${snaps[@]}"; do snap_args+=(--snap "$f"); done
ui_before=$(ls -d ${TMPDIR:-/tmp}/ubuntu-image-* 2>/dev/null || true)
cd "${repo}"
env -u FAKEROOTKEY -u LD_PRELOAD \
	/snap/bin/ubuntu-image snap -v \
	--workdir "${ui}" \
	--output-dir "${ui}/out" \
	--assertion "${account_key}" \
	--assertion "${model_dir}/system-user.assert" \
	--validation=ignore --image-size 4G \
	"${snap_args[@]}" \
	"${model_dir}/model.model" >"${out}/build.log" 2>&1 || {
		tail -40 "${out}/build.log" >&2
		echo "ubuntu-image failed" >&2
		exit 1
	}
while read -r d; do
	[[ -n ${d} ]] || continue
	[[ " ${ui_before} " == *" ${d} "* ]] && continue
	rm -rf -- "${d}"
done < <(ls -d ${TMPDIR:-/tmp}/ubuntu-image-* 2>/dev/null || true)

img=${ui}/out/pc.img
[[ -f ${img} ]] || { echo "no pc.img produced" >&2; exit 1; }
alloc_before=$(stat -c %b "${img}")
fallocate -d "${img}"
alloc_after=$(stat -c %b "${img}")
echo "pc.img allocated blocks: ${alloc_before} -> ${alloc_after}" >>"${out}/build.log"

# --- 3. one sparse, throttled copy to NVMe --------------------------------
master=${out}/${arm}-master.img
if [[ -f ${master} && ${C7_FORCE:-0} != 1 ]]; then
	echo "${master} exists (set C7_FORCE=1 to rebuild)" >&2
	exit 1
fi
python3 "${C2_SPARSE_COPY}" --rate "${copy_rate}" "${img}" "${master}.new.$$"
mv -f "${master}.new.$$" "${master}"
(cd "${out}" && sha256sum "$(basename "${master}")" >"$(basename "${master}").sha256")
python3 "${repo}/boot/cache-drop.py" "${master}" "${img}" 2>/dev/null || true

# --- 4. record -------------------------------------------------------------
{
	echo "# ${arm} build record (C.7 IoT check)"
	echo
	echo "built:      $(date -u +%Y-%m-%dT%H:%M:%SZ)"
	echo "arm:        ${arm} ($([[ ${params_from} == shipped ]] && echo 'shipped compression/block per blob' || echo 'squashfs zstd 128K'))"
	echo "pc-kernel:  ${C7_PC_KERNEL:-repacked like the other blobs} (constant across arms: signed grub cannot read zstd)"
	echo "model:      dangerous core26, private brand"
	echo "            $(sha256sum "${model_dir}/model.model" | cut -d' ' -f1)  model.model"
	echo "system-user: $(sha256sum "${model_dir}/system-user.assert" | cut -d' ' -f1)  (test user, key-only SSH)"
	echo "master:     ${master}"
	echo "sha256:     $(cut -d' ' -f1 "${master}.sha256")"
	echo "size:       $(stat -c %s "${master}") B"
	echo "allocated:  $(stat -c %b "${master}") blocks x 512 B = $(( $(stat -c %b "${master}") * 512 )) B on NVMe"
	echo "ubuntu-image: $(/snap/bin/ubuntu-image snap --version 2>/dev/null || echo 3.10.10)"
	echo "mksquashfs: $(mksquashfs -version 2>&1 | head -1)"
	echo "sqfs2tar:   $(LD_LIBRARY_PATH="${C2_TAR_TOOLS}/usr/lib/x86_64-linux-gnu" "${C2_TAR_TOOLS}/usr/bin/sqfs2tar" --version 2>&1 | head -1)"
	echo
	echo "## blobs (source -> repacked)"
	echo "name  src_bytes  out_bytes  src_sha256  out_sha256  params"
	for src in "${seed}"/snaps/*.snap; do
		base=$(basename "${src}" .snap)
		dst=${inputs}/${base}.snap
		printf '%s\t%s\t%s\t%s\t%s\t%s\n' "${base}" \
			"$(stat -c %s "${src}")" "$(stat -c %s "${dst}")" \
			"$(sha256sum "${src}" | cut -d' ' -f1)" \
			"$(sha256sum "${dst}" | cut -d' ' -f1)" \
			"$(sed -n 's/.*mksquashfs //p' "${dst}.cmd")"
	done
	echo
	echo "## repack wall time per blob (s)"
	cat "${out}/repack-times.txt"
	echo
	echo "## manifest equality"
	for dst in "${inputs}"/*.snap; do
		if [[ -s ${dst}.verify ]]; then
			echo "FAIL $(basename "${dst}")"; cat "${dst}.verify"
		else
			echo "ok $(basename "${dst}")"
		fi
	done
} >"${out}/BUILD-RECORD.md"

echo "built ${master}"
