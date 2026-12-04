#!/bin/bash
# build-snapd-bins.sh [<outdir>]
#
# Build the four Go binaries that repack-snapd.sh puts into the snapd snap,
# from the snapd-erofs worktree, with the same flags the snapcraft part uses
# (build-aux/snap/snapcraft.yaml): tags "snapdusergo osusergo", PIE, and a
# static snap-update-ns / snapctl.  Records the tree commit and every binary
# hash next to the output.
#
# -mod=mod, not the repo's -mod=vendor: this worktree's vendor/modules.txt
# is not marked explicit, so the vendored build is rejected by this Go
# version while the module cache has every dependency.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
# shellcheck source=common.sh
source "${here}/common.sh"

out=${1:-${C2_SCRATCH}/work/gobin/bin}
tree=${C2_SNAPD_REPO}
mkdir -p "${out}"

build() { # <name> <cgo> <extra-flags...>
	build_path "$1" "$2" "github.com/snapcore/snapd/cmd/${1}" "${@:3}"
}

build_path() { # <name> <cgo> <package> <extra-flags...>
	local name=$1 cgo=$2 pkg=$3
	shift 3
	# -ldflags is assembled here so the version stamp and snap-update-ns'
	# static flags cannot override each other.
	# -s -w keep the binaries at the size the snapcraft build produces
	# (the store snapd binaries carry no DWARF; snapcraft's strip step
	# removes it), so the repacked snap does not inflate the seed.
	local ldf="-s -w -X github.com/snapcore/snapd/snapdtool.Version=${C2_SNAPD_VERSION}"
	[[ ${name} == snap-update-ns ]] && ldf+=' -extldflags "-static"'
	( cd "${tree}" &&
		env CGO_ENABLED="${cgo}" GOFLAGS=-mod=mod GOPROXY="${GOPROXY:-off}" \
			go build -tags "${SNAPD_BUILD_TAGS:-snapdusergo osusergo}" "$@" \
			-ldflags "${ldf}" \
			-o "${out}/${name}" "${pkg}" )
}

build snapd 1 -buildmode=pie
build snap-repair 1 -buildmode=pie
build snap-update-ns 1 -buildmode=pie
build snapctl 0
# The snapd snap ships snap-bootstrap too (initramfs/recovery entry point).
# Unlike the four above it only exists in the snap's lib dir, and snapcraft
# builds it with the "nomanagers" tag (it must not pull in the overlord).
SNAPD_BUILD_TAGS="nomanagers snapdusergo osusergo" \
	build snap-bootstrap 1 -buildmode=pie

# snapd 2.77+ ships a single multicall snapd binary: the snap's /usr/bin/snap
# and the tool entry points (snapd-apparmor, snap-preseed, ...) are symlinks
# into it.  2.76.x still builds them as separate binaries, so a snapd snap
# repacked from a 2.76.x tree must supply them too, otherwise /usr/bin/snap
# and snapd.apparmor.service invoke the daemon and fail with "socket already
# in use".  Build whichever of them the tree has (the 2.78 tree has only the
# four above).
build_optional() { # <name> <path> <cgo> <extra-flags...>
	local name=$1 path=$2 cgo=$3
	shift 3
	[[ -d ${tree}/${path} ]] || return 0
	build_path "${name}" "${cgo}" "github.com/snapcore/snapd/${path}" "$@"
}

SNAPD_BUILD_TAGS="nomanagers snapdusergo osusergo" \
	build_optional snap cmd/snap 1 -buildmode=pie
build_optional snap-exec cmd/snap-exec 0
build_optional snapd-apparmor cmd/snapd-apparmor 1 -buildmode=pie
build_optional snap-preseed cmd/snap-preseed 1 -buildmode=pie
build_optional snap-fde-keymgr cmd/snap-fde-keymgr 1 -buildmode=pie
build_optional snap-gpio-helper cmd/snap-gpio-helper 1 -buildmode=pie
build_optional snap-recovery-chooser cmd/snap-recovery-chooser 1 -buildmode=pie

if objdump -p "${out}/snap-update-ns" | grep -q INTERP; then
	die "snap-update-ns is not static"
fi

{
	echo "snapd tree: ${tree} $(git -C "${tree}" rev-parse HEAD) ($(git -C "${tree}" rev-parse --abbrev-ref HEAD))"
	echo "go:         $(go version)"
	for b in snapd snap-repair snap-update-ns snapctl snap-bootstrap; do
		echo "$(sha256sum "${out}/${b}" | cut -d' ' -f1)  ${b}"
	done
} | tee "${out}/PROVENANCE"
