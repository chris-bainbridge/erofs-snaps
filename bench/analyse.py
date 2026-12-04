#!/usr/bin/env python3
"""analyse.py -- statistics for the launch-timing CSVs (Step 3b).

Input: one or more runs.csv files (multiple files are concatenated, so a
series of sessions can be analysed as one set).  Uses only rows with
valid=1 and warmup=0 -- both are pre-declared flags recorded at capture
time, never post-hoc selections.

Reported per arm: N, mean, SD, median, IQR, p95, p99, Shapiro-Wilk p.
Per comparison against the control arm:
  * Welch t-test (pre-registered test) and Mann-Whitney U (robustness)
  * Cohen's d with pooled SD
  * mean difference in ms and % of the control mean
  * bootstrap 95% CI of the ratio of means (10,000 resamples, fixed seed)
  * Holm-adjusted Welch p across all comparisons of this run
Power (two-sample Welch, equal n, equal SD):
  ncp delta = |mu1 - mu2| / (sigma * sqrt(2/n)), df = 2*(n-1),
  power = 1 - F_nct(t_crit; df, delta) + F_nct(-t_crit; df, delta),
  t_crit = F_t^-1(1 - alpha/2; df).
  Reported: the per-arm N for 80% power to detect a 10% mean difference at
  two-sided alpha=0.001, and the power achieved at a given N.
Also reported: OLS drift of launch_ms on the within-set order index (slope
ms/run, p), overall and per arm, to test whether the within-session drift
survived the Step 3b noise reduction.

Step 3d adds --tost-margin M (equivalence testing, results/step3d/PROTOCOL.md):
per comparison of arm/control, the percentile bootstrap CI of the ratio of
means at level 1-2*alpha_tost (alpha_tost=0.05 -> a 90% CI, 10,000 resamples,
fixed seed 20261201, arms resampled independently) and the parametric TOST
(two one-sided Welch tests against the bounds 1-+M times the control mean).
An A/A null passes the pre-registered Step 3d criterion iff Welch p > 0.05
AND that 90% ratio CI lies entirely within [1-M, 1+M]; the parametric TOST p
is printed as a cross-check.

Needs numpy and scipy (a venv is fine; see results/step3b/PROTOCOL.md).
"""
import argparse
import csv
import json
import sys

import numpy as np
from scipy import stats

DEFAULT_SEED = 20261129
DEFAULT_TOST_SEED = 20261201
S_EROFS_FAMILY = ["A6", "A6-file", "A9", "A9-file", "AH", "AH-file"]


def load_rows(paths):
    rows = []
    for path in paths:
        with open(path, newline="") as fh:
            for r in csv.DictReader(fh):
                r["_file"] = path
                rows.append(r)
    return rows


def select(rows, warmup_col=True, valid_only=True, metric="launch_ms"):
    """Pre-declared filter: valid runs only, warm-up rows excluded."""
    out = []
    for r in rows:
        if valid_only and str(r.get("valid", "")).strip() != "1":
            continue
        if warmup_col and str(r.get("warmup", "0") or "0").strip() == "1":
            continue
        if not str(r.get(metric, "")).strip():
            continue
        out.append(r)
    return out


def guard_profiles(rows):
    profiles = {str(r.get("profile", "") or "").strip() for r in rows}
    profiles.discard("")
    if len(profiles) > 1:
        raise SystemExit(f"refusing to mix I/O profiles in one analysis: "
                         f"{sorted(profiles)} (separate CSVs per profile)")


def values(rows, arm, metric="launch_ms"):
    return np.array([float(r[metric]) for r in rows if r["arm"] == arm])


def describe(x):
    if len(x) == 0:
        return {"n": 0}
    q1, q3 = np.percentile(x, [25, 75])
    out = {
        "n": int(len(x)),
        "mean": float(np.mean(x)),
        "sd": float(np.std(x, ddof=1)) if len(x) > 1 else float("nan"),
        "median": float(np.median(x)),
        "iqr": float(q3 - q1),
        "p95": float(np.percentile(x, 95)),
        "p99": float(np.percentile(x, 99)),
    }
    if len(x) >= 3:
        out["shapiro_p"] = float(stats.shapiro(x).pvalue)
    else:
        out["shapiro_p"] = float("nan")
    out["cv_pct"] = (100.0 * out["sd"] / out["mean"]) if out["mean"] else float("nan")
    return out


def cohens_d(a, b):
    """d = (mean(a) - mean(b)) / pooled SD."""
    na, nb = len(a), len(b)
    if na < 2 or nb < 2:
        return float("nan")
    sp = np.sqrt(((na - 1) * np.var(a, ddof=1) +
                  (nb - 1) * np.var(b, ddof=1)) / (na + nb - 2))
    return float((np.mean(a) - np.mean(b)) / sp) if sp else float("nan")


def bootstrap_ratio_ci(a, b, reps=10000, seed=DEFAULT_SEED, level=0.95):
    """95% CI of mean(a)/mean(b) by percentile bootstrap."""
    rng = np.random.default_rng(seed)
    ra = rng.choice(a, size=(reps, len(a)), replace=True).mean(axis=1)
    rb = rng.choice(b, size=(reps, len(b)), replace=True).mean(axis=1)
    ratios = ra / rb
    lo, hi = np.percentile(ratios, [100 * (1 - level) / 2,
                                    100 * (1 + level) / 2])
    return float(lo), float(hi), float(np.mean(a) / np.mean(b))


