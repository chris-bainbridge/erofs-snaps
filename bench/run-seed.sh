#!/bin/bash
# bench/run-seed.sh -- host driver for session S (seeding proxy).
#
# Thin wrapper: bench/run.sh carries all of the boot, gate, I/O-profile,
# RAM-storage and CSV-handling logic; --experiment seed only switches the
# in-guest runner to bench/guest-seed.py (mount all set (c) images in
# parallel, find+stat, font/icon caches, unmount; composite = a+b+c wall).
#
# usage: bench/run-seed.sh --n 30 --warmup 3 --seed 20261224 --profile nvme \
#            --storage ram --images-manifest results/stepS/images.tsv \
#            --out-root results/stepS --tag S [--configs ...] [--payloads ...]
#
# See results/stepS/PROTOCOL.md (pre-registered before any S data).
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
exec "$here/run.sh" --experiment seed "$@"
