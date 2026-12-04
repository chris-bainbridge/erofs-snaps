#!/usr/bin/env python3
"""test_analyse.py -- unit tests for bench/analyse.py.

Run with the analysis venv (numpy+scipy):
  python3 -m unittest bench/test_analyse.py

The two headline cases are the pre-registered ones: two samples drawn from the
same normal distribution must give a large Welch p, and a 20% mean shift must
give a tiny one.
"""
import csv
import os
import shutil
import sys
import tempfile
import unittest

import numpy as np
from scipy import stats

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import analyse  # noqa: E402

COLUMNS = ["run", "block", "arm", "launch_ms", "valid", "warmup", "profile"]


def write_csv(path, rows):
    with open(path, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=COLUMNS)
        w.writeheader()
        for r in rows:
            w.writerow(r)


class TestStatistics(unittest.TestCase):
    def test_identical_distributions_large_p(self):
        rng = np.random.default_rng(1)
        a = rng.normal(3000.0, 300.0, 30)
        b = rng.normal(3000.0, 300.0, 30)
        p = stats.ttest_ind(a, b, equal_var=False).pvalue
        self.assertGreater(p, 0.05)
        self.assertLess(abs(analyse.cohens_d(a, b)), 0.5)

    def test_shifted_distribution_tiny_p(self):
        rng = np.random.default_rng(2)
        a = rng.normal(3600.0, 300.0, 30)   # +20% mean
        b = rng.normal(3000.0, 300.0, 30)
        self.assertLess(stats.ttest_ind(a, b, equal_var=False).pvalue, 1e-6)
        self.assertGreater(analyse.cohens_d(a, b), 1.5)

    def test_describe_known_values(self):
        x = np.arange(1.0, 101.0)
        d = analyse.describe(x)
        self.assertEqual(d["n"], 100)
        self.assertAlmostEqual(d["mean"], 50.5)
        self.assertAlmostEqual(d["median"], 50.5)
        self.assertAlmostEqual(d["sd"], float(np.std(x, ddof=1)))
        self.assertAlmostEqual(d["iqr"], 49.5)

    def test_bootstrap_ratio_ci(self):
        rng = np.random.default_rng(3)
        a = rng.normal(3000.0, 200.0, 30)
        b = rng.normal(3000.0, 200.0, 30)
        lo, hi, ratio = analyse.bootstrap_ratio_ci(a, b)
        self.assertLess(lo, ratio)
        self.assertGreater(hi, ratio)
        self.assertLess(lo, 1.0)
        self.assertGreater(hi, 1.0)

    def test_holm(self):
        adj = analyse.holm([0.01, 0.04, 0.03])
        self.assertEqual(len(adj), 3)
        self.assertAlmostEqual(adj[0], 0.03)
        self.assertAlmostEqual(adj[1], 0.06)
        self.assertAlmostEqual(adj[2], 0.06)
        self.assertTrue(all(0.0 <= p <= 1.0 for p in adj))

    def test_power_monotone_and_inverse(self):
        alpha, sd, delta = 0.001, 300.0, 300.0
        p10 = analyse.welch_power(delta, sd, 10, alpha)
        p30 = analyse.welch_power(delta, sd, 30, alpha)
        p100 = analyse.welch_power(delta, sd, 100, alpha)
        self.assertLess(p10, p30)
        self.assertLess(p30, p100)
        n = analyse.n_for_power(delta, sd, 0.8, alpha)
        self.assertGreaterEqual(analyse.welch_power(delta, sd, n, alpha), 0.8)
        if n > 2:
            self.assertLess(analyse.welch_power(delta, sd, n - 1, alpha), 0.8)

    def test_power_formula_matches_nct(self):
        sd, delta, n, alpha = 250.0, 290.0, 40, 0.001
        df = 2 * (n - 1)
        t_crit = stats.t.ppf(1 - alpha / 2, df)
        nc = delta / (sd * np.sqrt(2.0 / n))
        manual = stats.nct.sf(t_crit, df, nc) + stats.nct.cdf(-t_crit, df, nc)
        self.assertAlmostEqual(analyse.welch_power(delta, sd, n, alpha), manual)

    def test_power_is_finite_for_large_noncentrality(self):
        # df=58, nc=10 makes scipy's nct.cdf(-t) nan; power must stay ~1
        p = analyse.welch_power(239.0, 77.0, 30, 0.001)
        self.assertTrue(np.isfinite(p))
        self.assertGreater(p, 0.99)
        # both tail forms agree wherever the direct one is finite
        t_crit = stats.t.ppf(1 - 0.001 / 2, 18)
        nc = 100.0 / (300.0 * np.sqrt(2.0 / 10))
        direct = stats.nct.sf(t_crit, 18, nc) + stats.nct.cdf(-t_crit, 18, nc)
        self.assertAlmostEqual(analyse.welch_power(100.0, 300.0, 10), direct)


