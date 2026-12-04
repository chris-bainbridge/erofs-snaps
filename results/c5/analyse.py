#!/usr/bin/env python3
"""analyse.py -- C.5 boot sweep analysis (pre-registered in PLAN.md).

Reads results/c5/sessions/*/runs.csv (all attempts, only valid rows count),
results/c5/sizes.tsv (C.3 build/size facts) and
results/c5/conns-smoke/<arm>.txt (Amendment-3 connection sets).

Per arm it reports median and mean with a 95% bootstrap CI (10,000
percentile resamples, fixed seed) for:

  later boot to session ready   (valid later boots, session_ready_s)
  first boot to session ready   (valid first boots, session_ready_s)
  seeded                        (valid first boots, seeded_s)
  graphical.target             (valid later boots, graphical_target_s)
  cold read seconds             (valid later boots, coldread_wall_s)
  cold read MB/s                (coldread_bytes / 1e6 / coldread_wall_s)
  SUnreclaim / MemAvailable / Cached (valid later boots, at 150 s)

and applies the Amendment-2 decision rule against V0L: Welch t-test
p<0.001 with Holm correction across V1-V5 (each metric family), Cohen
d>=0.8, >=5% faster later-boot session ready, >=15% faster first-boot
seeding, size <=110% of V0L (excl. pc-kernel), and no correctness
regression (no failed units, connection set equal to the arm's smoke set,
expected mount pattern).

usage: analyse.py [--json out.json] [--markdown]
"""
import argparse
import csv
import json
import math
import os
import random
import re
import statistics as st
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ARMS = ["V0", "V0L", "V1", "V2", "V3", "V4", "V5"]
SESSIONS = os.path.join(HERE, "sessions")
BOOTSTRAP_N = 10000
BOOTSTRAP_SEED = 424242


# ---------------------------------------------------------------- statistics
def betacf(a, b, x):
    """Continued fraction for the incomplete beta function (NR 6.4)."""
    MAXIT, EPS, FPMIN = 200, 3e-16, 1e-300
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
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < EPS:
            break
    return h


def betai(a, b, x):
    """Regularized incomplete beta I_x(a,b)."""
    if x <= 0.0:
        return 0.0
    if x >= 1.0:
        return 1.0
    lbeta = math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b)
    front = math.exp(lbeta + a * math.log(x) + b * math.log(1.0 - x))
    if x < (a + 1.0) / (a + b + 2.0):
        return front * betacf(a, b, x) / a
    return 1.0 - front * betacf(b, a, 1.0 - x) / b


def welch(x, y):
    """Welch two-sample t-test: returns t, df, two-sided p."""
    nx, ny = len(x), len(y)
    if nx < 2 or ny < 2:
        return float("nan"), float("nan"), float("nan")
    mx, my = st.mean(x), st.mean(y)
    vx, vy = st.variance(x), st.variance(y)
    se2 = vx / nx + vy / ny
    if se2 == 0:
        return float("nan"), float("nan"), 0.0 if mx == my else 1.0
    t = (mx - my) / math.sqrt(se2)
    df = se2 ** 2 / ((vx / nx) ** 2 / (nx - 1) + (vy / ny) ** 2 / (ny - 1))
    p = betai(df / 2.0, 0.5, df / (df + t * t))
    return t, df, min(1.0, p)


def cohen_d(x, y):
    nx, ny = len(x), len(y)
    if nx < 2 or ny < 2:
        return float("nan")
    sp2 = ((nx - 1) * st.variance(x) + (ny - 1) * st.variance(y)) / (nx + ny - 2)
    if sp2 <= 0:
        return float("nan")
    return (st.mean(x) - st.mean(y)) / math.sqrt(sp2)


def boot_ci(vals, stat, rng):
    if len(vals) < 2:
        return (float("nan"), float("nan"))
    n = len(vals)
    out = []
    for _ in range(BOOTSTRAP_N):
        out.append(stat([vals[rng.randrange(n)] for _ in range(n)]))
    out.sort()
    lo = out[int(0.025 * BOOTSTRAP_N)]
    hi = out[int(0.975 * BOOTSTRAP_N) - 1]
    return (lo, hi)


