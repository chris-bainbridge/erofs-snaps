#!/bin/bash
# build-ubuntu-image.sh -- build the EROFS-capable ubuntu-image binary.
#
# ubuntu-image imports snapd/image and snapd/seed/seedwriter, which open
# every seed snap with snapfile.Open; without the EROFS container they
# cannot read an EROFS blob, so the image cannot be assembled.  This builds
# $EROFS_UBUNTU_IMAGE_REPO with a go.mod replace pointing at the EROFS
# PoC snapd worktree (snapd-erofs, branch erofs-poc).
#
# Output: c2/bin/ubuntu-image (not committed; see c2/.gitignore) plus a
# record of the two commits and the build log.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
# shellcheck source=common.sh
source "${here}/common.sh"

C2_UBUNTU_IMAGE_REPO=${C2_UBUNTU_IMAGE_REPO:-$EROFS_UBUNTU_IMAGE_REPO}
out=${1:-${here}/bin/ubuntu-image}
work=${C2_SCRATCH}/ubuntu-image-build

mkdir -p "$(dirname "${out}")"
rm -rf "${work}"
mkdir -p "${work}"
# A plain copy, so an untracked local edit in the source tree is visible
# in the record rather than silently used.
git -C "${C2_UBUNTU_IMAGE_REPO}" archive --format=tar HEAD | tar -x -C "${work}"
(
	cd "${work}"
	go mod edit -replace "github.com/snapcore/snapd=${C2_SNAPD_REPO}"
	go build -mod=mod -o "${out}" ./cmd/ubuntu-image
) >"${out}.build.log" 2>&1 || {
	tail -20 "${out}.build.log" >&2
	die "ubuntu-image build failed"
}
{
	echo "ubuntu-image: $(git -C "${C2_UBUNTU_IMAGE_REPO}" rev-parse HEAD) ($(git -C "${C2_UBUNTU_IMAGE_REPO}" describe --tags --always))"
	echo "snapd:        $(git -C "${C2_SNAPD_REPO}" rev-parse HEAD) ($(git -C "${C2_SNAPD_REPO}" rev-parse --abbrev-ref HEAD))"
	echo "go:           $(go version)"
	echo "binary:       ${out} $(sha256sum "${out}" | cut -d' ' -f1)"
} | tee "${out}.provenance"
