#!/bin/bash
# Metadata-preservation test for both image formats, using a tree that
# contains a security.capability file, a hardlink pair, a setuid file, a
# fifo and a char device.  The fidelity checker must PASS for both the
# squashfs and the erofs image.  Run as root in the guest.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
repo=$(cd "$here/.." && pwd)
work=/root/specialfs
rm -rf "$work"
mkdir -p "$work/tree/usr/bin" "$work/tree/data" "$work/tree/dev"
cp /bin/true "$work/tree/usr/bin/capbin"
setcap cap_net_raw+ep "$work/tree/usr/bin/capbin"
cp /bin/true "$work/tree/usr/bin/setuid"
chmod 4755 "$work/tree/usr/bin/setuid"
printf 'hardlink payload\n' > "$work/tree/data/hl1"
ln "$work/tree/data/hl1" "$work/tree/data/hl2"
mkfifo "$work/tree/data/fifo"
mknod "$work/tree/dev/chardev" c 1 3
ln -s ../data/hl1 "$work/tree/dev/link"

echo "== tree metadata"
stat -c '%A %a %U:%G %n' "$work/tree/usr/bin/capbin" "$work/tree/usr/bin/setuid" \
	"$work/tree/data/fifo" "$work/tree/dev/chardev"
echo "== capability on source: $(getfattr -h -d -m - -e hex --absolute-names "$work/tree/usr/bin/capbin" | grep "^security.capability")"

mksquashfs "$work/tree" "$work/special.sqfs" -noappend -no-progress >"$work/mksquashfs.log" 2>&1
mkfs.erofs "$work/special.erofs" "$work/tree" >"$work/mkfs.erofs.log" 2>&1

echo "== squashfs image"
"$repo/verify-payload.sh" "$work/tree" "$work/special.sqfs"
echo "== erofs image"
"$repo/verify-payload.sh" "$work/tree" "$work/special.erofs"

# Show the capability survived inside each mounted image, not just that the
# manifests matched.
for img in squashfs:special.sqfs erofs:special.erofs; do
	t=${img%%:*}; f=${img#*:}
	mnt=$work/mnt-$t
	mkdir -p "$mnt"
	if [[ $t == squashfs ]]; then
		mount -t squashfs -o loop,ro "$work/$f" "$mnt"
	else
		mount -t erofs -o ro "$work/$f" "$mnt"
	fi
	echo "-- $t: $(getfattr -h -d -m - -e hex --absolute-names "$mnt/usr/bin/capbin" | grep "^security.capability")"
	stat -c "$t: %F %a %t:%T %h links" "$mnt/usr/bin/setuid" "$mnt/data/fifo" "$mnt/dev/chardev" "$mnt/data/hl1"
	umount "$mnt"
done
echo "== special-file image tests passed for squashfs and erofs"
