#!/bin/bash
# sigma-star-2026.sh -- reproduce the sigma-star 2022 squashfs/erofs table
# on the guest's /usr/bin (run as root in the guest).
#
# The 2022 post (https://sigma-star.at/blog/2022/07/squashfs-erofs) unpacked
# a Debian live DVD squashfs and repacked it with squashfs-tools-ng
# (128 KiB blocks default, and a 4 KiB variant) and mkfs.erofs (default
# 4 KiB pcluster, no fragments/dedupe options available then).
#
# We unpack nothing (there is no live DVD); the tree is a copy of the 26.04
# guest's own /usr/bin, which is a big mixed binary tree.  Settings:
#   squashfs 128K : mksquashfs -comp <c>                (default block size)
#   squashfs 4K   : mksquashfs -comp <c> -b 4096
#   erofs 4K      : mkfs.erofs -z<c>                    (default pcluster)
#   erofs frag 4K : mkfs.erofs -z<c> -C4096 -Efragments,dedupe,ztailpacking
#   erofs frag 16K: mkfs.erofs -z<c> -C16384 -Efragments,dedupe,ztailpacking
# xz maps to erofs -zlzma; lz4/lz4hc keep each tool's default level.
# "none" is mksquashfs -noI -noD -noF -noX and mkfs.erofs without -z.
#
# Prints TSV: column compressor bytes pct_of_column_none
set -euo pipefail
WORK=${WORK:-/mnt/data/sigmastar}
OUT=${OUT:-/mnt/data/sigmastar/out}
tree=$WORK/usr-bin
mkdir -p "$tree" "$OUT"

if [[ ! -f $WORK/tree.stamp ]]; then
	echo "copying /usr/bin to $tree ..." >&2
	cp -a /usr/bin/. "$tree"/
	find "$tree" -printf '%y\n' | sort | uniq -c > "$WORK/tree.types"
	find "$tree" -type f -printf '%s\n' | awk '{n++; s+=$1} END{printf "%d files %d bytes\n", n, s}' \
		> "$WORK/tree.files"
	date -u +%FT%TZ > "$WORK/tree.stamp"
fi
cat "$WORK/tree.files"

sq() { # out compressor [extra...]
	local out=$1 comp=$2; shift 2
	( cd "$tree" && mksquashfs . "$OUT/$out" -noappend -no-progress -comp "$comp" "$@" ) \
		>"$OUT/$out.log" 2>&1
}
sq_none() { # out [extra...]
	local out=$1; shift
	( cd "$tree" && mksquashfs . "$OUT/$out" -noappend -no-progress -noI -noD -noF -noX "$@" ) \
		>"$OUT/$out.log" 2>&1
}
er() { # out args...
	local out=$1; shift
	mkfs.erofs "$@" "$OUT/$out" "$tree" >"$OUT/$out.log" 2>&1
}

sq_none squashfs-128k-none.sqfs
sq_none squashfs-4k-none.sqfs -b 4096
er erofs-4k-none.erofs
er erofs-frag-4k-none.erofs -C4096 -Efragments,dedupe,ztailpacking
er erofs-frag-16k-none.erofs -C16384 -Efragments,dedupe,ztailpacking
for c in lz4 lz4hc xz; do
	# stock squashfs-tools has no "lz4hc" compressor name; it is lz4 with
	# -Xhc (LZ4 High Compression), which is what squashfs-tools-ng used.
	if [[ $c == lz4hc ]]; then
		sq "squashfs-128k-$c.sqfs" lz4 -Xhc
		sq "squashfs-4k-$c.sqfs" lz4 -Xhc -b 4096
	else
		sq "squashfs-128k-$c.sqfs" "$c"
		sq "squashfs-4k-$c.sqfs" "$c" -b 4096
	fi
done
er erofs-4k-lz4.erofs -zlz4
er erofs-4k-lz4hc.erofs -zlz4hc
er erofs-4k-xz.erofs -zlzma
er erofs-frag-4k-lz4.erofs -zlz4 -C4096 -Efragments,dedupe,ztailpacking
er erofs-frag-4k-lz4hc.erofs -zlz4hc -C4096 -Efragments,dedupe,ztailpacking
er erofs-frag-4k-xz.erofs -zlzma -C4096 -Efragments,dedupe,ztailpacking
er erofs-frag-16k-lz4.erofs -zlz4 -C16384 -Efragments,dedupe,ztailpacking
er erofs-frag-16k-lz4hc.erofs -zlz4hc -C16384 -Efragments,dedupe,ztailpacking
er erofs-frag-16k-xz.erofs -zlzma -C16384 -Efragments,dedupe,ztailpacking

printf 'column\tcompressor\tbytes\tpct_of_column_none\n'
for col in squashfs-128k squashfs-4k erofs-4k erofs-frag-4k erofs-frag-16k; do
	case $col in
	squashfs-*) ext=sqfs ;;
	*) ext=erofs ;;
	esac
	none=$(stat -c %s "$OUT/$col-none.$ext")
	for c in none lz4 lz4hc xz; do
		f=$OUT/$col-$c.$ext
		[[ -f $f ]] || continue
		b=$(stat -c %s "$f")
		p=$(awk -v b="$b" -v n="$none" 'BEGIN{printf "%.1f", 100*b/n}')
		printf '%s\t%s\t%s\t%s\n' "$col" "$c" "$b" "$p"
	done
done