def tost(a, b, margin=0.03, alpha=0.05, reps=10000, seed=DEFAULT_TOST_SEED):
    """TOST equivalence of mean(a)/mean(b) within [1-margin, 1+margin].

    Equivalence testing, as pre-registered for Step 3d:
      * bootstrap: percentile CI of the ratio of means at level 1-2*alpha
        (0.90 for alpha=0.05), 10,000 resamples, each arm resampled
        independently, fixed seed (default 20261201);
      * parametric: two one-sided Welch tests against the bounds
        (1-margin)*mean(b) and (1+margin)*mean(b) on mean(a).
    Equivalent iff the CI is inside the bounds and the TOST p < alpha.
    """
    xa = np.asarray(a, dtype=float)
    xb = np.asarray(b, dtype=float)
    if len(xa) < 2 or len(xb) < 2:
        return {"error": "fewer than 2 runs in an arm"}
    lo, hi, ratio = bootstrap_ratio_ci(xa, xb, reps=reps, seed=seed,
                                       level=1.0 - 2.0 * alpha)
    mb = float(np.mean(xb))
    diff = float(np.mean(xa) - mb)
    lower_diff = (1.0 - margin) * mb - mb
    upper_diff = (1.0 + margin) * mb - mb
    va = np.var(xa, ddof=1) / len(xa)
    vb = np.var(xb, ddof=1) / len(xb)
    se = float(np.sqrt(va + vb))
    df = (va + vb) ** 2 / (va ** 2 / (len(xa) - 1) + vb ** 2 / (len(xb) - 1))
    if se == 0:
        p_lower = 0.0 if diff > lower_diff else 1.0
        p_upper = 0.0 if diff < upper_diff else 1.0
    else:
        # H0_lower: mean(a) <= (1-margin)*mean(b); H0_upper: >= (1+margin)*mean(b)
        p_lower = float(stats.t.sf((diff - lower_diff) / se, df))
        p_upper = float(stats.t.sf((upper_diff - diff) / se, df))
    p_tost = max(p_lower, p_upper)
    return {
        "margin": margin,
        "alpha": alpha,
        "reps": reps,
        "seed": seed,
        "ratio": ratio,
        "ratio_ci": [lo, hi],
        "ci_level": 1.0 - 2.0 * alpha,
        "bounds": [1.0 - margin, 1.0 + margin],
        "ci_within_bounds": bool(lo >= 1.0 - margin and hi <= 1.0 + margin),
        "p_lower": p_lower,
        "p_upper": p_upper,
        "p_tost": p_tost,
        "tost_pass": bool(p_tost < alpha),
        "equivalent": bool(lo >= 1.0 - margin and hi <= 1.0 + margin
                           and p_tost < alpha),
        "se_ms": se,
        "df": float(df),
    }


def null_pass_probability(sd_a, sd_b, n, mean, margin=0.03, alpha=0.05,
                          sims=10000, reps=2000, seed=DEFAULT_TOST_SEED):
    """Simulated probability that a TRUE NULL passes the equivalence criterion.

    Normal model, Step 3e pre-registration: `sims` simulations; each draws n
    values per arm from N(mean, sd_arm) -- equal means, so the true ratio is
    exactly 1 -- and applies the pre-registered criterion unchanged: Welch
    two-sided p > alpha AND the (1-2*alpha) percentile bootstrap CI of the
    ratio of means inside [1-margin, 1+margin], each arm resampled
    independently.  The bootstrap uses `reps` resamples per simulation (2,000
    by default; 10,000 x 10,000 x 2n draws would be ~10^10 values, and the
    resampled mean is smooth enough that 2,000 gives a probability estimate
    stable to ~0.005 at 10,000 simulations).

    `mean` is required and must be the observed scale of the session (the
    control-arm mean): the criterion is on the RATIO of means, so the SDs
    enter only through each arm's CV = sd/mean.  Simulating at a mean the
    session did not have rescales those CVs and gives the wrong pass
    probability (the old default of 1000.0 reported 0.646 for the Step 3e
    session, whose control mean is 1852.7 ms; the correct value is ~0.95).
    """
    rng = np.random.default_rng(seed)
    passes = 0
    for _ in range(sims):
        xa = rng.normal(mean, sd_a, n)
        xb = rng.normal(mean, sd_b, n)
        if stats.ttest_ind(xa, xb, equal_var=False).pvalue <= alpha:
            continue
        ia = rng.integers(0, n, size=(reps, n))
        ib = rng.integers(0, n, size=(reps, n))
        ratios = xa[ia].mean(axis=1) / xb[ib].mean(axis=1)
        lo, hi = np.percentile(ratios, [100 * alpha, 100 * (1 - alpha)])
        if lo >= 1.0 - margin and hi <= 1.0 + margin:
            passes += 1
    return {
        "sims": sims,
        "reps": reps,
        "seed": seed,
        "n_per_arm": n,
        "sd_a_ms": float(sd_a),
        "sd_b_ms": float(sd_b),
        "mean_ms": float(mean),
        "margin": margin,
        "alpha": alpha,
        "pass_prob": passes / sims,
        "passes": passes,
        "model": "normal, equal means (true ratio 1), observed per-arm SDs, "
                 "criterion = Welch p > alpha AND 90% bootstrap CI of the "
                 "ratio of means inside [1-margin, 1+margin]",
    }


def holm(pvals):
    """Holm step-down adjusted p-values (same order as input)."""
    m = len(pvals)
    order = sorted(range(m), key=lambda i: pvals[i])
    adj = [0.0] * m
    running = 0.0
    for rank, i in enumerate(order):
        val = (m - rank) * pvals[i]
        running = max(running, val)
        adj[i] = min(1.0, running)
    return adj


def welch_power(delta, sd, n, alpha=0.001):
    """Power of a two-sided Welch t-test, equal n and equal SD.

    ncp delta_nc = |delta| / (sd * sqrt(2/n)); df = 2*(n-1);
    power = P(T' > t_crit) + P(T' < -t_crit), T' ~ noncentral t(df, delta_nc).

    The lower tail is evaluated as sf(t_crit; df, -delta_nc): scipy's
    nct.cdf(-t, df, nc) returns nan for large noncentrality (e.g. df=58,
    nc=10), which would turn a power of ~1 into nan.  Both forms agree
    wherever the direct one is finite (see test_analyse.py).
    """
    if n < 2 or not sd or sd <= 0:
        return float("nan")
    df = 2 * (n - 1)
    t_crit = stats.t.ppf(1 - alpha / 2, df)
    nc = abs(delta) / (sd * np.sqrt(2.0 / n))
    upper = stats.nct.sf(t_crit, df, nc)
    lower = stats.nct.sf(t_crit, df, -nc)
    return float(upper + lower)


