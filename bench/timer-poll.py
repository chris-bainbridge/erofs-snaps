#!/usr/bin/env python3
"""timer-poll.py -- record the CLOCK_MONOTONIC time a firefox toplevel appears.

Primary launch timer (design decision 5).  Runs as the desktop user, because
the GNOME Shell D-Bus interface is not reachable from uid 0: the session bus
refuses the EXTERNAL connection ("The connection is closed"), so the poller is
started with `su $EROFS_SNAPS_USER -c ...` before the launcher and stamps the time itself.

Mechanism: org.gnome.Shell.Introspect.GetWindows on the session bus, polled
every --interval-ms.  That method is `AccessDenied` unless the shell runs in
"unsafe mode"; bench-unsafe@snap-erofs (see bench/prep-guest.sh) sets
global.context.unsafe_mode = true from an extension's enable(), which is the
equivalent of the old org.gnome.shell `introspect` gsettings key (that key no
longer exists in GNOME 50).

Output: JSON {"found": bool, "t_monotonic": float, "poll_start": float,
              "polls": int, "windows": [...]} written to --out.
Exit status 0 if a window was found, 1 otherwise.
"""
import argparse
import json
import sys
import time

import gi

gi.require_version("Gio", "2.0")
from gi.repository import Gio, GLib

BUS = "org.gnome.Shell"
PATH = "/org/gnome/Shell/Introspect"
IFACE = "org.gnome.Shell.Introspect"
REPLY = GLib.VariantType.new("(a{ta{sv}})")


def firefox_windows(wins):
    hits = []
    for wid, props in wins.items():
        ids = " ".join(
            str(props.get(k, "")) for k in ("app-id", "wm-class", "sandboxed-app-id")
        ).lower()
        if "firefox" not in ids:
            continue
        if props.get("is-hidden", False):
            continue
        hits.append(
            {
                "id": int(wid),
                "app-id": props.get("app-id"),
                "wm-class": props.get("wm-class"),
                "title": props.get("title"),
                "width": props.get("width"),
                "height": props.get("height"),
            }
        )
    return hits


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--timeout", type=float, default=120.0)
    ap.add_argument("--interval-ms", type=float, default=5.0)
    args = ap.parse_args()

    bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
    interval = args.interval_ms / 1000.0
    poll_start = time.monotonic()
    deadline = poll_start + args.timeout
    polls = 0
    result = {"found": False, "t_monotonic": None, "poll_start": poll_start,
              "polls": 0, "windows": []}
    while time.monotonic() < deadline:
        polls += 1
        try:
            res = bus.call_sync(BUS, PATH, IFACE, "GetWindows", None, REPLY,
                                Gio.DBusCallFlags.NONE, 1000, None)
        except GLib.Error as err:
            result["error"] = err.message
            break
        hits = firefox_windows(res.unpack()[0])
        if hits:
            result.update(found=True, t_monotonic=time.monotonic(),
                          polls=polls, windows=hits)
            break
        time.sleep(interval)
    else:
        result.update(polls=polls)
    with open(args.out, "w") as fh:
        json.dump(result, fh)
    sys.exit(0 if result["found"] else 1)


main()