def holm(pvals):
    """Holm-Bonferroni adjusted p-values for a dict name->p."""
    items = sorted(pvals.items(), key=lambda kv: kv[1])
    m = len(items)
    adj, running = {}, 0.0
    for i, (name, p) in enumerate(items):
        val = min(1.0, (m - i) * p)
        running = max(running, val)
        adj[name] = running
    return adj


# ---------------------------------------------------------------- data
def load_rows():
    rows = []
    for name in sorted(os.listdir(SESSIONS)):
        d = os.path.join(SESSIONS, name)
        f = os.path.join(d, "runs.csv")
        if not os.path.isdir(d) or not os.path.isfile(f):
            continue
        # PLAN: an interrupted session is re-run from scratch; the kept
        # <session>.attempt-<utc> directory is evidence only, never data.
        # Counting it would give an arm more boots than its sessions allow.
        if ".attempt-" in name:
            continue
        with open(f) as fh:
            for r in csv.DictReader(fh):
                r["_session"] = name
                r["_dir"] = d
                rows.append(r)
    return rows


def load_plan():
    """(arm, session id) pairs from the pre-registered plan.tsv."""
    out = []
    path = os.path.join(HERE, "plan.tsv")
    with open(path) as fh:
        for line in fh:
            if line.startswith("#") or not line.strip():
                continue
            parts = line.rstrip("\n").split("\t")
            if parts[0] == "block":
                continue
            out.append((parts[2], parts[4]))
    return out


def fnum(r, key):
    try:
        return float(r.get(key) or "")
    except ValueError:
        return None


def conns_set(row):
    """Connection set of one boot row: guest probe `snap_connections` line.

    Replacement attempts live in logs/<arm>-<kind>-<index>[-rN]; the row does
    not carry the attempt tag, so match the boot.json whose session_ready_s
    equals the CSV row's (to 0.01 s) and fall back to the probe log there.
    """
    import glob
    d0 = row["_dir"]
    pats = os.path.join(d0, "logs", "%s-%s-%s*" % (row["variant"], row["kind"], row["index"]))
    want = fnum(row, "session_ready_s")
    for d in sorted(glob.glob(pats)):
        bjson = os.path.join(d, "boot.json")
        if not os.path.isfile(bjson):
            continue
        try:
            with open(bjson) as fh:
                b = json.load(fh)
        except Exception:
            continue
        got = b.get("session_ready_s")
        if want is not None and got is not None and abs(float(got) - want) > 0.01:
            continue
        s = ((b.get("guest") or {}).get("plain") or {}).get("snap_connections")
        if s:
            return frozenset(s.split(","))
        base = os.path.basename(d)
        stem = re.sub(r"-r[0-9]+$", "", base)
        for name in (base + "-probe.log", stem + "-probe.log"):
            plog = os.path.join(d, name)
            if not os.path.isfile(plog):
                continue
            for line in open(plog, errors="replace"):
                if "UCD snap_connections " in line:
                    return frozenset(line.split("UCD snap_connections ", 1)[1].strip().split(","))
    return frozenset()


def load_smoke_conns():
    out = {}
    d = os.path.join(HERE, "conns-smoke")
    for arm in ARMS:
        f = os.path.join(d, arm + ".txt")
        if os.path.isfile(f):
            out[arm] = frozenset(x for x in open(f).read().split() if x)
    return out


def load_sizes():
    out = {}
    f = os.path.join(HERE, "sizes.tsv")
    if os.path.isfile(f):
        with open(f) as fh:
            for line in fh:
                if line.startswith("#") or not line.strip():
                    continue
                parts = line.rstrip("\n").split("\t")
                out[parts[0]] = {
                    "arm": parts[0], "flags": parts[1], "seed_bytes": int(parts[2]),
                    "seed_excl_kernel": int(parts[3]), "pct_v0l": float(parts[4]),
                    "convert_s": parts[5], "mkfs16_s": parts[6], "mkfs4_s": parts[7],
                    "build_s": parts[8], "master_sha256": parts[9],
                }
    return out


