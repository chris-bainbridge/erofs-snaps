#!/bin/bash
# guest-launch.sh <stamp-file> <profile> -- exec'd inside the run scope.
#
# Writes the CLOCK_MONOTONIC start stamp (ns) and the cgroup path of the run
# immediately before exec'ing the launcher, so launch_ms measured by the
# poller does not include systemd-run/scope-creation overhead:
#
#   launch_ms = (t_first_window - stamp) * 1000
#
# Both clocks are CLOCK_MONOTONIC of the same boot.
set -euo pipefail
stamp=$1
profile=$2
python3 -c 'import sys, time; open(sys.argv[1], "w").write("%d" % time.monotonic_ns())' "$stamp"
cat /proc/self/cgroup >"$stamp.cgroup"
exec snap run firefox --new-instance --profile "$profile" about:blank
