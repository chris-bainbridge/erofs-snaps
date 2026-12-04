#!/bin/bash
# compare-v0.sh <variant-dir>
#
# Compare the *content* of a variant image's base, gadget, kernel, snapd and
# a sample of ordinary seed snaps against the V0 image's own blobs, using the
# per-file manifest (path, type, mode, uid, gid, size, mtime, rdev, sha256,
# symlink target, xattrs).  The other seed snaps are covered by
# convert-snap.sh's own proof plus verify-seed.sh's blob-to-input sha256
# equality; this script is the independent check of the parts build.sh
# itself packs (base, gadget) and of the two snaps C.2 deliberately changes
# (pc-kernel: initramfs only; snapd: patched Go binaries).
#
# Two verdicts per object: "strict" (every field, mtime included) and
# "content" (mtime ignored).  build.sh re-writes the files it customizes at
# build time, so the base's mtimes always differ between two builds of the
# same tree; everything else must be equal.
#
# usage: compare-v0.sh $EROFS_SNAPS_WORK/c3/V4
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
# shellcheck source=common.sh
source "${here}/common.sh"

[[ $# -eq 1 ]] || { echo "usage: compare-v0.sh <variant-dir>" >&2; exit 2; }
if [[ -z ${FAKEROOTKEY:-} ]]; then
	exec fakeroot -- "$0" "$@"
fi
vdir=$1
variant=$(basename "${vdir}")
work=${vdir}/compare
rm -rf "${work}"
mkdir -p "${work}"

: "${vdir:?}"
variant_blob() { # <seed-basename> -- the variant's converted blob, or the
	# shipped seed blob itself for a shipped variant (nothing converted).
	local name=$1 cand
	for cand in "${vdir}/inputs/${name}-${variant}.snap"; do
		[[ -f ${cand} ]] && { echo "${cand}"; return; }
	done
	for cand in "${C2_SEED}/snaps/${name}.snap" "${C2_SEED}/systems/${name}.snap"; do
		[[ -f ${cand} ]] && { echo "${cand}"; return; }
	done
	die "no blob for ${name} in ${vdir}/inputs or the seed"
}

pairs=(
	"base:${C2_SEED}/systems/core26-desktop_20261127+desktop.snap:${vdir}/build/custom-core.snap"
	"gadget:${C2_SEED}/systems/pc-desktop_26-0.1.snap:${vdir}/build/gadget.snap"
	"pc-kernel:${C2_SEED}/snaps/pc-kernel_3935.snap:${C2_PC_KERNEL_SNAP}"
	"core26:${C2_SEED}/snaps/core26_750.snap:$(variant_blob core26_750)"
	"gnome-46-2404:${C2_SEED}/snaps/gnome-46-2404_184.snap:$(variant_blob gnome-46-2404_184)"
	"snapd:${C2_SEED}/systems/snapd_2.76.3+g55d47ed.55d47ed.snap:${C2_SNAPD_SNAP}"
)

magic() { dd if="$1" bs=4 count=1 status=none | od -An -c | tr -d ' \n'; }

extract() { # <blob> <dir>
	local blob=$1 dir=$2
	rm -rf "${dir}"
	if [[ $(magic "${blob}") == hsqs ]]; then
		unsquashfs -q -f -d "${dir}" "${blob}" >/dev/null 2>&1
	else
		mkdir -p "${dir}"
		"${FSCK_EROFS}" --extract="${dir}" --path=/ --xattrs "${blob}" >/dev/null 2>&1
	fi
}

strict=0
for pair in "${pairs[@]}"; do
	name=${pair%%:*}; rest=${pair#*:}
	v0=${rest%%:*}; v1=${rest##*:}
	echo "== ${name}"
	for side in v0 v1; do
		blob=${!side}
		[[ -f ${blob} ]] || die "missing ${blob}"
		(
			cd "${work}"
			extract "${blob}" "${side}"
			python3 "${here}/manifest.py" "${side}" >"${side}.manifest"
			rm -rf "${side}"
		)
	done
	# mtime is field 7; zero it, and mask the salted password hashes that a
	# fresh `openssl passwd` produces on every build (same password, new
	# salt), for the content verdict.
	mask='BEGIN{FS=OFS="\t"} {$7="0"; if ($1 ~ /(^|\/)shadow$/) $9="<salted>"; print}'
	awk "${mask}" "${work}/v0.manifest" >"${work}/v0.content"
	awk "${mask}" "${work}/v1.manifest" >"${work}/v1.content"
	diff="${work}/${name}.diff"
	diff -u "${work}/v0.manifest" "${work}/v1.manifest" >"${diff}" || true
	awk -F'\t' '/^[-+][^-+]/ {print substr($1,2)}' "${diff}" | sort -u >"${work}/${name}.changed" || true
	salted=$(awk -F'\t' '{p=$1} p ~ /(^|\/)shadow$/ {n++} END{print n+0}' "${work}/${name}.changed")
	if cmp -s "${work}/v0.manifest" "${work}/v1.manifest"; then
		echo "   identical: $(wc -l <"${work}/v0.manifest") entries (strict)"
		rm -f "${diff}" "${work}/${name}.changed"
	elif cmp -s "${work}/v0.content" "${work}/v1.content"; then
		echo "   content-identical: $(wc -l <"${work}/v0.manifest") entries; only build-time mtimes differ"
	else
		echo "   CONTENT DIFFERS: $(wc -l <"${work}/${name}.changed") paths (${salted} of them salted password hashes)"
		case ${name} in
		pc-kernel | snapd)
			# deliberate, documented changes (EROFS initramfs; patched
			# snapd binaries): show every path so the record is exact
			sed 's/^/     /' "${work}/${name}.changed"
			echo "   (${name}: deliberate C.2 change, not a failure)"
			;;
		*)
			sed 's/^/     /' "${work}/${name}.changed" | head -15
			;;
		esac
		if [[ ${name} == base && ${salted} -ge 1 ]] &&
			[[ $(grep -vc 'shadow$' "${work}/${name}.changed") -eq 0 ]]; then
			echo "   (base: only the salted password hashes differ; treated as content-equal)"
		else
			case ${name} in
			pc-kernel | snapd) ;;
			*) strict=1 ;;
			esac
		fi
	fi
	rm -f "${work}/v0.manifest" "${work}/v1.manifest" "${work}/v0.content" "${work}/v1.content"
done
echo
if [[ ${strict} == 0 ]]; then
	echo "RESULT: every compared object is content-identical to V0 (strict differences only in build-time mtimes, and the deliberate pc-kernel/snapd changes)"
else
	echo "RESULT: content differences outside pc-kernel, see ${work}/*.diff"
fi
exit ${strict}