def n_for_power(delta, sd, power=0.8, alpha=0.001, nmax=100000):
    """Smallest per-arm n reaching the target power (linear scan)."""
    if not np.isfinite(delta) or not np.isfinite(sd) or sd <= 0:
        return None
    for n in range(2, nmax + 1):
        if welch_power(delta, sd, n, alpha) >= power:
            return n
    return None


def drift(rows, arm=None, metric="launch_ms"):
    """OLS of the metric on the order index (1-based run number)."""
    sel = [r for r in rows if arm is None or r["arm"] == arm]
    if len(sel) < 4:
        return None
    x = np.array([float(r["run"]) for r in sel])
    y = np.array([float(r[metric]) for r in sel])
    res = stats.linregress(x, y)
    return {"arm": arm or "all", "n": int(len(x)), "slope_ms_per_run":
            float(res.slope), "p": float(res.pvalue),
            "r2": float(res.rvalue ** 2)}


def invalid_summary(rows):
    """Count kept-but-excluded rows by reason (Step 3c reporting)."""
    counts = {}
    contention = 0
    warmup = 0
    for r in rows:
        if str(r.get("warmup", "0") or "0").strip() == "1":
            warmup += 1
        if str(r.get("valid", "")).strip() == "1":
            continue
        reasons = normalized_invalid_reasons(r.get("invalid_reason"))
        for reason in reasons:
            counts[reason] = counts.get(reason, 0) + 1
        if any("contention" in reason for reason in reasons):
            contention += 1
    return {"invalid_reasons": counts, "contention_rows": contention,
            "warmup_rows": warmup}


def normalized_invalid_reasons(raw):
    """Collapse per-run guard details into stable reason categories.

    The raw CSV retains exact values (e.g. nonresident page counts); reports
    count each category once per row, even when several details of one reason
    are present.
    """
    tokens = [x.strip() for x in str(raw or "").split(";") if x.strip()]
    if not tokens:
        return ["unspecified"]
    out = set()
    for token in tokens:
        if token.startswith("swap-") or token == "swap":
            out.add("swap")
        elif token.startswith("contention-steal"):
            out.add("contention-steal")
        elif token.startswith("contention-host-busy"):
            out.add("contention-host-busy")
        elif token.startswith("contention"):
            out.add("contention")
        elif token == "cotenant":
            out.add("cotenant")
        else:
            out.add(token)
    return sorted(out)


def analyse(paths, control, arms, alpha=0.001, effect=0.10,
            target_power=0.8, n_target=30, no_warmup_filter=False,
            tost_margin=0.0, tost_alpha=0.05, tost_seed=DEFAULT_TOST_SEED,
            null_pass_sims=10000, null_pass_reps=2000,
            group_column="arm", metric="launch_ms", sizes=None,
            s_max_ratio=0.85, s_min_d=0.8, s_max_size_ratio=1.10,
            s_alpha=0.001):
    rows = load_rows(paths)
    base_arm = {}
    if group_column != "arm":
        # Session S groups by configuration (A6, A6-file, ...) while the
        # filesystem arm stays in `arm`; keep the base arm for the S rule.
        for r in rows:
            r["_base_arm"] = (r.get("arm") or "").strip()
            r["arm"] = (r.get(group_column) or r.get("arm") or "").strip()
            base_arm[r["arm"]] = r["_base_arm"]
    guard_profiles(rows)
    sel = select(rows, warmup_col=not no_warmup_filter, metric=metric)
    arms = arms or sorted({r["arm"] for r in rows} - {control})
    desc = {a: describe(values(sel, a, metric)) for a in [control] + arms}

    comps = []
    for a in arms:
        xa, xc = values(sel, a, metric), values(sel, control, metric)
        if len(xa) < 2 or len(xc) < 2:
            comps.append({"arm": a, "base_arm": base_arm.get(a, ""),
                          "n": int(len(xa)), "n_control": int(len(xc)),
                          "error": (f"fewer than 2 usable runs "
                                    f"(arm N={len(xa)}, control N={len(xc)})")})
            continue
        welch = stats.ttest_ind(xa, xc, equal_var=False)
        mwu = stats.mannwhitneyu(xa, xc, alternative="two-sided")
        lo, hi, ratio = bootstrap_ratio_ci(xa, xc)
        diff = float(np.mean(xa) - np.mean(xc))
        comps.append({
            "arm": a,
            "base_arm": base_arm.get(a, ""),
            "n": int(len(xa)),
            "n_control": int(len(xc)),
            "mean_ms": float(np.mean(xa)),
            "mean_control_ms": float(np.mean(xc)),
            "diff_ms": diff,
            "diff_pct": float(100.0 * diff / np.mean(xc)),
            "welch_t": float(welch.statistic),
            "welch_p": float(welch.pvalue),
            "mwu_p": float(mwu.pvalue),
            "cohens_d": cohens_d(xa, xc),
            "ratio": ratio,
            "ratio_ci95": [lo, hi],
        })
    ok = [c for c in comps if "welch_p" in c]
    for c, p in zip(ok, holm([c["welch_p"] for c in ok])):
        c["welch_p_holm"] = p

    tost_summary = None
    if tost_margin:
        tost_summary = {"margin": tost_margin, "alpha": tost_alpha,
                        "seed": tost_seed, "comparisons": {}}
        for c in ok:
            t = tost(values(sel, c["arm"], metric), values(sel, control, metric),
                     margin=tost_margin, alpha=tost_alpha, seed=tost_seed)
            c["tost"] = t
            if "error" in t:
                continue
            # the pre-registered Step 3d criterion
            t["welch_p_gt_alpha"] = bool(c["welch_p"] > tost_alpha)
            t["criterion_pass"] = bool(t["welch_p_gt_alpha"]
                                       and t["ci_within_bounds"])
            tost_summary["comparisons"][c["arm"]] = t
        tost_summary["all_pass"] = bool(tost_summary["comparisons"]) and all(
            t.get("criterion_pass") for t in tost_summary["comparisons"].values())

    null_pass = {}
    if tost_margin:
        for c in ok:
            xa, xc = values(sel, c["arm"], metric), values(sel, control, metric)
            if len(xa) < 2 or len(xc) < 2:
                continue
            null_pass[c["arm"]] = null_pass_probability(
                float(np.std(xc, ddof=1)), float(np.std(xa, ddof=1)),
                n_target, float(np.mean(xc)),
                margin=tost_margin, alpha=tost_alpha,
                sims=null_pass_sims, reps=null_pass_reps, seed=tost_seed)

    drift_all = drift(sel, metric=metric)
    drift_arms = [d for d in (drift(sel, a, metric) for a in
                                  [control] + arms) if d]
    # power from the pooled SD of every analysed arm (control + comparisons)
    pooled = []
    for a in [control] + arms:
        x = values(sel, a, metric)
        if len(x) > 1:
            pooled.append(np.var(x, ddof=1) * (len(x) - 1))
    ndf = sum(len(values(sel, a, metric)) - 1 for a in [control] + arms)
    sd_pooled = float(np.sqrt(sum(pooled) / ndf)) if ndf else float("nan")
    ctl = desc[control]
    delta = effect * ctl["mean"] if ctl.get("mean") else float("nan")
    power = {
        "sd_pooled_ms": sd_pooled,
        "control_mean_ms": ctl.get("mean"),
        "effect_pct": 100 * effect,
        "delta_ms": delta,
        "alpha": alpha,
        "target_power": target_power,
        "n_per_arm_for_target": n_for_power(delta, sd_pooled, target_power, alpha),
        "n_at_which_reported": n_target,
        "power_at_n": welch_power(delta, sd_pooled, n_target, alpha),
        "formula": "ncp=delta/(sd*sqrt(2/n)), df=2(n-1), "
                   "power=P(T'>t_crit)+P(T'<-t_crit)",
    }
    out = {
        "files": list(paths),
        "control": control,
        "arms": arms,
        "alpha": alpha,
        "metric": metric,
        "rows_total": len(rows),
        "rows_used": len(sel),
        "rows_excluded": len(rows) - len(sel),
        "invalid": invalid_summary(rows),
        "arms_desc": desc,
        "comparisons": comps,
        "drift_overall": drift_all,
        "drift_per_arm": drift_arms,
        "power": power,
        "tost": tost_summary,
        "null_pass": null_pass,
    }
    if sizes is not None:
        out["s"] = s_qualification(
            out, sizes, control=control, max_ratio=s_max_ratio,
            min_d=s_min_d, max_size_ratio=s_max_size_ratio, alpha=s_alpha)
    if (group_column == "config" and rows
            and all(f"{p}_ms" in rows[0] for p in ("a", "b", "c", "d"))):
        out["session_s"] = session_s_summary(rows, group_column)
    return out


