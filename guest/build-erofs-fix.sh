#!/bin/bash
# Build exactly the supplied git-archive export of erofs-utils 90824c9.
# The guest cannot clone the host's local source repository.
set -euo pipefail

archive=${1:-/root/erofs-utils-90824c9.tar.gz}
checksum=${2:-$archive.sha256}
prefix=/usr/local/erofs-fix
src=/root/erofs-utils-90824c9
expected_commit=90824c91dbb75046e91670b6abbac96de1e60a0a

[[ -r $archive && -r $checksum ]] || {
	echo "usage: $0 ARCHIVE.tar.gz ARCHIVE.tar.gz.sha256" >&2; exit 2; }
expected=$(awk 'NR==1 {print $1}' "$checksum")
actual=$(sha256sum "$archive" | awk '{print $1}')
[[ $actual == "$expected" ]] || {
	echo "archive sha256 mismatch: $actual != $expected" >&2; exit 1; }

DEBIAN_FRONTEND=noninteractive apt-get install -y -qq \
	build-essential autoconf automake libtool pkg-config \
	liblz4-dev libzstd-dev liblzma-dev zlib1g-dev uuid-dev
rm -rf "$src"
mkdir -p "$src"
tar -xzf "$archive" --strip-components=1 -C "$src"
cd "$src"
[[ -x ./configure ]] || ./autogen.sh
./configure --prefix="$prefix" --enable-lz4 --enable-lzma
for feature in HAVE_LIBUUID HAVE_LZ4_H HAVE_LIBLZMA HAVE_LIBZ HAVE_LIBZSTD \
	LZ4_ENABLED LZ4HC_ENABLED; do
	grep -q "^#define $feature 1$" config.h || {
		echo "missing required build feature: $feature" >&2; exit 1; }
done
make -j"$(nproc)"
make install
"$prefix/bin/mkfs.erofs" -V
"$prefix/bin/fsck.erofs" -V
"$prefix/bin/dump.erofs" -V
echo "source_commit=$expected_commit"
echo "archive_sha256=$actual"
