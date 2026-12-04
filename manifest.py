#!/usr/bin/env python3
"""Canonical payload manifest and comparator for the snap-erofs harness.

Usage:
  manifest.py emit <root> <out-file>      # write canonical manifest
  manifest.py compare <ref> <cand>        # diff two manifests, exit 1 on diff

A manifest is a sorted, one-line-per-path text file.  Fields are tab
separated:

  path  type  mode  uid  gid  size  mtime  target-hex  sha256  maj:min  xattrs

* path: relative to the tree root ("." for the root), backslash/tab/newline
  escaped.
* type: file|dir|symlink|char|block|fifo|socket|unknown
* mode: full octal including setuid/setgid/sticky (4 digits).
* mtime: integer seconds.  Squashfs stores 32-bit seconds, EROFS 64-bit
  seconds; neither stores nanoseconds, so sub-second precision is
  deliberately ignored (the tree built by unsquashfs has 0 ns anyway).
* target-hex: symlink target, hex encoded (so tabs/newlines cannot break
  the format).
* sha256: of regular-file content, hex; "-" otherwise.
* maj:min: device numbers for char/block, "-" otherwise.
* xattrs: name=hexvalue pairs sorted by name, ";" separated; "-" if none.
  This includes security.capability and all of getfattr -d -m -.
* Hardlink groups are emitted as extra lines prefixed "LINK\t" holding the
  sorted, "|"-joined paths of every regular file sharing an inode with
  nlink>1.  Inode numbers themselves are never compared.
"""
import errno
import hashlib
import os
import stat
import sys

TYPE_NAMES = (
    (stat.S_ISREG, "file"),
    (stat.S_ISDIR, "dir"),
    (stat.S_ISLNK, "symlink"),
    (stat.S_ISCHR, "char"),
    (stat.S_ISBLK, "block"),
    (stat.S_ISFIFO, "fifo"),
    (stat.S_ISSOCK, "socket"),
)

XATTR_IGNORE_ERRNO = {errno.ENOTSUP, errno.EOPNOTSUPP, errno.ENODATA}


def escape_path(path):
    return path.replace("\\", "\\\\").replace("\t", "\\t").replace("\n", "\\n")


def type_of(mode):
    for test, name in TYPE_NAMES:
        if test(mode):
            return name
    return "unknown"


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb", buffering=0) as f:
        while True:
            chunk = f.read(1 << 20)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def xattrs_of(path):
    try:
        names = os.listxattr(path, follow_symlinks=False)
    except OSError as e:
        if e.errno in XATTR_IGNORE_ERRNO:
            return []
        return [("!error", ("errno%d" % e.errno).encode().hex())]
    out = []
    for name in sorted(names):
        try:
            value = os.getxattr(path, name, follow_symlinks=False)
        except OSError as e:
            if e.errno in XATTR_IGNORE_ERRNO:
                continue
            out.append((name, ("ERR%d" % e.errno).encode().hex()))
            continue
        out.append((name, value.hex()))
    return out


def entry_line(root, rel, st):
    full = os.path.join(root, rel) if rel != "." else root
    typ = type_of(st.st_mode)
    mode = format(stat.S_IMODE(st.st_mode), "04o")
    target = "-"
    digest = "-"
    dev = "-"
    # Directory sizes are a filesystem representation detail (ext4 reports
    # 4096, squashfs/erofs report the packed directory-data length), so
    # only regular-file sizes are compared.  Symlink st_size is the target
    # length and is already covered by target-hex.
    size = str(st.st_size) if typ == "file" else "-"
    if typ == "symlink":
        target = os.readlink(full).encode("utf-8", "surrogateescape").hex()
    elif typ == "file":
        digest = sha256_file(full)
    elif typ in ("char", "block"):
        dev = "%d:%d" % (os.major(st.st_rdev), os.minor(st.st_rdev))
    xa = xattrs_of(full)
    xastr = ";".join("%s=%s" % (n, v) for n, v in xa) if xa else "-"
    return "\t".join(
        (
            escape_path(rel),
            typ,
            mode,
            str(st.st_uid),
            str(st.st_gid),
            size,
            str(int(st.st_mtime)),
            target,
            digest,
            dev,
            xastr,
        )
    )


def emit(root, out_path):
    if not os.path.isdir(root):
        raise SystemExit("manifest: %s is not a directory" % root)
    lines = []
    linked = {}
    stack = [(".")]
    while stack:
        rel = stack.pop()
        full = os.path.join(root, rel) if rel != "." else root
        st = os.lstat(full)
        lines.append(entry_line(root, rel, st))
        if stat.S_ISREG(st.st_mode) and st.st_nlink > 1:
            linked.setdefault((st.st_dev, st.st_ino), []).append(rel)
        if stat.S_ISDIR(st.st_mode):
            with os.scandir(full) as it:
                for de in it:
                    stack.append(de.name if rel == "." else rel + "/" + de.name)
    groups = sorted(
        "LINK\t" + "|".join(sorted(v)) for v in linked.values() if len(v) > 1
    )
    with open(out_path, "w", encoding="utf-8", errors="surrogateescape") as f:
        for line in sorted(lines):
            f.write(line + "\n")
        for group in groups:
            f.write(group + "\n")
    return len(lines), len(groups)


def load(path):
    with open(path, "r", encoding="utf-8", errors="surrogateescape") as f:
        return [line.rstrip("\n") for line in f]


def compare(ref_path, cand_path, max_lines=60):
    ref = load(ref_path)
    cand = load(cand_path)
    ref_set, cand_set = set(ref), set(cand)
    only_ref = [line for line in ref if line not in cand_set]
    only_cand = [line for line in cand if line not in ref_set]
    print("manifest: %d reference lines, %d candidate lines" % (len(ref), len(cand)))
    if not only_ref and not only_cand:
        # sanity: the explicit meta/snap.yaml digest must match too
        def yaml_sha(lines):
            for line in lines:
                if line.startswith("meta/snap.yaml\t"):
                    return line.split("\t")[8]
            return None

        a, b = yaml_sha(ref), yaml_sha(cand)
        print("meta/snap.yaml sha256: ref=%s cand=%s" % (a or "absent", b or "absent"))
        if a != b:
            print("FAIL: meta/snap.yaml digest differs")
            return 1
        print("PASS: manifests identical")
        return 0
    print("FAIL: manifests differ (%d lines only in ref, %d only in candidate)"
          % (len(only_ref), len(only_cand)))
    shown = 0
    for tag, lines in (("-ref", only_ref), ("+cand", only_cand)):
        for line in lines:
            if shown >= max_lines:
                print("... (truncated at %d difference lines)" % max_lines)
                return 1
            print(tag + "\t" + line)
            shown += 1
    return 1


def main():
    if len(sys.argv) < 3:
        raise SystemExit(__doc__)
    cmd = sys.argv[1]
    if cmd == "emit":
        if len(sys.argv) != 4:
            raise SystemExit("usage: manifest.py emit <root> <out-file>")
        n, g = emit(sys.argv[2], sys.argv[3])
        print("manifest: %d paths, %d hardlink groups -> %s" % (n, g, sys.argv[3]))
        return 0
    if cmd == "compare":
        if len(sys.argv) != 4:
            raise SystemExit("usage: manifest.py compare <ref-manifest> <cand-manifest>")
        return compare(sys.argv[2], sys.argv[3])
    raise SystemExit("unknown command %s" % cmd)


if __name__ == "__main__":
    sys.exit(main())
