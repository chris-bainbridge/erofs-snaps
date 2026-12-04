#!/usr/bin/env python3
"""cache-drop.py -- evict this task's page cache for scratch images.

Why: the scratch images are 21.5 GB each and are written on NVMe under
$EROFS_SNAPS_WORK.  Their page cache is charged to the task's
memory cgroup, which runs at memory.high = 24 GiB (see the C.2 notes).  A
host that has just built or copied an image therefore starts the next VM
with memory.current already at memory.high, and every page qemu faults
while the guest boots has to be reclaimed or throttled first; C.2e's
"guest froze after 250 s, ssh up but silent" boots all started with
memory.current at 25.7 GB.  Dropping the *clean* page cache of our own
image files with posix_fadvise(DONTNEED) needs no root, does not touch
anyone else's cache, and leaves the images themselves untouched (they are
re-read from NVMe, which is what a fresh boot should measure anyway).

usage: cache-drop.py FILE_OR_DIR [FILE_OR_DIR ...]
       prints "file=<path> bytes=<evicted>" and the cgroup memory.current
       before/after on stderr.
"""
import os
import sys

CGROUP = "/sys/fs/cgroup" + open("/proc/self/cgroup").read().strip().split(":")[2]


def mem_current():
    try:
        return int(open(os.path.join(CGROUP, "memory.current")).read())
    except OSError:
        return None


def drop_file(path):
    """Flush and evict the clean page cache of one file. Returns bytes seen."""
    try:
        fd = os.open(path, os.O_RDONLY)
    except OSError:
        return 0
    try:
        st = os.fstat(fd)
        if not os.path.isfile(path):
            return 0
        # fadvise(DONTNEED) skips dirty pages, so make them clean first.
        try:
            os.fsync(fd)
        except OSError:
            pass
        if st.st_size:
            os.posix_fadvise(fd, 0, st.st_size, os.POSIX_FADV_DONTNEED)
        return st.st_size
    except OSError:
        return 0
    finally:
        os.close(fd)


def drop_path(path):
    if os.path.isdir(path):
        total = 0
        for root, _dirs, files in os.walk(path):
            for name in files:
                total += drop_file(os.path.join(root, name))
        return total
    return drop_file(path)


def main(argv):
    before = mem_current()
    total = 0
    for path in argv[1:]:
        total += drop_path(path)
    after = mem_current()
    for path in argv[1:]:
        print("dropped %s" % path)
    print("memory_current_before=%s memory_current_after=%s evicted_file_bytes=%d"
          % (before, after, total), file=sys.stderr)
    return 0


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print(__doc__.split("usage:", 1)[1], file=sys.stderr)
        raise SystemExit(2)
    raise SystemExit(main(sys.argv))
