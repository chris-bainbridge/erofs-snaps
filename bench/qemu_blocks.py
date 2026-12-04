#!/usr/bin/env python3
"""Enumerate QEMU block image files and enforce RAM-only residency."""
import argparse
import json
import os
import socket
import sys


def image_filenames(blocks):
    """Return every inserted image filename, recursively including backing."""
    found = []
    seen = set()

    def visit(image):
        if not isinstance(image, dict):
            return
        filename = image.get("filename")
        if filename:
            path = os.path.realpath(filename)
            if path not in seen:
                seen.add(path)
                found.append(path)
        visit(image.get("backing-image"))

    for block in blocks:
        inserted = block.get("inserted") or {}
        visit(inserted.get("image"))
    return found


def outside_ram(files, ram_root):
    root = os.path.realpath(ram_root)
    return [path for path in files
            if os.path.commonpath((root, path)) != root]


def qmp_query_block(path):
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        sock.settimeout(30)
        sock.connect(path)
        stream = sock.makefile("rwb")

        def receive():
            while True:
                line = stream.readline()
                if not line:
                    raise RuntimeError("QMP closed before replying")
                msg = json.loads(line)
                if "event" not in msg:
                    return msg

        while "QMP" not in receive():
            pass
        stream.write(b'{"execute":"qmp_capabilities"}\n')
        stream.flush()
        receive()
        stream.write(b'{"execute":"query-block"}\n')
        stream.flush()
        reply = receive()
        if "error" in reply:
            raise RuntimeError(f"query-block failed: {reply['error']}")
        return reply["return"]


def validate(blocks, ram_root):
    files = image_filenames(blocks)
    if not files:
        raise ValueError("QMP query-block returned no image filenames")
    missing = [path for path in files if not os.path.isfile(path)]
    outside = outside_ram(files, ram_root)
    if missing or outside:
        raise ValueError(f"RAM residency gate: outside={outside}, missing={missing}")
    return files


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--qmp-socket", required=True)
    ap.add_argument("--ram-root", default="/var/lib/ucd-ram/")
    ap.add_argument("--manifest", required=True)
    args = ap.parse_args()
    try:
        files = validate(qmp_query_block(args.qmp_socket), args.ram_root)
    except (OSError, RuntimeError, ValueError, KeyError) as err:
        print(f"qemu-blocks: {err}", file=sys.stderr)
        return 1
    temp = args.manifest + ".part"
    with open(temp, "w") as fh:
        json.dump({"files": files}, fh, indent=2)
        fh.write("\n")
    os.replace(temp, args.manifest)
    print(json.dumps({"ok": True, "files": files}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
