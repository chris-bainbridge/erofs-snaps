#!/usr/bin/env python3
"""Per-file manifest of an unpacked snap tree (C.2 metadata-equality check).

Prints one line per filesystem object, sorted by path:

    <path>\t<type>\t<mode>\t<uid>\t<gid>\t<size>\t<mtime>\t<rdev>\t<sha256>\t<link>\t<xattrs>

Run it INSIDE a fakeroot session, after the extraction it is meant to
describe (unsquashfs for the source snap, fsck.erofs --extract for the
converted image): the faked ownership only exists in that session.

`type` is one of d/f/l/c/b/p/s.  `sha256` is the file content hash for
regular files and "-" otherwise.  `rdev` is "major:minor" for character
and block devices.  `link` is the symlink target for symlinks, "-"
otherwise.  `xattrs` is a comma-separated, sorted list of
name=base64(value) entries, or "-" when there are none.
"""
import base64
import hashlib
import os
import stat
import sys

TYPES = {
    stat.S_IFDIR: "d",
    stat.S_IFREG: "f",
    stat.S_IFLNK: "l",
    stat.S_IFCHR: "c",
    stat.S_IFBLK: "b",
    stat.S_IFIFO: "p",
    stat.S_IFSOCK: "s",
}


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            chunk = f.read(1 << 20)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def xattrs(path):
    try:
        names = os.listxattr(path, follow_symlinks=False)
    except OSError:
        return "-"
    if not names:
        return "-"
    out = []
    for name in sorted(names):
        try:
            value = os.getxattr(path, name, follow_symlinks=False)
        except OSError:
            value = b"<unreadable>"
        out.append("%s=%s" % (name, base64.b64encode(value).decode()))
    return ",".join(out)


def main(root):
    lines = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames.sort()
        for name in sorted(dirnames) + sorted(filenames):
            path = os.path.join(dirpath, name)
            rel = os.path.relpath(path, root)
            if rel == ".":
                continue
            st = os.lstat(path)
            kind = TYPES.get(stat.S_IFMT(st.st_mode), "?")
            mode = "%04o" % stat.S_IMODE(st.st_mode)
            if kind == "f":
                digest = sha256(path)
                size = str(st.st_size)
            elif kind == "l":
                digest = "-"
                size = "0"
            else:
                digest = "-"
                size = "0" if kind == "d" else str(st.st_size)
            rdev = "%d:%d" % (os.major(st.st_rdev), os.minor(st.st_rdev)) if kind in "cb" else "-"
            link = os.readlink(path) if kind == "l" else "-"
            lines.append("\t".join([
                rel, kind, mode, str(st.st_uid), str(st.st_gid), size,
                str(int(st.st_mtime)), rdev, digest, link, xattrs(path),
            ]))
    for line in sorted(lines):
        print(line)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("usage: manifest.py <tree>")
    main(sys.argv[1])
