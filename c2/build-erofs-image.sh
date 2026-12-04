#!/bin/bash
# c2/build-erofs-image.sh -- the build.sh invocation go-build performs, with an
# EROFS-capable ubuntu-image on PATH.
#
# Why this exists: the ubuntu-core-desktop project's go-build wrapper must
# be used as-is, but its localdev_ubuntu_image_tmpdir() PATH
# shim ends in `exec /snap/bin/ubuntu-image`, i.e. the system ubuntu-image,
# bypassing any PATH entry we add.  The system ubuntu-image 3.10.10 links the
# stock snapd and cannot open an EROFS snap (its snapfile has no EROFS
# format handler), so an EROFS seed cannot be assembled through go-build.
# (The same shim is harmless for V0 and V0r, which need no EROFS blob.)
#
# This script replicates *exactly* the build.sh argument set go-build builds
# (read from go-build on 2026-12-01): --desktop, the model account key, the
# dev SSH keys, the autologin test account, --root-password, --build-dir from
# $UCD_BUILD_DIR.  It adds no flag of its own; the caller passes the
# variant's snap-path flags through "$@".
#
# The caller (build-variant.sh) puts c2/bin first on PATH, where
# c2/bin/ubuntu-image is ubuntu-image built with a go.mod replace on the
# EROFS snapd tree, and it sets C2_VARIANT / C2_WORKERS / C2_REAL_MKSQUASHFS
# for the c2/bin/mksquashfs shim.
set -euo pipefail
EROFS_UCD_REPO=${EROFS_UCD_REPO:-$HOME/git/ubuntu-core-desktop}
ucd=${C2_UCD_REPO:-$EROFS_UCD_REPO}
[[ -n ${UCD_BUILD_DIR:-} ]] || { echo "go-build-erofs: UCD_BUILD_DIR must be set" >&2; exit 2; }

cd "${ucd}"
exec ./build.sh \
	--desktop gnome \
	--root-password "${EROFS_SNAPS_ROOT_PASSWORD:?set EROFS_SNAPS_ROOT_PASSWORD}" \
	--model-account-key "${C2_MODEL_ACCOUNT_KEY:-${EROFS_ACCOUNT_KEY:?set EROFS_ACCOUNT_KEY}}" \
	--ssh-authorized-keys ./dev/authorized_keys \
	--ssh-host-key dev/ssh_host_ed25519_key \
	--autologin --user "${EROFS_SNAPS_USER:-testuser}" --password "${EROFS_SNAPS_PASSWORD:?set EROFS_SNAPS_PASSWORD}" \
	--build-dir "${UCD_BUILD_DIR}" \
	"$@"