def load_sizes(path):
    """Config -> set (c) size excluding pc-kernel, from a small TSV/CSV.

    Accepted headers: `config<sep>bytes` (or `arm<sep>bytes`); extra columns
    are ignored.  This is the per-configuration size input the S decision
    rule needs; it is produced from the set (c) size tables (Step 2b / B.2),
    excluding pc-kernel as pre-registered.
    """
    sizes = {}
    with open(path, newline="") as fh:
        sample = fh.read(4096)
        fh.seek(0)
        sep = "\t" if "\t" in sample.splitlines()[0] else ","
        for r in csv.DictReader(fh, delimiter=sep):
            ctx = (r.get("config") or r.get("arm") or "").strip()
            raw = (r.get("bytes") or r.get("bytes_excl_pc_kernel") or "").strip()
            if ctx and raw:
                sizes[ctx] = int(raw)
    if not sizes:
        raise SystemExit(f"{path}: no config/bytes rows")
    return sizes


def s_qualification(res, sizes, control="A0", max_ratio=0.85,
                    min_d=0.8, max_size_ratio=1.10, alpha=0.001):
    """Session S decision rule (pre-registered, Step 6 amendment 1).

    An EROFS configuration qualifies iff, versus A0 on the composite metric:
      * mean ratio <= 0.85,
      * Welch p < 0.001 after Holm correction across the six EROFS
        configurations,
      * Cohen's d >= 0.8 in magnitude (analyse.py reports d signed as
        arm - control, so a faster arm has d < 0; the direction is already
        pinned by the ratio criterion, hence |d| >= 0.8),
      * set (c) size excluding pc-kernel <= 110% of A0.

    `sizes` maps configuration -> bytes (load_sizes) or is None, in which
    case the size criterion is reported as missing and nothing can qualify
    (the pre-registration makes the size check part of the decision).
    """
    observed = {}
    unavailable = {}
    for c in res["comparisons"]:
        if c.get("arm") not in S_EROFS_FAMILY:
            continue
        if "welch_p" in c:
            observed[c["arm"]] = c
        else:
            unavailable[c["arm"]] = c.get("error", "no test available")
    # Keep the pre-registered family at m=6 even when an admission gate
    # excludes a configuration.  Such entries are explicitly untested p=1.
    family_p = [observed[a]["welch_p"] if a in observed else 1.0
                for a in S_EROFS_FAMILY]
    holm_p = dict(zip(S_EROFS_FAMILY, holm(family_p)))
    size_ctl = sizes.get(control) if sizes else None
    rows = []
    for arm in S_EROFS_FAMILY:
        c = observed.get(arm)
        size = sizes.get(arm) if sizes else None
        if size is None and sizes and arm.endswith("-file"):
            size = sizes.get(arm[:-5])
        size_ratio = (size / size_ctl) if (size and size_ctl) else None
        if c is None:
            size_ok = (size_ratio <= max_size_ratio
                       if size_ratio is not None else None)
            rows.append({
                "arm": arm, "base_arm": arm.split("-")[0],
                "tested": False, "untested_reason": unavailable.get(
                    arm, "admission gate failed; p=1"),
                "ratio": None, "ratio_ci95": None, "diff_pct": None,
                "welch_p": 1.0, "holm_p": holm_p[arm], "cohens_d": None,
                "size_bytes": size, "size_ratio": size_ratio,
                "criteria": {"ratio_le_max": None,
                             "holm_p_lt_alpha": False,
                             "d_ge_min": None, "size_le_max": size_ok},
                "qualifies": False,
            })
            continue
        crit = {
            "ratio_le_max": c["ratio"] <= max_ratio,
            "holm_p_lt_alpha": holm_p[c["arm"]] < alpha,
            "d_ge_min": abs(c["cohens_d"]) >= min_d,
            "size_le_max": (size_ratio is not None
                            and size_ratio <= max_size_ratio),
        }
        rows.append({
            "arm": arm, "base_arm": c.get("base_arm", ""), "tested": True,
            "ratio": c["ratio"], "ratio_ci95": c["ratio_ci95"],
            "diff_pct": c["diff_pct"], "welch_p": c["welch_p"],
            "holm_p": holm_p[c["arm"]], "cohens_d": c["cohens_d"],
            "size_bytes": size, "size_ratio": size_ratio,
            "criteria": crit, "qualifies": all(crit.values()),
        })
    return {
        "control": control, "metric": res.get("metric", "launch_ms"),
        "max_ratio": max_ratio, "alpha": alpha, "min_cohens_d": min_d,
        "max_size_ratio": max_size_ratio,
        "size_control_bytes": size_ctl,
        "erofs_configs": S_EROFS_FAMILY,
        "comparisons": rows,
        "qualifies_any": any(r["qualifies"] for r in rows),
        "qualifying": [r["arm"] for r in rows if r["qualifies"]],
    }


