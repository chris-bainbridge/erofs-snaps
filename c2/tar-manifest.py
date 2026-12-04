#!/usr/bin/env python3
"""Streaming per-file manifest of a tar archive (C.3 low-write equality check).

Reads a tar stream on stdin (normally `sqfs2tar -r . <snap>`) and prints the
exact same manifest format as manifest.py:

    <path>\t<type>\t<mode>\t<uid>\t<gid>\t<size>\t<mtime>\t<rdev>\t<sha256>\t<link>\t<xattrs>

so a streaming conversion can be compared, line for line, with the manifest
of the old unpack path (unsquashfs -> manifest.py) without ever writing the
tree to disk.

Details that matter for snap fidelity:
  * xattrs arrive as PAX records (SCHILY.xattr.<name> from sqfs2tar); values
    are raw bytes and are re-encoded base64 exactly like manifest.py;
  * hard links (tar type '1') are reported as regular files carrying the full
    metadata and digest of their target, because manifest.py hashes every
    path of the extracted tree;
  * char/block device numbers, fifos, symlink targets and modes come from the
    tar header, not from the host;
  * the root entry ('./' or '.') is skipped, manifest.py skips it as well.

usage: sqfs2tar -r . snap.snap | tar-manifest.py > snap.manifest
"""
import base64
import hashlib
import sys
import tarfile

TYPES = {
    tarfile.REGTYPE: "f",
    tarfile.AREGTYPE: "f",
    tarfile.DIRTYPE: "d",
    tarfile.SYMTYPE: "l",
    tarfile.CHRTYPE: "c",
    tarfile.BLKTYPE: "b",
    tarfile.FIFOTYPE: "p",
    tarfile.CONTTYPE: "f",
}


def norm(name):
    while name.startswith("./"):
        name = name[2:]
    return name.rstrip("/")


def xattrs_from_pax(info):
    out = []
    for key, value in sorted(info.pax_headers.items()):
        for prefix in ("SCHILY.xattr.", "LIBARCHIVE.xattr."):
            if key.startswith(prefix):
                name = key[len(prefix):]
                if isinstance(value, str):
                    # tarfile decodes PAX values as UTF-8/surrogateescape
                    raw = value.encode("utf-8", "surrogateescape")
                else:
                    raw = value
                out.append("%s=%s" % (name, base64.b64encode(raw).decode()))
    return ",".join(out) if out else "-"


def main():
    rows = []
    filedata = {}
    hardlinks = []
    with tarfile.open(fileobj=sys.stdin.buffer, mode="r|") as tar:
        for info in tar:
            path = norm(info.name)
            if path in ("", "."):
                continue
            if info.type == tarfile.LNKTYPE:
                hardlinks.append((path, norm(info.linkname)))
                continue
            kind = TYPES.get(info.type)
            if kind is None:
                raise SystemExit("unsupported tar entry type %r at %r" %
                                 (info.type, info.name))
            mode = "%04o" % (info.mode & 0o7777)
            mtime = str(int(info.mtime))
            xattr = xattrs_from_pax(info)
            if kind == "f":
                h = hashlib.sha256()
                fh = tar.extractfile(info)
                if fh is not None:
                    while True:
                        chunk = fh.read(1 << 20)
                        if not chunk:
                            break
                        h.update(chunk)
                digest = h.hexdigest()
                size = str(info.size)
            else:
                digest = "-"
                size = "0" if kind == "d" else str(info.size)
            rdev = ("%d:%d" % (info.devmajor, info.devminor)
                    if kind in "cb" else "-")
            link = info.linkname if kind == "l" else "-"
            fields = ["", kind, mode, str(info.uid), str(info.gid), size,
                      mtime, rdev, digest, link, xattr]
            if kind == "f":
                filedata[path] = fields
            fields[0] = path
            rows.append("\t".join(fields))
    pending = hardlinks
    while pending:
        again = []
        for path, target in pending:
            fields = filedata.get(target)
            if fields is None:
                again.append((path, target))
                continue
            link_fields = list(fields)
            link_fields[0] = path
            rows.append("\t".join(link_fields))
        if len(again) == len(pending):
            raise SystemExit("unresolved hard-link targets: %r" % again[:5])
        pending = again
    for line in sorted(rows):
        print(line)


if __name__ == "__main__":
    main()
