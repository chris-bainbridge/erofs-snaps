#!/usr/bin/env python3
"""analyse.py -- C.7 IoT check analysis (descriptive guideline, no rule).

Reads results/c7/sessions/*/runs.csv and sizes.tsv.  For each arm and metric
reports the median and a 95% percentile bootstrap CI (10,000 resamples, seed
424242); for zstd vs xz it reports the % change of the medians, Welch's
two-sample t statistic and two-sided p.  Nothing here is a decision rule.

Metrics: first-boot ssh-ready, first-boot seeded, later-boot ssh-ready,
MemAvailable/SUnreclaim/Cached/MemTotal at ssh-ready+150 s, seed partition
used bytes.  Only valid boots (valid=1) are used; the validity counts and any
MISSING slots are reported as-is.
"""
import argparse
import csv
import glob
import json
import math
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
SESSIONS = os.path.join(HERE, "sessions")
ARMS = ["IoT-xz", "IoT-zstd"]

METRICS = [
    ("first_ssh_s", "first", "ssh_ready_s"),
    ("seeded_s", "first", "seeded_s"),
    ("later_ssh_s", "later", "ssh_ready_s"),
    ("memavail_kb", None, "memavail_kb"),
    ("sunreclaim_kb", None, "sunreclaim_kb"),
    ("cached_kb", None, "cached_kb"),
    ("memtotal_kb", None, "memtotal_kb"),
    ("seed_used_bytes", "later", "seed_used_bytes"),
]


def betacf(a, b, x):
    MAXIT, EPS, FPMIN = 200, 3e-14, 1e-300
    qab, qap, qam = a + b, a + 1.0, a - 1.0
    c = 1.0
    d = 1.0 - qab * x / qap
    if abs(d) < FPMIN:
        d = FPMIN
    d = 1.0 / d
    h = d
    for m in range(1, MAXIT + 1):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + aa * d
        if abs(d) < FPMIN:
            d = FPMIN
        c = 1.0 + aa / c
        if abs(c) < FPMIN:
            c = FPMIN
        d = 1.0 / d
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + aa * d
        if abs(d) < FPMIN:
            d = FPMIN
        c = 1.0 + aa / c
        if abs(c) < FPMIN:
            c = FPMIN
        d = 1.0 / d
        de = d * c
        h *= de
        if abs(de - 1.0) < EPS:
            break
    return h


def betai(a, b, x):
    if x <= 0.0:
        return 0.0
    if x >= 1.0:
        return 1.0
    lb = (math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b)
          + a * math.log(x) + b * math.log(1.0 - x))
    if x < (a + 1.0) / (a + b + 2.0):
        return math.exp(lb) * betacf(a, b, x) / a
    return 1.0 - math.exp(lb) * betacf(b, a, 1.0 - x) / b


def welch(x, y):
    nx, ny = len(x), len(y)
    if nx < 2 or ny < 2:
        return None, None
    vx, vy = np.var(x, ddof=1), np.var(y, ddof=1)
    se2 = vx / nx + vy / ny
    if se2 == 0:
        return None, None
    t = (np.mean(x) - np.mean(y)) / math.sqrt(se2)
    df = se2**2 / ((vx / nx)**2 / (nx - 1) + (vy / ny)**2 / (ny - 1))
    p = betai(df / 2.0, 0.5, df / (df + t * t))
    return t, p


