#!/bin/bash
# time-mkfs.sh -- measure mkfs wall time for one payload in one variant.
#
# Amendment 2 asks for "mkfs wall time at 16 workers" per variant plus a
# 4-worker run for the reference payloads, i.e. the *mkfs* cost alone, not
# the unpack+verify cost.  Amendment 4 forbids unpacking a payload to disk,
# so the payload is materialised as a tar stream in a RAM scratch:
#
#   time-mkfs.sh prep <src.snap> <tar>
#   time-mkfs.sh run <variant> <src.snap> <tar> <workers>
#
# Prints one TSV line:
#   variant  blob  workers  mkfs_s  out_bytes  command
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
# shellcheck source=common.sh
source "${here}/common.sh"
# shellcheck source=variants.conf
source "${here}/variants.conf"

[[ $# -ge 3 ]] || { echo "usage: time-mkfs.sh {prep|run} ..." >&2; exit 2; }
# Re-exec inside one fakeroot session BEFORE any argument is dropped: the
# earlier order shifted $1 (the mode) away first, so the re-exec called
# itself with the wrong argument count and only the usage text came out.
if [[ -z ${FAKEROOTKEY:-} ]]; then
	exec fakeroot -- "$0" "$@"
fi
mode=$1
shift

case ${mode} in
prep)
	src=$1 tar=$2
	[[ -f ${src} ]] || die "no such snap ${src}"
	sqfs2tar -r . "${src}" >"${tar}"
	exit 0
	;;
run)
	[[ $# -eq 4 ]] || { echo "run needs <variant> <src> <tar> <workers>" >&2; exit 2; }
	variant=$1 src=$2 tar=$3 workers=$4
	variant_valid "${variant}" || die "unknown variant ${variant}"
	[[ -f ${tar} ]] || die "no tar ${tar} (run prep first)"
	outdir=${C2_OUT}/time
	mkdir -p "${outdir}"
	out=${outdir}/$(basename "${src}" .snap)-${variant}-w${workers}.snap
	rm -f "${out}"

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
		sqfs=$("${here}/sqfs-params.sh" "${src}")
		# shellcheck disable=SC2086
		cmd=(mksquashfs - "${out}" -tar -noappend -no-progress ${sqfs} ${V_SQFS_REPRO})
		;;
	*)
		die "variant ${variant} cannot be timed (format ${V_FORMAT[$variant]})"
		;;
	esac

	start=$(now_ns)
	"${cmd[@]}" <"${tar}" >/dev/null 2>&1 || die "${variant}: mkfs failed for ${src}"
	end=$(now_ns)
	printf '%s\t%s\t%s\t%s\t%s\t%s\n' "${variant}" "$(basename "${src}" .snap)" \
		"${workers}" "$(elapsed "${start}" "${end}")" \
		"$(stat -c %s "${out}")" "${cmd[*]}"
	rm -f "${out}"
	;;
*)
	echo "unknown mode ${mode}" >&2
	exit 2
	;;
esac