def _numeric(rows, column):
    return np.array([float(r[column]) for r in rows
                     if str(r.get(column, "")).strip()])


def session_s_summary(rows, group_column="config"):
    """Session-S counts, phase summaries and non-decisive comparisons."""
    groups = sorted({str(r.get(group_column, "")).strip() for r in rows
                     if str(r.get(group_column, "")).strip()})
    summaries = {}
    usable = [r for r in rows
              if str(r.get("valid", "")).strip() == "1"
              and str(r.get("warmup", "0") or "0").strip() != "1"]
    def phase_summaries(source):
        phases = {}
        for prefix in ("a", "b", "c", "d"):
            phase = {}
            for label, column in (
                    ("wall_ms", f"{prefix}_ms"),
                    ("read_sectors", f"{prefix}_read_sectors"),
                    ("write_sectors", f"{prefix}_write_sectors"),
                    ("cpu_ticks", f"{prefix}_cpu_ticks")):
                vals = _numeric(source, column)
                phase[label] = (describe(vals) if label == "wall_ms" else
                                {"n": len(vals),
                                 "median": float(np.median(vals))
                                 if len(vals) else None})
            for label, before, after in (
                    ("cached_growth_kb", f"{prefix}_cached_before_kb",
                     f"{prefix}_cached_after_kb"),
                    ("slab_growth_kb", f"{prefix}_slab_before_kb",
                     f"{prefix}_slab_after_kb")):
                vals = np.array([float(r[after]) - float(r[before])
                                 for r in source
                                 if str(r.get(before, "")).strip()
                                 and str(r.get(after, "")).strip()])
                phase[label] = {"n": len(vals),
                                "median": float(np.median(vals))
                                if len(vals) else None}
            phases[prefix] = phase
        return phases

    for group in groups:
        all_group = [r for r in rows
                     if str(r.get(group_column, "")).strip() == group]
        measured = [r for r in all_group
                    if str(r.get("warmup", "0") or "0").strip() != "1"]
        valid = [r for r in usable
                 if str(r.get(group_column, "")).strip() == group]
        invalid = {}
        for r in measured:
            if str(r.get("valid", "")).strip() == "1":
                continue
            for reason in normalized_invalid_reasons(r.get("invalid_reason")):
                invalid[reason] = invalid.get(reason, 0) + 1
        summaries[group] = {
            "rows_total": len(all_group), "rows_warmup": sum(
                str(r.get("warmup", "0") or "0").strip() == "1"
                for r in all_group),
            "rows_production": len(measured), "n_valid": len(valid),
            "n_invalid": sum(str(r.get("valid", "")).strip() != "1"
                             for r in measured),
            "invalid_reasons": invalid,
            "replacements": sum(str(r.get("replacement", "0")).strip() == "1"
                                for r in measured),
            "composite": describe(_numeric(valid, "composite_ms")),
            "composite_observed": describe(_numeric(measured, "composite_ms")),
            "phases": phase_summaries(valid),
            "phases_observed": phase_summaries(measured),
        }

    def comparison(a_name, b_name):
        a = _numeric([r for r in usable
                      if str(r.get(group_column, "")).strip() == a_name],
                     "composite_ms")
        b = _numeric([r for r in usable
                      if str(r.get(group_column, "")).strip() == b_name],
                     "composite_ms")
        if len(a) < 2 or len(b) < 2:
            return {"n_a": len(a), "n_b": len(b), "error": "N<2"}
        return {"n_a": len(a), "n_b": len(b),
                "mean_a_ms": float(np.mean(a)), "mean_b_ms": float(np.mean(b)),
                "ratio": float(np.mean(a) / np.mean(b)),
                "diff_pct": float(100 * (np.mean(a) - np.mean(b)) / np.mean(b)),
                "welch_p": float(stats.ttest_ind(a, b, equal_var=False).pvalue),
                "cohens_d": cohens_d(a, b)}

    secondary = {"vs_A1": {}, "loop_vs_file": {}}
    for group in groups:
        if group not in ("A0", "A1"):
            secondary["vs_A1"][group] = comparison(group, "A1")
    for arm in ("A6", "A9"):
        file_group = f"{arm}-file"
        if arm in groups and file_group in groups:
            secondary["loop_vs_file"][arm] = comparison(file_group, arm)
    return {"configs": summaries, "secondary": secondary}


