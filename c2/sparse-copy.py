#!/usr/bin/env python3
"""sparse-copy.py SRC DST [--rate MB/s]

Copy a sparse file without materialising its holes, under a hard write-rate
cap (Amendment 4: bulk writes go through ionice -c3 and are limited to
<=40 MB/s).

Why not `cp --sparse=always | pv -L 40m`: pv can only throttle a byte stream,
and a byte stream loses the hole information, so the 21.5 GB sparse master
would be written as 21.5 GB of zeros.  Why not plain `cp --sparse=always`:
it preserves the holes but has no rate cap.  This script walks the source's
data extents with SEEK_DATA/SEEK_HOLE, copies only those bytes in 1 MiB
chunks through a token bucket, and leaves everything else a hole.

The caller normally re-executes it under `ionice -c3`; --no-ionice exists for
tests only.  The destination is created/truncated, so an interrupted copy
leaves a visibly incomplete file; callers copy to a temporary name and rename.
"""
import argparse
import os
import sys
import time

CHUNK = 1 << 20


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("src")
    ap.add_argument("dst")
    ap.add_argument("--rate", type=float, default=40.0,
                    help="write cap in MB/s (10^6 bytes/s), default 40")
    ap.add_argument("--no-ionice", action="store_true")
    args = ap.parse_args()

    if not args.no_ionice and os.environ.get("C2_SPARSE_COPY_IONICE") != "1":
        os.environ["C2_SPARSE_COPY_IONICE"] = "1"
        os.execvp("ionice", ["ionice", "-c3", sys.executable,
                             os.path.abspath(__file__)] +
                  [a for a in sys.argv[1:]] + ["--no-ionice"])

    fin = open(args.src, "rb", buffering=0)
    size = os.fstat(fin.fileno()).st_size
    fout = open(args.dst, "wb", buffering=0)
    fout.truncate(size)

    bytes_per_s = args.rate * 1_000_000.0
    start = time.monotonic()
    written = 0
    pos = 0
    while pos < size:
        try:
            data_start = os.lseek(fin.fileno(), pos, os.SEEK_DATA)
        except OSError:  # ENXIO: no more data, rest is a hole
            break
        hole_start = os.lseek(fin.fileno(), data_start, os.SEEK_HOLE)
        fin.seek(data_start)
        os.lseek(fout.fileno(), data_start, os.SEEK_SET)
        off = data_start
        while off < hole_start:
            chunk = fin.read(min(CHUNK, hole_start - off))
            if not chunk:
                break
            fout.write(chunk)
            off += len(chunk)
            written += len(chunk)
            # token bucket: never run ahead of the cap, so a burst can
            # never exceed ~1 MiB of the allowance
            ahead = written / bytes_per_s - (time.monotonic() - start)
            if ahead > 0:
                time.sleep(ahead)
        pos = hole_start
    fout.truncate(size)
    fout.flush()
    os.fsync(fout.fileno())
    elapsed = time.monotonic() - start
    rate = written / elapsed / 1_000_000.0 if elapsed else 0.0
    print("sparse-copy: %d B written (source %d B) in %.1f s (%.1f MB/s)"
          % (written, size, elapsed, rate), file=sys.stderr)


if __name__ == "__main__":
    main()
