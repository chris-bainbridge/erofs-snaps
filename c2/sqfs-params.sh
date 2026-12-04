#!/bin/bash
# sqfs-params.sh <src.snap> -- print mksquashfs flags reproducing the source
# blob's compression and block size, e.g. "-comp xz -b 131072".
#
# Used by the V0L arm (Amendment 3): "V0's blobs repacked with the SAME
# compression and block size as shipped, per blob".  unsquashfs -s reports
# the stored compressor name and block size; the compressor *level* is not
# stored in the image, so the tool default is used (recorded in
# BUILD-RECORD.md).
set -euo pipefail
[[ $# -eq 1 ]] || { echo "usage: sqfs-params.sh <src.snap>" >&2; exit 2; }
src=$1
info=$(unsquashfs -s "${src}" 2>/dev/null) || {
	echo "sqfs-params: cannot read ${src}" >&2
	exit 1
}
comp=$(printf '%s\n' "${info}" | awk '/^Compression /{print $2; exit}')
block=$(printf '%s\n' "${info}" | awk '/^Block size /{print $3; exit}')
[[ -n ${comp} && -n ${block} ]] || {
	echo "sqfs-params: no compression/block size in ${src}" >&2
	exit 1
}
case ${comp} in
xz | lzo | zstd | gzip | lz4 | lzma) ;;
*)
	echo "sqfs-params: unsupported compressor ${comp} in ${src}" >&2
	exit 1
	;;
esac
printf -- '-comp %s -b %s' "${comp}" "${block}"