def boot_metrics(rows):
    """arm -> metric -> list of values (valid boots only)."""
    m = {}
    for r in rows:
        arm = r["variant"]
        m.setdefault(arm, {})
        if r["valid"] != "1":
            continue
        kind = r["kind"]
        d = m[arm]
        if kind == "later":
            d.setdefault("later_session", []).append(fnum(r, "session_ready_s"))
            d.setdefault("graphical", []).append(fnum(r, "graphical_target_s"))
            d.setdefault("coldread_s", []).append(fnum(r, "coldread_wall_s"))
            b, w = fnum(r, "coldread_bytes"), fnum(r, "coldread_wall_s")
            if b and w:
                d.setdefault("coldread_mbs", []).append(b / 1e6 / w)
            d.setdefault("sunreclaim", []).append(fnum(r, "sunreclaim_kb"))
            d.setdefault("memavail", []).append(fnum(r, "memavail_kb"))
            d.setdefault("cached", []).append(fnum(r, "cached_kb"))
        elif kind == "first":
            d.setdefault("first_session", []).append(fnum(r, "session_ready_s"))
            d.setdefault("seeded", []).append(fnum(r, "seeded_s"))
            d.setdefault("seed_runtime", []).append(seed_runtime(r))
    for arm in m:
        for k in list(m[arm]):
            m[arm][k] = [v for v in m[arm][k] if v is not None]
    return m


def seed_runtime(row):
    """snapd.seeded.service runtime (s), secondary seeding metric.

    The probe logs the service's kernel timestamps: `UCD seedsvc
    [start] ... Starting snapd.seeded.service ... |[finish] ... Finished`.
    The pre-registered `seeded_s` is the marker's time from qemu start; this
    is the service's own runtime, which excludes the pre-start boot.
    """
    line = probe_text(row, "UCD seedsvc")
    if not line:
        return None
    # Anchor on the kernel timestamp that precedes each systemd message:
    # "[   12.44] core-desktop systemd[1]: Starting snapd.seeded...".
    pat = r"\[\s*([0-9.]+)\]\s+\S+\s+systemd\[1\]: %s snapd\.seeded"
    m1 = re.search(pat % "Starting", line)
    m2 = re.search(pat % "Finished", line)
    if not m1 or not m2:
        return None
    try:
        return float(m2.group(1)) - float(m1.group(1))
    except ValueError:
        return None


def probe_text(row, prefix):
    """The probe line starting with `prefix` for the boot this row recorded."""
    import glob
    d0 = row["_dir"]
    pats = os.path.join(d0, "logs", "%s-%s-%s*" % (row["variant"], row["kind"], row["index"]))
    want = fnum(row, "session_ready_s")
    for d in sorted(glob.glob(pats)):
        bjson = os.path.join(d, "boot.json")
        if not os.path.isfile(bjson):
            continue
        try:
            with open(bjson) as fh:
                b = json.load(fh)
        except Exception:
            continue
        got = b.get("session_ready_s")
        if want is not None and got is not None and abs(float(got) - want) > 0.01:
            continue
        # A replacement-attempt directory (`<tag>-r2/`) keeps the original
        # boot tag in its file names, so try both stems.
        base = os.path.basename(d)
        stem = re.sub(r"-r[0-9]+$", "", base)
        for name in (base + "-probe.log", stem + "-probe.log"):
            plog = os.path.join(d, name)
            if not os.path.isfile(plog):
                continue
            for line in open(plog, errors="replace"):
                if prefix in line:
                    return line
    return ""


METRICS = [
    ("later_session", "later boot session ready (s)"),
    ("first_session", "first boot session ready (s)"),
    ("seeded", "first boot snapd.seeded marker from qemu start (s)"),
    ("seed_runtime", "first boot snapd.seeded service runtime (s)"),
    ("graphical", "later boot graphical.target (s)"),
    ("coldread_s", "cold read wall (s)"),
    ("coldread_mbs", "cold read (MB/s)"),
    ("sunreclaim", "SUnreclaim (kB)"),
    ("memavail", "MemAvailable (kB)"),
    ("cached", "Cached (kB)"),
]

