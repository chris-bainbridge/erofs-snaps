#!/bin/bash
# Negative tests for the fidelity checker: prove it is not vacuous.
# Run as root in the guest.  For each mutation the checker must FAIL; the
# unmodified copy must PASS.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
repo=$(cd "$here/.." && pwd)
work=/root/fidelity-neg
rm -rf "$work"
mkdir -p "$work"

# ---- build the small reference tree -------------------------------------
base=$work/base
mkdir -p "$base/a" "$base/b" "$base/usr/bin"
printf 'hello world\n' > "$base/a/a.txt"
printf '#!/bin/sh\necho hi\n' > "$base/a/script.sh"
chmod 0755 "$base/a/script.sh"
printf 'second file\n' > "$base/b/b.txt"
ln "$base/a/a.txt" "$base/b/hardlink.txt"
ln -s a/a.txt "$base/rel-link"
ln -s /usr/bin/nonexistent "$base/abs-link"
mkfifo "$base/a/fifo"
cp /bin/true "$base/usr/bin/capbin"
setcap cap_net_raw+ep "$base/usr/bin/capbin"
cp /bin/true "$base/usr/bin/setuid"
chmod 4755 "$base/usr/bin/setuid"
cp /bin/true "$base/usr/bin/plain"
setfattr -n user.test -v somevalue "$base/a/script.sh"
touch -d '2020-05-06 07:08:09 UTC' "$base/a/a.txt" "$base/b/b.txt"

pass=$work/pass
cp -a "$base" "$pass"
echo "== baseline (must PASS)"
"$repo/verify-payload.sh" "$base" "$pass"

expect_fail() { # name mutation-command
	local name=$1; shift
	local cand=$work/cand-$name
	rm -rf "$cand"
	cp -a "$base" "$cand"
	( cd "$cand" && "$@" )
	if "$repo/verify-payload.sh" "$base" "$cand" >"$work/$name.log" 2>&1; then
		echo "NEGATIVE-TEST FAIL: $name was NOT detected"
		return 1
	fi
	echo "NEGATIVE-TEST OK: $name detected: $(grep -m1 '^FAIL' "$work/$name.log" || true)"
}

mut_byte() { printf 'X' | dd of=a/a.txt bs=1 seek=0 conv=notrunc status=none; }
mut_chmod() { chmod 0600 b/b.txt; }
mut_xattr_remove() { setfattr -x user.test a/script.sh; }
mut_cap_add() { setcap cap_net_raw+ep usr/bin/plain; }
mut_hardlink() { rm b/hardlink.txt; cp a/a.txt b/hardlink.txt; }
mut_symlink() { ln -sfn b/b.txt rel-link; }
mut_mtime() { touch -d '2001-01-01 00:00:00 UTC' a/a.txt; }

expect_fail byte mut_byte
expect_fail chmod mut_chmod
expect_fail xattr-remove mut_xattr_remove
expect_fail capability-add mut_cap_add
expect_fail hardlink-break mut_hardlink
expect_fail symlink-retarget mut_symlink
expect_fail mtime mut_mtime
echo "== all negative tests passed (7 detected, baseline passed)"