def boot(vals, rng, n=10000):
    vals = np.asarray(vals, float)
    if len(vals) == 0:
        return None, None, None
    med = float(np.median(vals))
    if len(vals) == 1:
        return med, med, med
    idx = rng.integers(0, len(vals), size=(n, len(vals)))
    meds = np.median(vals[idx], axis=1)
    return med, float(np.percentile(meds, 2.5)), float(np.percentile(meds, 97.5))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", default=os.path.join(HERE, "analysis.json"))
    ap.add_argument("--markdown", action="store_true")
    args = ap.parse_args()

    rows = []
    for path in sorted(glob.glob(os.path.join(SESSIONS, "*", "runs.csv"))):
        with open(path) as fh:
            rows.extend(csv.DictReader(fh))
    valid = [r for r in rows if r["valid"] == "1"]
    rng = np.random.default_rng(424242)
    out = {"boots": len(rows), "valid": len(valid),
           "invalid": len(rows) - len(valid), "arms": {},
           "sessions": {}, "inv": {}}
    for arm in ARMS:
        ar = [r for r in valid if r["arm"] == arm]
        d = {}
        for name, kind, field in METRICS:
            vals = [float(r[field]) for r in ar
                    if (kind is None or r["kind"] == kind)
                    and r[field] not in ("", None)]
            med, lo, hi = boot(vals, rng)
            d[name] = {"n": len(vals), "median": med, "ci95": [lo, hi],
                       "values": vals}
        out["arms"][arm] = d
        for kind in ("first", "later"):
            for idx in (1, 2):
                key = "%s-%s-%d" % (arm, kind, idx)
                rr = [r for r in rows if r["arm"] == arm and
                      r["kind"] == kind and r["index"] == str(idx)]
                out["inv"][key] = {
                    "rows": len(rr),
                    "valid_last": rr[-1]["valid"] if rr else None,
                    "reasons": rr[-1]["reasons"] if rr else "absent",
                    "conns_match": [r["conns_match"] for r in rr],
                }
        for r in rows:
            if r["arm"] == arm:
                out["sessions"].setdefault(r["sid"], {"status": None})
    for sid in os.listdir(SESSIONS):
        p = os.path.join(SESSIONS, sid)
        if os.path.isdir(p):
            if os.path.exists(os.path.join(p, "COMPLETE")):
                out["sessions"][sid]["status"] = "COMPLETE"
            elif os.path.exists(os.path.join(p, "MISSING")):
                out["sessions"][sid]["status"] = "MISSING"
    # size facts
    sizes = {}
    with open(os.path.join(HERE, "sizes.tsv")) as fh:
        for r in csv.DictReader(fh, delimiter="\t"):
            sizes[r["arm"]] = r
    out["sizes"] = sizes

    # zstd vs xz comparisons
    comp = {}
    for name, _kind, _f in METRICS:
        x = out["arms"]["IoT-xz"][name]["values"]
        y = out["arms"]["IoT-zstd"][name]["values"]
        t, p = welch(x, y)
        mx = out["arms"]["IoT-xz"][name]["median"]
        my = out["arms"]["IoT-zstd"][name]["median"]
        comp[name] = {
            "median_xz": mx, "median_zstd": my,
            "pct_change_zstd_vs_xz": (None if not mx else
                                      100.0 * (my - mx) / mx),
            "welch_t": t, "welch_p": p,
        }
    out["comparison"] = comp
    with open(args.json, "w") as fh:
        json.dump(out, fh, indent=1)

    if args.markdown:
        print("| metric | IoT-xz median [95% CI] (n) | IoT-zstd median [95% CI] (n) | zstd vs xz | Welch p |")
        print("|---|---|---|---|---|")
        for name, _k, _f in METRICS:
            a = out["arms"]["IoT-xz"][name]
            b = out["arms"]["IoT-zstd"][name]
            c = comp[name]
            def fmt(x):
                if x["median"] is None:
                    return "-"
                return "%.3f [%.3f, %.3f]" % (x["median"], x["ci95"][0],
                                              x["ci95"][1])
            pct = ("-" if c["pct_change_zstd_vs_xz"] is None else
                   "%+.1f%%" % c["pct_change_zstd_vs_xz"])
            p = ("-" if c["welch_p"] is None else "%.3g" % c["welch_p"])
            print("| %s | %s (%d) | %s (%d) | %s | %s |"
                  % (name, fmt(a), a["n"], fmt(b), b["n"], pct, p))
    print(json.dumps({"boots": out["boots"], "valid": out["valid"],
                      "invalid": out["invalid"]}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
