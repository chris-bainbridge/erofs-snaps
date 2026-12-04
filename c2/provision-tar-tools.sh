#!/bin/bash
# provision-tar-tools.sh [DEST]
#
# Make sqfs2tar available for the C.3 streaming conversions without root:
# squashfs-tools-ng is not installed on the host and we have no sudo, so the
# two .deb packages are downloaded with `apt-get download` (unprivileged) and
# unpacked into DEST.  sqfs2tar then runs with LD_LIBRARY_PATH=DEST/usr/lib.
#
# DEST defaults to $C2_TAR_TOOLS, then $C2_RAM_ROOT/tar-tools, then
# $C2_SCRATCH/tar-tools.  It must be a RAM scratch scratch for real builds
# (Amendment 4); the extracted tools are ~300 KB, but keeping C.3's only disk
# writes for the images makes the accounting unambiguous.
#
# Packages (Ubuntu resolute, 2026-12-01):
#   squashfs-tools-ng 1.3.2-1build1
#   libsquashfs1      1.3.2-1build1
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
# shellcheck source=common.sh
source "${here}/common.sh"

dest=${1:-${C2_TAR_TOOLS:-${C2_RAM_ROOT:-${C2_SCRATCH}}/tar-tools}}
mkdir -p "${dest}"
if [[ -x ${dest}/usr/bin/sqfs2tar ]] &&
	LD_LIBRARY_PATH="${dest}/usr/lib/x86_64-linux-gnu" \
		"${dest}/usr/bin/sqfs2tar" --version >/dev/null 2>&1; then
	echo "sqfs2tar already provisioned in ${dest}" >&2
	exit 0
fi

work=$(mktemp -d "${dest}/dl.XXXXXX")
trap 'rm -rf "${work}"' EXIT
(
	cd "${work}"
	apt-get download squashfs-tools-ng libsquashfs1
	for deb in ./*.deb; do
		dpkg-deb -x "${deb}" "${dest}"
	done
)
if ! LD_LIBRARY_PATH="${dest}/usr/lib/x86_64-linux-gnu" \
	"${dest}/usr/bin/sqfs2tar" --version >/dev/null 2>&1; then
	die "sqfs2tar is not runnable from ${dest}"
fi
echo "provisioned sqfs2tar in ${dest}" >&2
