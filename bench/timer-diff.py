#!/usr/bin/env python3
"""timer-diff.py -- paired-timer agreement statistics from one runs.csv.

Both timers are taken from the same launcher-written CLOCK_MONOTONIC stamp
(`t_introspect_ms`, `t_xdotool_ms`), so the per-run difference isolates the
timer, not the launch.  Pre-registered tolerance (Step 3b, unchanged in 3c):
mean |difference| <= 50 ms AND >= 95% of runs within 100 ms.

Uses only rows with valid=1 and warmup=0 (the same filter as analyse.py) and
reports rows where a timer found no window instead of dropping them.

    timer-diff.py results/step3c/timer-paired/runs.csv [--json out.json]
"""
import argparse
import csv
import json
import sys

import numpy as np

TOL_MEAN_ABS_MS = 50.0
TOL_WITHIN_MS = 100.0
TOL_WITHIN_FRAC = 0.95


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("csv")
    ap.add_argument("--json", default="")
    args = ap.parse_args()

    diffs, intro, xdo, missing = [], [], [], 0
    rows_total = 0
    with open(args.csv, newline="") as fh:
        for r in csv.DictReader(fh):
            rows_total += 1
            if str(r.get("valid", "")).strip() != "1":
                continue
            if str(r.get("warmup", "0") or "0").strip() == "1":
                continue
            a = str(r.get("t_introspect_ms", "")).strip()
            b = str(r.get("t_xdotool_ms", "")).strip()
            if not a or not b:
                missing += 1
                continue
            intro.append(float(a))
            xdo.append(float(b))
            diffs.append(float(b) - float(a))
    d = np.array(diffs)
    res = {
        "csv": args.csv,
        "rows_total": rows_total,
        "n": int(len(d)),
        "rows_missing_a_timer": missing,
        "introspect_mean_ms": float(np.mean(intro)) if intro else None,
        "introspect_sd_ms": float(np.std(intro, ddof=1)) if len(intro) > 1 else None,
        "xdotool_mean_ms": float(np.mean(xdo)) if xdo else None,
        "xdotool_sd_ms": float(np.std(xdo, ddof=1)) if len(xdo) > 1 else None,
        "mean_diff_ms": float(np.mean(d)) if len(d) else None,
        "sd_diff_ms": float(np.std(d, ddof=1)) if len(d) > 1 else None,
        "mean_abs_diff_ms": float(np.mean(np.abs(d))) if len(d) else None,
        "max_abs_diff_ms": float(np.max(np.abs(d))) if len(d) else None,
        "frac_within_100ms": float(np.mean(np.abs(d) <= TOL_WITHIN_MS)) if len(d) else None,
        "tolerance": {"mean_abs_ms": TOL_MEAN_ABS_MS,
                      "within_ms": TOL_WITHIN_MS,
                      "within_frac": TOL_WITHIN_FRAC},
    }
    res["pass"] = bool(
        res["mean_abs_diff_ms"] is not None
        and res["mean_abs_diff_ms"] <= TOL_MEAN_ABS_MS
        and res["frac_within_100ms"] >= TOL_WITHIN_FRAC)
    if args.json:
        with open(args.json, "w") as fh:
            json.dump(res, fh, indent=1)
    print(f"paired timers (xdotool - Introspect), n={res['n']} of "
          f"{rows_total} rows, {missing} row(s) missing a timer value")
    print(f"  Introspect {res['introspect_mean_ms']:.1f} +- "
          f"{res['introspect_sd_ms']:.1f} ms; xdotool "
          f"{res['xdotool_mean_ms']:.1f} +- {res['xdotool_sd_ms']:.1f} ms")
    print(f"  diff mean {res['mean_diff_ms']:+.1f} +- {res['sd_diff_ms']:.1f} ms; "
          f"mean |diff| {res['mean_abs_diff_ms']:.1f} ms; "
          f"max |diff| {res['max_abs_diff_ms']:.0f} ms; "
          f"{100 * res['frac_within_100ms']:.0f}% within 100 ms")
    print(f"  tolerance (mean |diff| <= {TOL_MEAN_ABS_MS:.0f} ms and >= "
          f"{100 * TOL_WITHIN_FRAC:.0f}% within {TOL_WITHIN_MS:.0f} ms): "
          f"{'PASS' if res['pass'] else 'FAIL'}")
    sys.exit(0 if res["pass"] else 1)


if __name__ == "__main__":
    main()
