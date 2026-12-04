#!/bin/bash
# sweep-parallel.sh [jobs] -- run the A9/A10 pcluster sweep with up to
# $jobs concurrent builds (mkfs.erofs is single-threaded here, so this
# uses the guest's 4 vCPUs; results are identical, only wall time drops).
# Prints the rows in job-list order.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
# shellcheck source=../arms.conf
source "$here/../arms.conf"
jobs=${1:-4}
PAYLOADS=${PAYLOADS:-"firefox gnome-core26 gtk-common-themes mesa-2604"}
WORK=${WORK:-/mnt/data/work}
list=/root/sweep-jobs.txt
: >"$list"
for name in $PAYLOADS; do
	for arm in A9 A10; do
		for p in $P_SWEEP; do
			echo "$name $arm $p" >>"$list"
		done
	done
done
xargs -P "$jobs" -n 3 "$here/build-one.sh" <"$list"
echo "sweep done" >&2
while read -r name arm p; do
	cat "$WORK/$name/log/${arm}_P${p}.row"
done <"$list"