EXPECTED_MOUNTS = {
    "V0": (30, 0), "V0L": (30, 0), "V1": (30, 0),
    "V2": (2, 28), "V3": (2, 28), "V4": (2, 28), "V5": (2, 28),
}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--json")
    ap.add_argument("--markdown", action="store_true")
    args = ap.parse_args()
    rng = random.Random(BOOTSTRAP_SEED)

    rows = load_rows()
    sizes = load_sizes()
    smoke = load_smoke_conns()
    met = boot_metrics(rows)

    result = {"arms": {}, "counts": {}, "decision": {}, "correctness": {}}

    # counts per arm: take the session list from the pre-registered plan.tsv,
    # not from the directories that happen to exist, so a superseded
    # .attempt-* directory can never add a session or a boot.
    plan = load_plan()
    for arm in ARMS:
        srows = [r for r in rows if r["variant"] == arm]
        valid_boots = sum(1 for r in srows if r["valid"] == "1")
        invalid_boots = len(srows) - valid_boots
        complete = missing = 0
        for parm, name in plan:
            if parm != arm:
                continue
            if os.path.isfile(os.path.join(SESSIONS, name, "COMPLETE")):
                complete += 1
            else:
                missing += 1
        result["counts"][arm] = {
            "sessions_complete": complete, "sessions_missing": missing,
            "valid_boots": valid_boots, "invalid_boots": invalid_boots,
            "first": sum(1 for r in srows if r["kind"] == "first" and r["valid"] == "1"),
            "later": sum(1 for r in srows if r["kind"] == "later" and r["valid"] == "1"),
        }

    # per-arm metric summaries
    for arm in ARMS:
        if arm not in met:
            continue
        a = {}
        for key, label in METRICS:
            vals = met[arm].get(key, [])
            if not vals:
                a[key] = {"n": 0}
                continue
            a[key] = {
                "n": len(vals),
                "median": st.median(vals),
                "mean": st.mean(vals),
                "sd": st.stdev(vals) if len(vals) > 1 else 0.0,
                "mean_ci": boot_ci(vals, st.mean, rng),
                "median_ci": boot_ci(vals, st.median, rng),
            }
        result["arms"][arm] = a

    # correctness per arm (valid boots)
    for arm in ARMS:
        srows = [r for r in rows if r["variant"] == arm and r["valid"] == "1"]
        failed = [r for r in srows if (r.get("failed_units") or "").strip()]
        exp_sq, exp_er = EXPECTED_MOUNTS[arm]
        bad_mounts = [r for r in srows
                      if (r.get("mounts_squashfs") or "") != str(exp_sq)
                      or (r.get("mounts_erofs") or "") != str(exp_er)]
        conn_mismatch = []
        ref = smoke.get(arm)
        if ref:
            for r in srows:
                cs = conns_set(r)
                if cs != ref:
                    conn_mismatch.append((r["_session"], r["kind"], r["index"], len(cs), len(ref)))
        result["correctness"][arm] = {
            "valid_boots": len(srows),
            "failed_units_boots": len(failed),
            "mount_pattern_violations": len(bad_mounts),
            "conn_set_size": len(ref) if ref else None,
            "conn_mismatch_boots": conn_mismatch,
        }

    # decision rule
    decisions = {}
    base_later = met.get("V0L", {}).get("later_session", [])
    base_first = met.get("V0L", {}).get("seeded", [])
    # Cluster level (secondary, not the pre-registered test): the two later
    # boots on one overlay are not independent observations.  Average them
    # per session and run Welch on the session means, Holm across V1-V5.
    clusters = {}
    for r in rows:
        if r["valid"] != "1" or r["kind"] != "later":
            continue
        v = fnum(r, "session_ready_s")
        if v is not None:
            clusters.setdefault(r["variant"], {}).setdefault(r["_session"], []).append(v)
    cluster_means = {
        a: [st.mean(vs) for vs in per.values() if vs] for a, per in clusters.items()
    }
    base_cluster = cluster_means.get("V0L", [])
    p_cluster = {}
    for arm in ["V1", "V2", "V3", "V4", "V5"]:
        x = cluster_means.get(arm, [])
        if len(x) >= 2 and len(base_cluster) >= 2:
            p_cluster[arm] = welch(x, base_cluster)[2]
    adj_cluster = holm({k: v for k, v in p_cluster.items() if not math.isnan(v)})

    p_later, p_first = {}, {}
    for arm in ["V1", "V2", "V3", "V4", "V5"]:
        x = met.get(arm, {}).get("later_session", [])
        y = met.get(arm, {}).get("seeded", [])
        if len(x) >= 2 and len(base_later) >= 2:
            p_later[arm] = welch(x, base_later)[2]
        if len(y) >= 2 and len(base_first) >= 2:
            p_first[arm] = welch(y, base_first)[2]
    adj_later = holm({k: v for k, v in p_later.items() if not math.isnan(v)})
    adj_first = holm({k: v for k, v in p_first.items() if not math.isnan(v)})
    for arm in ["V1", "V2", "V3", "V4", "V5"]:
        x = met.get(arm, {}).get("later_session", [])
        y = met.get(arm, {}).get("seeded", [])
        sz = sizes.get(arm, {}).get("pct_v0l")
        rel_later = (st.mean(x) / st.mean(base_later) - 1.0) if x and base_later else float("nan")
        rel_seed = (st.mean(y) / st.mean(base_first) - 1.0) if y and base_first else float("nan")
        corr = result["correctness"].get(arm, {})
        no_corr = (corr.get("failed_units_boots", 1) == 0
                   and corr.get("mount_pattern_violations", 1) == 0
                   and not corr.get("conn_mismatch_boots"))
        d = {
            "welch_p_later": p_later.get(arm),
            "welch_p_seeded": p_first.get(arm),
            "holm_p_later": adj_later.get(arm),
            "holm_p_seeded": adj_first.get(arm),
            "cohen_d_later": cohen_d(x, base_later) if x else None,
            "cohen_d_seeded": cohen_d(y, base_first) if y else None,
            "cluster_n_later": len(cluster_means.get(arm, [])),
            "cluster_p_later": p_cluster.get(arm),
            "cluster_holm_p_later": adj_cluster.get(arm),
            "later_rel": rel_later, "seed_rel": rel_seed,
            "size_pct_v0l": sz, "no_correctness_regression": no_corr,
        }
        checks = {
            "boot_5pct_faster": bool(x and base_later and rel_later <= -0.05),
            "seed_15pct_faster": bool(y and base_first and rel_seed <= -0.15),
            "p_later": bool(d["holm_p_later"] is not None and d["holm_p_later"] < 0.001),
            "p_seeded": bool(d["holm_p_seeded"] is not None and d["holm_p_seeded"] < 0.001),
            "d_ge_0.8": bool((d["cohen_d_later"] is not None and d["cohen_d_later"] <= -0.8)
                             and (d["cohen_d_seeded"] is not None and d["cohen_d_seeded"] <= -0.8)),
            "size_le_110": bool(sz is not None and sz <= 110.0),
            "no_corr": no_corr,
        }
        d["checks"] = checks
        d["migrate"] = all(checks.values())
        decisions[arm] = d
    result["decision"] = decisions

    text = json.dumps(result, indent=1, default=str)
    if args.json:
        with open(args.json, "w") as fh:
            fh.write(text + "\n")
    print(json.dumps(result["counts"], indent=1))
    for arm in ARMS:
        a = result["arms"].get(arm)
        if not a:
            continue
        print("\n%s" % arm)
        for key, label in METRICS:
            x = a.get(key, {})
            if not x.get("n"):
                continue
            print("  %-32s n=%2d median=%10.2f [%10.2f,%10.2f] mean=%10.2f [%10.2f,%10.2f]" % (
                label, x["n"], x["median"], x["median_ci"][0], x["median_ci"][1],
                x["mean"], x["mean_ci"][0], x["mean_ci"][1]))
    print("\ndecision vs V0L")
    for arm, d in decisions.items():
        print("  %-3s rel_later=%+.1f%% rel_seed=%+.1f%% holm_p=%s/%s d=%s/%s size=%s%% "
              "cluster_n=%d cluster_holm_p=%s migrate=%s" % (
                  arm, 100 * d["later_rel"], 100 * d["seed_rel"],
                  fmt(d["holm_p_later"]), fmt(d["holm_p_seeded"]),
                  fmt(d["cohen_d_later"]), fmt(d["cohen_d_seeded"]),
                  d["size_pct_v0l"], d["cluster_n_later"],
                  fmt(d["cluster_holm_p_later"]), d["migrate"]))
    return 0


def fmt(v):
    return "nan" if v is None else "%.2g" % v


if __name__ == "__main__":
    sys.exit(main())