def report_session_s_md(summary):
    lines = ["", "## Session S run counts and phase summaries", "",
             "Counts exclude warm-up rows from valid/invalid. Phase summaries "
             "use valid non-warm-up rows; where N=0, diagnostic summaries of "
             "all non-warm-up rows are shown separately and are not inferential. "
             "Invalid-reason counts are non-exclusive.", "",
             "| config | total rows | warm-up | production rows | valid | invalid (reasons) | "
             "replacement rows | "
             "valid composite mean ± SD ms | median / IQR ms | observed composite "
             "mean ± SD ms | median / IQR ms |",
             "| --- | ---: | ---: | ---: | ---: | --- | ---: | ---: | ---: | ---: | ---: |"]
    for config, s in summary["configs"].items():
        d = s["composite"]
        obs = s["composite_observed"]
        reasons = ", ".join(f"{k}:{v}" for k, v in sorted(s["invalid_reasons"].items())) or "none"
        lines.append(f"| {config} | {s['rows_total']} | {s['rows_warmup']} | "
                     f"{s['rows_production']} | "
                     f"{s['n_valid']} | {s['n_invalid']} ({reasons}) | "
                     f"{s['replacements']} | {fmt(d.get('mean'))} ± {fmt(d.get('sd'))} | "
                     f"{fmt(d.get('median'))} / {fmt(d.get('iqr'))} | "
                     f"{fmt(obs.get('mean'))} ± {fmt(obs.get('sd'))} | "
                     f"{fmt(obs.get('median'))} / {fmt(obs.get('iqr'))} |")
    lines += ["", "Per-phase metrics (valid non-warm-up rows):", "",
              "| config | phase | wall mean ± SD; median / IQR ms | read sectors | write sectors | "
              "CPU ticks | Cached growth KB | Slab growth KB |",
              "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |"]
    for config, s in summary["configs"].items():
        for phase, p in s["phases"].items():
            wall = p["wall_ms"]
            lines.append(f"| {config} | {phase} | {fmt(wall.get('mean'))} ± "
                         f"{fmt(wall.get('sd'))}; {fmt(wall.get('median'))} / "
                         f"{fmt(wall.get('iqr'))} | {fmt(p['read_sectors'].get('median'))} | "
                         f"{fmt(p['write_sectors'].get('median'))} | "
                         f"{fmt(p['cpu_ticks'].get('median'))} | "
                         f"{fmt(p['cached_growth_kb'].get('median'))} | "
                         f"{fmt(p['slab_growth_kb'].get('median'))} |")
    if any(s["n_valid"] == 0 and s["rows_production"] for s in summary["configs"].values()):
        lines += ["", "### Observed phase diagnostics (all production rows, including "
                  "invalid; not inferential)", "",
                  "| config | phase | wall mean ± SD; median / IQR ms | read sectors | write sectors | "
                  "CPU ticks | Cached growth KB | Slab growth KB |",
                  "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |"]
        for config, s in summary["configs"].items():
            if s["n_valid"]:
                continue
            for phase, p in s["phases_observed"].items():
                wall = p["wall_ms"]
                lines.append(f"| {config} | {phase} | {fmt(wall.get('mean'))} ± "
                             f"{fmt(wall.get('sd'))}; {fmt(wall.get('median'))} / "
                             f"{fmt(wall.get('iqr'))} | {fmt(p['read_sectors'].get('median'))} | "
                             f"{fmt(p['write_sectors'].get('median'))} | "
                             f"{fmt(p['cpu_ticks'].get('median'))} | "
                             f"{fmt(p['cached_growth_kb'].get('median'))} | "
                             f"{fmt(p['slab_growth_kb'].get('median'))} |")
    lines += ["", "Secondary composite comparisons (descriptive only):", "",
              "| comparison | N | mean ratio | difference % | Welch p | Cohen d |",
              "| --- | ---: | ---: | ---: | ---: | ---: |"]
    for group, c in summary["secondary"]["vs_A1"].items():
        lines.append(f"| {group} vs A1 | {c.get('n_a', 0)}/{c.get('n_b', 0)} | "
                     f"{fmt(c.get('ratio'), 3)} | {fmt(c.get('diff_pct'))} | "
                     f"{fmt(c.get('welch_p'), 4)} | {fmt(c.get('cohens_d'), 2)} |")
    for arm, c in summary["secondary"]["loop_vs_file"].items():
        lines.append(f"| {arm}-file vs {arm} loop | {c.get('n_a', 0)}/{c.get('n_b', 0)} | "
                     f"{fmt(c.get('ratio'), 3)} | {fmt(c.get('diff_pct'))} | "
                     f"{fmt(c.get('welch_p'), 4)} | {fmt(c.get('cohens_d'), 2)} |")
    return lines


def report_s_md(s):
    lines = ["", f"**Session S decision rule** (control {s['control']}, metric "
                 f"{s['metric']}): ratio <= {s['max_ratio']:.2f}, Holm-adjusted "
                 f"Welch p < {s['alpha']:g} across {len(s['erofs_configs'])} "
                 f"EROFS configurations, |Cohen's d| >= {s['min_cohens_d']}, "
                 f"set (c) size excl. pc-kernel <= "
                 f"{100 * s['max_size_ratio']:.0f}% of {s['control']}.",
             "",
             "| config | ratio | 95% CI | diff % | Welch p | Holm p | d | "
             "size % vs A0 | qualifies |",
             "| --- | --- | --- | --- | --- | --- | --- | --- | --- |"]
    for r in s["comparisons"]:
        if not r["tested"]:
            size_ok = r["criteria"]["size_le_max"]
            size = ("n/a" if r["size_ratio"] is None else
                    f"{100 * r['size_ratio']:.1f}% "
                    f"({'PASS' if size_ok else 'FAIL'})")
            lines.append(f"| {r['arm']} | untested | - | - | - | 1.000 | - | "
                         f"{size} | **no** (p=1; {r['untested_reason']}) |")
            continue
        c = r["criteria"]
        size = ("n/a" if r["size_ratio"] is None
                else f"{100 * r['size_ratio']:.1f}%")
        failed = [name for name, ok in
                  (("ratio", c["ratio_le_max"]), ("p", c["holm_p_lt_alpha"]),
                   ("d", c["d_ge_min"]), ("size", c["size_le_max"])) if not ok]
        lines.append(
            f"| {r['arm']} | {r['ratio']:.3f} | "
            f"[{r['ratio_ci95'][0]:.3f}, {r['ratio_ci95'][1]:.3f}] | "
            f"{r['diff_pct']:+.1f}% | {r['welch_p']:.3g} | "
            f"{r['holm_p']:.3g} | {r['cohens_d']:+.2f} | {size} | "
            f"**{'YES' if r['qualifies'] else 'no'}**"
            + (f" (fails: {', '.join(failed)})" if failed else "") + " |")
    lines.append("")
    lines.append(f"**S qualifies at least one EROFS configuration: "
                 f"{'YES' if s['qualifies_any'] else 'NO'}**"
                 + (f" ({', '.join(s['qualifying'])})"
                    if s["qualifying"] else "") + ".")
    return lines