class TestTost(unittest.TestCase):
    """Step 3d A/A equivalence criterion (margin +-3%, 90% bootstrap CI)."""

    def test_same_distribution_passes(self):
        # N=30 per arm, CV 3%: the A/A null the criterion must accept
        rng = np.random.default_rng(11)
        a = rng.normal(2400.0, 72.0, 30)
        b = rng.normal(2400.0, 72.0, 30)
        t = analyse.tost(a, b, margin=0.03)
        self.assertEqual(t["ci_level"], 0.90)
        self.assertEqual(t["bounds"], [0.97, 1.03])
        self.assertLessEqual(0.97, t["ratio_ci"][0])
        self.assertGreaterEqual(1.03, t["ratio_ci"][1])
        self.assertTrue(t["ci_within_bounds"])
        self.assertLess(t["p_tost"], 0.05)
        self.assertTrue(t["tost_pass"])
        self.assertTrue(t["equivalent"])

    def test_five_percent_shift_fails(self):
        rng = np.random.default_rng(12)
        b = rng.normal(2400.0, 72.0, 30)
        a = b * 1.05                      # +5% mean shift
        t = analyse.tost(a, b, margin=0.03)
        self.assertGreater(t["ratio_ci"][0], 1.03)
        self.assertFalse(t["ci_within_bounds"])
        self.assertGreater(t["p_tost"], 0.05)
        self.assertFalse(t["tost_pass"])
        self.assertFalse(t["equivalent"])

    def test_seed_is_fixed(self):
        rng = np.random.default_rng(13)
        a = rng.normal(2400.0, 72.0, 30)
        b = rng.normal(2400.0, 72.0, 30)
        t1 = analyse.tost(a, b, margin=0.03)
        t2 = analyse.tost(a, b, margin=0.03)
        self.assertEqual(t1["ratio_ci"], t2["ratio_ci"])
        self.assertEqual(t1["seed"], analyse.DEFAULT_TOST_SEED)


class TestNullPassProbability(unittest.TestCase):
    """Step 3e: simulated probability a true null passes the criterion."""

    def test_tiny_sd_passes_almost_always(self):
        # CV ~0.9% at N=60: the CI condition holds almost always, so the pass
        # probability is bounded by the Welch gate itself: P(p > 0.05) = 0.95
        # under the true null with equal SDs.
        r = analyse.null_pass_probability(9.0, 9.0, 60, 1000.0, margin=0.03,
                                          sims=400, reps=500, seed=3)
        self.assertGreater(r["pass_prob"], 0.90)
        self.assertLessEqual(r["pass_prob"], 0.96)
        self.assertEqual(r["n_per_arm"], 60)

    def test_large_sd_passes_rarely(self):
        # CV ~6% at N=60: the CI is ~+-2.5% per side only by luck, and the
        # Welch test also fails often when one arm has the bigger SD
        r = analyse.null_pass_probability(60.0, 170.0, 60, 1000.0, margin=0.03,
                                          sims=200, reps=500, seed=3)
        self.assertLess(r["pass_prob"], 0.6)

    def test_is_deterministic_for_a_fixed_seed(self):
        r1 = analyse.null_pass_probability(30.0, 30.0, 60, 1000.0, sims=50,
                                           reps=200, seed=7)
        r2 = analyse.null_pass_probability(30.0, 30.0, 60, 1000.0, sims=50,
                                           reps=200, seed=7)
        self.assertEqual(r1["pass_prob"], r2["pass_prob"])
        self.assertEqual(r1["mean_ms"], 1000.0)

    def test_mean_scales_the_criterion(self):
        # The criterion is on the RATIO of means, so fixed absolute SDs enter
        # only through CV = sd/mean.  56.6/71.4 ms are 3.1%/3.9% CV at the
        # Step 3e control mean (1852.7 ms) but 5.7%/7.1% CV at 1000 ms, where
        # the 90% ratio CI is much wider and a true null passes far less
        # often.  A hard-coded mean (the removed default of 1000.0) reported
        # 0.646 for that session instead of the observed-scale ~0.95.
        lo = analyse.null_pass_probability(56.6, 71.4, 60, 1000.0,
                                           sims=300, reps=1000, seed=9)
        hi = analyse.null_pass_probability(56.6, 71.4, 60, 1852.7,
                                           sims=300, reps=1000, seed=9)
        self.assertLess(lo["pass_prob"], 0.80)
        self.assertGreater(hi["pass_prob"], 0.90)
        self.assertGreater(hi["pass_prob"] - lo["pass_prob"], 0.10)
        self.assertEqual(hi["mean_ms"], 1852.7)

    def test_invariant_when_mean_and_sds_scale_together(self):
        # Only the CVs matter: multiplying the mean and both SDs by the same
        # factor must not change the pass probability.
        a = analyse.null_pass_probability(56.6, 71.4, 60, 1000.0,
                                          sims=200, reps=800, seed=21)
        b = analyse.null_pass_probability(56.6 * 1.8527, 71.4 * 1.8527, 60,
                                          1852.7, sims=200, reps=800, seed=21)
        self.assertAlmostEqual(a["pass_prob"], b["pass_prob"], delta=0.02)


