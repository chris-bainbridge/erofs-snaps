#!/bin/bash
# run-set-c.sh <payload>... -- run build-set-c.sh for many payloads with a
# bounded number of concurrent jobs (default 3 on the 4-vCPU lab guest).
#
# Each payload writes /mnt/data/work/rows/<payload>.tsv and
# /mnt/data/work/joblogs/<payload>.log; a failed payload leaves a .fail
# marker next to its (possibly empty) row file.  Build times therefore
# include concurrency inflation; see the README.
set -uo pipefail
here=$(cd "$(dirname "$0")" && pwd)
JOBS=${JOBS:-3}
ROWS=${ROWS:-/mnt/data/work/rows}
LOGS=${LOGS:-/mnt/data/work/joblogs}
mkdir -p "$ROWS" "$LOGS"

for p in "$@"; do
	while (( $(jobs -rp | wc -l) >= JOBS )); do
		wait -n || true
	done
	(
		if "$here/build-set-c.sh" "$p" >"$ROWS/$p.tsv" 2>"$LOGS/$p.log"; then
			echo "done $p"
		else
			echo "FAILED $p" >&2
			: >"$ROWS/$p.tsv.fail"
		fi
	) &
done
wait
echo "all payloads finished"
