#!/bin/bash
# Build unpatched upstream erofs-utils dev at the exact Step 6 amendment 1b
# commit.  Installs mkfs/fsck/dump under /usr/local/erofs-dev/bin.
set -euo pipefail

commit=7e52cbffa83fbe9eb10bbf110cb12d503a048081
src=/root/erofs-utils-dev
prefix=/usr/local/erofs-dev

DEBIAN_FRONTEND=noninteractive apt-get install -y -qq \
	build-essential autoconf automake libtool pkg-config git \
	liblz4-dev libzstd-dev liblzma-dev zlib1g-dev uuid-dev

if [[ ! -d $src/.git ]]; then
	git clone -q https://github.com/erofs/erofs-utils.git "$src"
fi
git -C "$src" fetch -q origin "$commit"
git -C "$src" checkout -q --detach "$commit"
actual=$(git -C "$src" rev-parse HEAD)
[[ $actual == "$commit" ]] || {
	echo "wrong erofs-utils commit: $actual (wanted $commit)" >&2
	exit 1
}

cd "$src"
[[ -x ./configure ]] || ./autogen.sh
./configure --prefix="$prefix" --enable-lz4 --enable-lzma
# zstd and zlib are auto-detected by this upstream configure script.
for feature in HAVE_LIBUUID HAVE_LZ4_H HAVE_LIBLZMA HAVE_LIBZ HAVE_LIBZSTD \
	LZ4_ENABLED LZ4HC_ENABLED; do
	grep -q "^#define $feature 1$" config.h || {
		echo "missing required build feature: $feature" >&2; exit 1; }
done
make -j"$(nproc)"
make install

actual=$(git rev-parse HEAD)
[[ $actual == "$commit" ]] || exit 1
"$prefix/bin/mkfs.erofs" -V
"$prefix/bin/fsck.erofs" -V
"$prefix/bin/dump.erofs" -V
