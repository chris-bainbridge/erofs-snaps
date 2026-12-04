#!/bin/bash
# convert-snap.sh <VARIANT> <src.snap> <out.snap> <workdir>
#
# Repack one .snap into the variant's container format and prove per-file
# metadata equality.  Amendment 4: the payload is *streamed* out of the
# squashfs image as a tar archive and straight into the new container, so no
# payload tree is ever written to disk:
#
#   sqfs2tar -r . src.snap | mkfs.erofs --tar=f out.snap /dev/stdin
#   sqfs2tar -r . src.snap | mksquashfs - out.snap -tar ...
#
# Equality is proven twice, both streaming:
#   A. tar-manifest.py over the sqfs2tar stream of the *source* (owner, mode,
#      uid/gid, mtime, rdev, symlink target, hardlink content, xattrs incl.
#      security.capability) - no extraction at all;
#   C. the produced image is extracted with the other implementation into
#      <workdir>/ext (a RAM scratch for real builds) and manifest.py'd.
#   diff A C must be empty (<out>.verify).  A is what the tar mode had to
#   preserve; C is what the image actually holds.
#
# Prints the build wall time in seconds on stdout.  Records next to the
# output: <out>.cmd (exact command), <out>.build.log, <out>.manifest (A),
# <out>.verify (empty diff == pass).
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
# shellcheck source=common.sh
source "${here}/common.sh"
# shellcheck source=variants.conf
source "${here}/variants.conf"

[[ $# -eq 4 ]] || { echo "usage: convert-snap.sh <VARIANT> <src.snap> <out.snap> <workdir>" >&2; exit 2; }
variant=$1 src=$2 out=$3 work=$4
variant_valid "${variant}" || die "unknown variant ${variant}"
[[ -f ${src} ]] || die "no such snap ${src}"

if [[ -z ${FAKEROOTKEY:-} ]]; then
	exec fakeroot -- "$0" "$@"
fi

mkdir -p "${work}"
rm -rf "${work:?}/ext"
rm -f "${out}"

if [[ ${V_FORMAT[$variant]} == shipped ]]; then
	# V0: the blob is the shipped one; only copy and fingerprint it.
	start=$(now_ns)
	cp -- "${src}" "${out}"
	end=$(now_ns)
	printf 'cp %q %q\n' "${src}" "${out}" >"${out}.cmd"
	: >"${out}.build.log"
	: >"${out}.manifest"
	: >"${out}.verify"
	elapsed "${start}" "${end}"
	exit 0
fi

workers=${C2_WORKERS:-4}

case ${V_FORMAT[$variant]} in
erofs)
	# shellcheck disable=SC2086
	cmd=("${MKFS_EROFS}" ${V_EROFS_REPRO} ${V_PARAMS[$variant]} --workers="${workers}" --tar=f "${out}" /dev/stdin)
	;;
squashfs)
	# shellcheck disable=SC2086
	cmd=(mksquashfs - "${out}" -tar -noappend -no-progress ${V_PARAMS[$variant]})
	;;
shipped-repack)
	# V0L: same compressor and block size as *this* blob ships with; the
	# level is not stored in a squashfs image, so the tool default is used
	# (BUILD-RECORD.md records the flags and the deviation).
	sqfs=$("${here}/sqfs-params.sh" "${src}")
	# shellcheck disable=SC2086
	cmd=(mksquashfs - "${out}" -tar -noappend -no-progress ${sqfs} ${V_SQFS_REPRO})
	echo "sqfs-params: ${sqfs} (${src})" >>"${out}.build.log"
	;;
*)
	die "variant ${variant} has unsupported format ${V_FORMAT[$variant]}"
	;;
esac

printf 'sqfs2tar -r . %q | %q' "${src}" "${cmd[0]}" >"${out}.cmd"
printf ' %q' "${cmd[@]:1}" >>"${out}.cmd"
echo >>"${out}.cmd"

start=$(now_ns)
sqfs2tar -r . "${src}" | "${cmd[@]}" >>"${out}.build.log" 2>&1 || {
	tail -20 "${out}.build.log" >&2
	die "${variant}: build failed for ${src}"
}
end=$(now_ns)

# A: streamed manifest of the source (metadata + content hashes).
sqfs2tar -r . "${src}" |
	python3 "${here}/tar-manifest.py" >"${out}.manifest" ||
	die "cannot stream a manifest of ${src}"

# C: extract the produced image with the other implementation and manifest it.
case ${V_FORMAT[$variant]} in
erofs) "${FSCK_EROFS}" --extract="${work}/ext" --path=/ --xattrs "${out}" >>"${out}.build.log" 2>&1 ;;
*) unsquashfs -q -d "${work}/ext" "${out}" >>"${out}.build.log" 2>&1 ;;
esac
python3 "${here}/manifest.py" "${work}/ext" >"${work}/ext.manifest"
if ! diff -u "${out}.manifest" "${work}/ext.manifest" >"${out}.verify"; then
	head -20 "${out}.verify" >&2
	die "${variant}: metadata mismatch for ${src}"
fi

rm -rf "${work:?}/ext" "${work}/ext.manifest"
elapsed "${start}" "${end}"

