#!/usr/bin/env python3
"""x11-poll.py -- tight-poll X11 timer for a viewable firefox toplevel.

Replaces `xdotool search --sync` as the fallback/paired timer (Step 3c).
`--sync` retries its search with a fixed 500 ms sleep:

    if (op_sync && nwindows == 0) {
      xdotool_debug(context, "No search results, still waiting...");

      /* TODO(sissel): Make this tunable */
      usleep(500000);
    }

(upstream cmd_search.c, the version Ubuntu ships as 1:3.20160805.1), so with
--sync the reported time is up to 500 ms late.  This poller runs the *same*
search predicate without --sync every --interval-ms and stamps
CLOCK_MONOTONIC immediately after the call that first finds a window, exactly
like bench/timer-poll.py does for org.gnome.Shell.Introspect.GetWindows, so
both timers are on one shared launch stamp.

It runs as the desktop user (DISPLAY/XAUTHORITY set by the caller).

Output: JSON {"found", "t_monotonic", "poll_start", "polls", "interval_ms",
"elapsed_ms", "period_ms", "display", "mechanism"} to --out.
Exit status 0 if a window was found, 1 otherwise.
"""
import argparse
import json
import os
import subprocess
import sys
import time


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--timeout", type=float, default=120.0)
    ap.add_argument("--interval-ms", type=float, default=5.0)
    ap.add_argument("--class", dest="klass", default="firefox")
    args = ap.parse_args()

    interval = args.interval_ms / 1000.0
    poll_start = time.monotonic()
    deadline = poll_start + args.timeout
    polls = 0
    found = False
    t_window = None
    while time.monotonic() < deadline:
        polls += 1
        p = subprocess.run(
            ["xdotool", "search", "--onlyvisible", "--class", args.klass],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if p.returncode == 0:
            t_window = time.monotonic()
            found = True
            break
        time.sleep(interval)
    elapsed = time.monotonic() - poll_start
    result = {
        "found": found,
        "t_monotonic": t_window,
        "poll_start": poll_start,
        "polls": polls,
        "interval_ms": args.interval_ms,
        # effective poll period, so the detection granularity is visible
        "period_ms": round(1000.0 * elapsed / polls, 2) if polls else None,
        "elapsed_ms": round(1000.0 * elapsed, 1),
        "display": os.environ.get("DISPLAY"),
        "mechanism": "xdotool search --onlyvisible --class (no --sync), "
                     "stamped in-process",
    }
    with open(args.out, "w") as fh:
        json.dump(result, fh)
    sys.exit(0 if found else 1)


main()