class TestPipeline(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="analyse-test-",
                                    dir=None)

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def rows(self, rng, arm, mu, n, start=1, warmup=0, valid=1, profile=""):
        out = []
        for i in range(n):
            out.append({
                "run": start + i, "block": start + i, "arm": arm,
                "launch_ms": f"{rng.normal(mu, 300.0):.1f}",
                "valid": valid, "warmup": warmup, "profile": profile,
            })
        return out

    def test_aa_like_and_shift(self):
        rng = np.random.default_rng(1)
        rows = (self.rows(rng, "C", 3000.0, 40, 1)
                + self.rows(rng, "S", 3000.0, 40, 41)
                + self.rows(rng, "X", 3600.0, 40, 81))
        # warm-up and an invalid run must both be excluded
        rows += self.rows(rng, "C", 5000.0, 3, 121, warmup=1)
        rows += self.rows(rng, "C", 9000.0, 1, 130, valid=0)
        path = os.path.join(self.dir, "runs.csv")
        write_csv(path, rows)
        res = analyse.analyse([path], "C", ["S", "X"])
        comp = {c["arm"]: c for c in res["comparisons"]}
        self.assertGreater(comp["S"]["welch_p"], 0.05)
        self.assertLess(abs(comp["S"]["cohens_d"]), 0.2)
        self.assertLess(comp["X"]["welch_p"], 1e-6)
        self.assertEqual(res["rows_used"], 120)
        self.assertEqual(res["arms_desc"]["C"]["n"], 40)
        self.assertIn("welch_p_holm", comp["X"])
        self.assertGreater(res["power"]["n_per_arm_for_target"], 2)

    def test_tost_criterion_pipeline(self):
        # CV 3% around 2400 ms, N=30 per arm; S = A/A, X = +5%
        rng = np.random.default_rng(5)
        rows = []
        for start, arm, mu in ((1, "C", 2400.0), (31, "S", 2400.0),
                               (61, "X", 2400.0 * 1.05)):
            for i in range(30):
                rows.append({"run": start + i, "block": start + i, "arm": arm,
                             "launch_ms": f"{rng.normal(mu, 72.0):.1f}",
                             "valid": 1, "warmup": 0, "profile": ""})
        path = os.path.join(self.dir, "tost.csv")
        write_csv(path, rows)
        res = analyse.analyse([path], "C", ["S", "X"], tost_margin=0.03)
        self.assertIsNotNone(res["tost"])
        s = res["tost"]["comparisons"]["S"]
        x = res["tost"]["comparisons"]["X"]
        self.assertTrue(s["criterion_pass"])
        self.assertFalse(x["criterion_pass"])
        self.assertFalse(res["tost"]["all_pass"])
        self.assertIn("TOST equivalence", analyse.report_md(res))
        # Step 3e null-pass simulation is computed for every comparison
        self.assertIn("S", res["null_pass"])
        self.assertIn("X", res["null_pass"])
        self.assertIn("Simulated true-null pass probability",
                      analyse.report_md(res))

    def test_mixed_profiles_refused(self):
        rng = np.random.default_rng(8)
        rows = (self.rows(rng, "C", 3000.0, 10, 1, profile="normal")
                + self.rows(rng, "S", 3000.0, 10, 11, profile="throttle"))
        path = os.path.join(self.dir, "mix.csv")
        write_csv(path, rows)
        with self.assertRaises(SystemExit):
            analyse.analyse([path], "C", ["S"])


if __name__ == "__main__":
    unittest.main()