def fmt(x, nd=1):
    if x is None:
        return "n/a"
    if isinstance(x, float):
        return f"{x:.{nd}f}"
    return str(x)


def json_safe(value):
    """Replace non-finite floats recursively so JSON output is standards-safe."""
    if isinstance(value, dict):
        return {k: json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_safe(v) for v in value]
    if isinstance(value, (float, np.floating)) and not np.isfinite(value):
        return None
    if isinstance(value, np.integer):
        return int(value)
    return value


def report_md(res):
    lines = []
    d = res["arms_desc"]
    lines.append(f"Control: **{res['control']}**; rows used {res['rows_used']}"
                 f"/{res['rows_total']} (valid=1, warmup=0).\n")
    inv = res.get("invalid") or {}
    if inv:
        reasons = inv.get("invalid_reasons") or {}
        detail = ", ".join(f"{k} x{v}" for k, v in sorted(reasons.items())) \
            or "none"
        lines.append(f"Kept but excluded: {inv.get('warmup_rows', 0)} warm-up "
                     f"rows, {inv.get('contention_rows', 0)} contention rows; "
                     f"invalid reasons: {detail}.\n")
    lines.append("| arm | N | mean ms | SD | CV % | median | IQR | p95 | p99 | Shapiro p |")
    lines.append("| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |")
    for a, s in d.items():
        if s["n"] == 0:
            lines.append(f"| {a} | 0 | - | - | - | - | - | - | - | - |")
            continue
        lines.append(
            f"| {a} | {s['n']} | {fmt(s['mean'])} | {fmt(s['sd'])} | "
            f"{fmt(s['cv_pct'])} | {fmt(s['median'])} | {fmt(s['iqr'])} | "
            f"{fmt(s['p95'])} | {fmt(s['p99'])} | {fmt(s['shapiro_p'], 3)} |")
    lines.append("")
    lines.append("| comparison | N | diff ms | diff % | Welch p | Holm p | "
                 "MWU p | Cohen d | ratio | ratio 95% CI |")
    lines.append("| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |")
    for c in res["comparisons"]:
        if "welch_p" not in c:
            lines.append(f"| {c['arm']} vs {res['control']} | - | "
                         f"{c.get('error', '?')} | | | | | | | |")
            continue
        lo, hi = c["ratio_ci95"]
        lines.append(
            f"| {c['arm']} vs {res['control']} | {c['n']} | "
            f"{c['diff_ms']:+.0f} | {c['diff_pct']:+.1f}% | "
            f"{c['welch_p']:.3g} | {c.get('welch_p_holm', float('nan')):.3g} | "
            f"{c['mwu_p']:.3g} | {c['cohens_d']:+.2f} | "
            f"{c['ratio']:.3f} | [{lo:.3f}, {hi:.3f}] |")
    if res.get("tost"):
        t = res["tost"]
        lo_b, hi_b = 1.0 - t["margin"], 1.0 + t["margin"]
        lines.append("")
        lines.append(f"**TOST equivalence (--tost-margin {t['margin']:.3f}, "
                     f"alpha={t['alpha']:g} per side, {t['seed']} seed).**  "
                     f"Bootstrap {100*(1-2*t['alpha']):.0f}% percentile CI of "
                     f"the ratio of means (arm/control, 10,000 resamples, each "
                     f"arm resampled independently); parametric TOST = two "
                     f"one-sided Welch tests against "
                     f"[{lo_b:.3f}, {hi_b:.3f}] x control mean.")
        lines.append("")
        lines.append("| comparison | ratio | "
                     f"{100*(1-2*t['alpha']):.0f}% ratio CI | CI inside "
                     f"[{lo_b:.3f}, {hi_b:.3f}] | Welch p | Welch p > "
                     f"{t['alpha']:g} | TOST p (lower/upper) | TOST p < "
                     f"{t['alpha']:g} | criterion |")
        lines.append("| --- | --- | --- | --- | --- | --- | --- | --- | --- |")
        for a, c in t["comparisons"].items():
            if "error" in c:
                lines.append(f"| {a} vs {res['control']} | - | - | - | "
                             f"{c['error']} | | | | n/a |")
                continue
            lo, hi = c["ratio_ci"]
            comp = next(x for x in res["comparisons"] if x["arm"] == a)
            lines.append(
                f"| {a} vs {res['control']} | {c['ratio']:.4f} | "
                f"[{lo:.4f}, {hi:.4f}] | "
                f"{'yes' if c['ci_within_bounds'] else '**no**'} | "
                f"{comp['welch_p']:.3g} | "
                f"{'yes' if c['welch_p_gt_alpha'] else '**no**'} | "
                f"{c['p_lower']:.3g} / {c['p_upper']:.3g} | "
                f"{'yes' if c['tost_pass'] else '**no**'} | "
                f"**{'PASS' if c['criterion_pass'] else 'FAIL'}** |")
        lines.append("")
        lines.append(f"Criterion (Welch p > {t['alpha']:g} AND CI within bounds): "
                     f"**{'PASS' if t['all_pass'] else 'FAIL'}**.")
        if res.get("null_pass"):
            lines.append("")
            lines.append("**Simulated true-null pass probability (Step 3e).**  "
                         "Normal model, equal means at the observed control "
                         f"mean ({next(iter(res['null_pass'].values()))['mean_ms']:.1f}"
                         " ms), observed per-arm SDs, "
                         f"N={next(iter(res['null_pass'].values()))['n_per_arm']} "
                         "per arm, "
                         f"{next(iter(res['null_pass'].values()))['sims']} "
                         "simulations of the same criterion "
                         f"(Welch p > {t['alpha']:g} AND 90% bootstrap ratio CI "
                         f"inside [{lo_b:.3f}, {hi_b:.3f}], "
                         f"{next(iter(res['null_pass'].values()))['reps']} "
                         "resamples per simulation).")
            lines.append("")
            lines.append("| comparison | mean ms | SD control / arm ms | "
                         "simulated P(true null passes) |")
            lines.append("| --- | --- | --- | --- |")
            for a, np_ in res["null_pass"].items():
                lines.append(f"| {a} vs {res['control']} | "
                             f"{np_['mean_ms']:.1f} | "
                             f"{np_['sd_b_ms']:.1f} / {np_['sd_a_ms']:.1f} | "
                             f"**{np_['pass_prob']:.3f}** |")
    if res.get("s"):
        lines.extend(report_s_md(res["s"]))
    if res.get("session_s"):
        lines.extend(report_session_s_md(res["session_s"]))
    if res["drift_overall"]:
        dr = res["drift_overall"]
        lines.append("")
        lines.append(f"Drift (order index, all used rows): "
                     f"{dr['slope_ms_per_run']:+.1f} ms/run, p={dr['p']:.3g}, "
                     f"r2={dr['r2']:.2f}, n={dr['n']}.")
    for dr in res["drift_per_arm"]:
        lines.append(f"  * {dr['arm']}: {dr['slope_ms_per_run']:+.1f} ms/run, "
                     f"p={dr['p']:.3g}, n={dr['n']}")
    p = res["power"]
    lines.append("")
    if not res["arms_desc"][res["control"]]["n"]:
        lines.append("Power is not estimable: no valid, non-warm-up control "
                     "observations were available.")
    else:
        lines.append(f"Power (two-sample Welch, {p['alpha']} two-sided, equal n): "
                     f"pooled SD {p['sd_pooled_ms']:.0f} ms, "
                     f"{p['effect_pct']:.0f}% effect = {p['delta_ms']:.0f} ms; "
                     f"N/arm for {p['target_power']:.0%} power = "
                     f"**{p['n_per_arm_for_target']}**; power at N="
                     f"{p['n_at_which_reported']} = **{p['power_at_n']:.2f}**.")
    return "\n".join(lines) + "\n"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("csv", nargs="+")
    ap.add_argument("--control", required=True)
    ap.add_argument("--arms", default="", help="comma-separated; default all")
    ap.add_argument("--alpha", type=float, default=0.001)
    ap.add_argument("--effect", type=float, default=0.10)
    ap.add_argument("--target-power", type=float, default=0.8)
    ap.add_argument("--n-target", type=int, default=30)
    ap.add_argument("--json", default="")
    ap.add_argument("--md", default="")
    ap.add_argument("--no-warmup-filter", action="store_true",
                    help="do not drop warmup=1 rows (diagnostics only)")
    ap.add_argument("--tost-margin", type=float, default=0.0,
                    help="equivalence margin on the ratio of means "
                         "(0.03 = +-3%%); enables the Step 3d criterion")
    ap.add_argument("--tost-alpha", type=float, default=0.05,
                    help="alpha per side for the TOST (default 0.05)")
    ap.add_argument("--null-pass-sims", type=int, default=10000,
                    help="Step 3e simulated true-null pass probability: "
                         "number of normal-model simulations")
    ap.add_argument("--null-pass-reps", type=int, default=2000,
                    help="bootstrap resamples inside each null simulation")
    ap.add_argument("--tost-seed", type=int, default=DEFAULT_TOST_SEED,
                    help="bootstrap seed for the TOST ratio CI")
    ap.add_argument("--group-column", default="arm",
                    help="CSV column to group by (default arm; session S "
                         "uses `config`, e.g. A6-file)")
    ap.add_argument("--metric", default="launch_ms",
                    help="CSV column to analyse (session S: composite_ms)")
    ap.add_argument("--sizes", default="",
                    help="session S size input: TSV/CSV with config,bytes "
                         "(set (c) total excluding pc-kernel); enables the S "
                         "decision rule")
    ap.add_argument("--s-max-ratio", type=float, default=0.85)
    ap.add_argument("--s-min-d", type=float, default=0.8)
    ap.add_argument("--s-max-size-ratio", type=float, default=1.10)
    ap.add_argument("--s-alpha", type=float, default=0.001)
    args = ap.parse_args()
    arms = [a.strip() for a in args.arms.split(",") if a.strip()]
    res = analyse(args.csv, args.control, arms, alpha=args.alpha,
                  effect=args.effect, target_power=args.target_power,
                  n_target=args.n_target,
                  no_warmup_filter=args.no_warmup_filter,
                  tost_margin=args.tost_margin, tost_alpha=args.tost_alpha,
                  tost_seed=args.tost_seed,
                  null_pass_sims=args.null_pass_sims,
                  null_pass_reps=args.null_pass_reps,
                  group_column=args.group_column, metric=args.metric,
                  sizes=load_sizes(args.sizes) if args.sizes else None,
                  s_max_ratio=args.s_max_ratio, s_min_d=args.s_min_d,
                  s_max_size_ratio=args.s_max_size_ratio, s_alpha=args.s_alpha)
    text = report_md(res)
    if args.md:
        with open(args.md, "w") as fh:
            fh.write(text)
    if args.json:
        with open(args.json, "w") as fh:
            json.dump(json_safe(res), fh, indent=1, allow_nan=False)
    sys.stdout.write(text)


if __name__ == "__main__":
    main()
