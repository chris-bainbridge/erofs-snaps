#!/bin/bash
# Build an unmodified-erofs-utils-1.9.1 tree with ONE ordering fix, because
# the packaged mkfs.erofs 1.9.1-1 segfaults on any --compress-hints line
# that carries an explicit algorithm index (3-token form):
#
#   <pcluster-size> <algorithm-index> <regex>
#
# Root cause (upstream v1.9.1, main.c):
#   erofs_load_compress_hints(&importer, &g_sbi) is called BEFORE
#       importer_params.z_paramsets = mkfscfg.zcfgs;
#   so compress_hints.c dereferences a NULL z_paramsets[] when an index is
#   present.  2-token lines do not touch z_paramsets and work.
# Upstream dev moved the assignment before the call (verified 2026-11-28
# against github.com/erofs/erofs-utils dev:mkfs/main.c).
#
# Result: /usr/local/bin/mkfs.erofs-hintfix, used for arm A7 only after
# proving byte-identical output to /usr/bin/mkfs.erofs 1.9.1 on arms
# without hints.
set -euo pipefail

DEBIAN_FRONTEND=noninteractive apt-get install -y -qq \
	build-essential autoconf automake libtool pkg-config git \
	liblz4-dev liblzma-dev libzstd-dev uuid-dev zlib1g-dev

src=/root/erofs-utils-1.9.1
if [[ ! -d $src ]]; then
	git clone -q --depth 1 --branch v1.9.1 \
		https://github.com/erofs/erofs-utils.git "$src"
fi
cd "$src"
if ! grep -q '^[[:space:]]*importer_params.z_paramsets = mkfscfg.zcfgs;$' mkfs/main.c; then
	echo "unexpected mkfs/main.c layout" >&2
	exit 1
fi
# Move the z_paramsets assignment above erofs_load_compress_hints().
python3 - <<'PY'
import re
p = "/root/erofs-utils-1.9.1/mkfs/main.c"
s = open(p).read()
line = "\timporter_params.z_paramsets = mkfscfg.zcfgs;\n"
assert s.count(line) == 1, s.count(line)
s = s.replace(line, "")
marker = "\terr = erofs_load_compress_hints(&importer, &g_sbi);\n"
assert s.count(marker) == 1
s = s.replace(marker, line + marker)
open(p, "w").write(s)
PY
if [[ ! -x ./configure ]]; then
	./autogen.sh >/dev/null
fi
./configure --enable-lzma --enable-lz4 --enable-zstd >/dev/null
make -j"$(nproc)" >/dev/null
install -m 0755 mkfs/mkfs.erofs /usr/local/bin/mkfs.erofs-hintfix
/usr/local/bin/mkfs.erofs-hintfix -V
