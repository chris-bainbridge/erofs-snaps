#!/usr/bin/env python3
"""test_seed.py -- unit tests for Session S (bench/guest-seed.py + S analysis).

Covers:
  * configuration parsing ('A6-file' -> erofs noloop, squashfs cannot be
    file-backed), randomised warm-up blocks, image-path rules;
  * the S decision rule in analyse.py: ratio <= 0.85 vs A0, Holm-adjusted
    Welch p < 0.001 across the EROFS configurations, Cohen's d >= 0.8, and
    the set (c) size excluding pc-kernel <= 110% of A0 (each criterion is
    pinned individually);
  * the analyse.py plumbing the S rule needs (--group-column config,
    --metric composite_ms, --sizes).

Run with the analysis venv (numpy+scipy):
  python3 -m unittest bench/test_seed.py
"""
import csv
import importlib.util
import os
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))


def load(name):
    path = os.path.join(HERE, name)
    spec = importlib.util.spec_from_file_location(
        name.replace("-", "_").replace(".py", ""), path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


seed = load("guest-seed.py")
ana = load("analyse.py")


class TestConfigs(unittest.TestCase):
    def test_split(self):
        self.assertEqual(seed.split_config("A6"), ("A6", "loop"))
        self.assertEqual(seed.split_config("A6-file"), ("A6", "noloop"))
        self.assertEqual(seed.split_config("A0"), ("A0", "loop"))

    def test_validation(self):
        seed.validate_configs(["A0", "A1", "A6", "A6-file", "A9", "A9-file",
                               "AH", "AH-file"])
        with self.assertRaises(SystemExit):
            seed.validate_configs(["A1-file"])   # squashfs is not file-backed
        with self.assertRaises(SystemExit):
            seed.validate_configs(["A11"])

    def test_set_c_is_24_payloads(self):
        self.assertEqual(len(seed.SET_C), 24)
        self.assertEqual(len(set(seed.SET_C)), 24)
        self.assertIn("pc-kernel", seed.SET_C)

    def test_kernel_is_shipped_squashfs_loop_for_every_config(self):
        original = seed.image_for
        calls = []
        seed.image_for = lambda payload, arm: calls.append((payload, arm)) or \
            f"/{arm}/{payload}"
        try:
            for arm, mode in (("A6", "loop"), ("A6", "noloop"),
                              ("A9", "loop"), ("A9", "noloop")):
                plan = seed.mount_plan(["pc-kernel", "snapd"], arm, mode)
                kernel, snapd = plan
                self.assertEqual((kernel["arm"], kernel["image"],
                                  kernel["fstype"], kernel["mount_mode"]),
                                 ("A0", "/A0/pc-kernel", "squashfs", "loop"))
                self.assertEqual((snapd["arm"], snapd["fstype"],
                                  snapd["mount_mode"]), (arm, "erofs", mode))
        finally:
            seed.image_for = original
        self.assertEqual(calls.count(("pc-kernel", "A0")), 4)

    def test_cold_blocks_are_randomised_and_deterministic(self):
        class A:
            seed = 20261224
            n = 3
            warmup = 1
        blocks = seed.cold_blocks(A, seed.CONFIGS)
        self.assertEqual(len(blocks), 4)
        self.assertEqual([b["warmup"] for b in blocks],
                         [True, False, False, False])
        again = seed.cold_blocks(A, seed.CONFIGS)
        self.assertEqual([b["order"] for b in blocks],
                         [b["order"] for b in again])
        self.assertTrue(any(b["order"] != seed.CONFIGS for b in blocks))


def comp(arm, ratio, p, d, base=None):
    return {"arm": arm, "base_arm": base or arm.split("-")[0],
            "ratio": ratio, "ratio_ci95": [ratio - 0.02, ratio + 0.02],
            "diff_pct": 100 * (ratio - 1), "welch_p": p,
            "cohens_d": d, "n": 30, "n_control": 30}


class TestSRule(unittest.TestCase):
    def res(self, comps):
        return {"comparisons": comps, "metric": "composite_ms",
                "control": "A0"}

    def test_all_criteria_met_qualifies(self):
        comps = [comp("A6", 0.80, 1e-9, 1.5),
                 comp("A6-file", 0.82, 1e-8, 1.2),
                 comp("A9", 0.90, 1e-9, 1.5),
                 comp("A9-file", 0.95, 1e-2, 0.4),
                 comp("AH", 0.84, 1e-7, 0.9),
                 comp("AH-file", 0.70, 1e-12, 2.0)]
        sizes = {"A0": 1000, "A6": 1050, "A6-file": 1050, "A9": 1020,
                 "A9-file": 1020, "AH": 1090, "AH-file": 1090}
        s = ana.s_qualification(self.res(comps), sizes)
        self.assertTrue(s["qualifies_any"])
        self.assertEqual(sorted(s["qualifying"]),
                         ["A6", "A6-file", "AH", "AH-file"])
        # 6 EROFS configs are Holm-corrected together
        self.assertEqual(len(s["erofs_configs"]), 6)

    def test_size_criterion_blocks(self):
        comps = [comp("A6", 0.70, 1e-12, 2.0)]
        s = ana.s_qualification(self.res(comps), {"A0": 1000, "A6": 1200})
        self.assertFalse(s["qualifies_any"])
        self.assertFalse(s["comparisons"][0]["criteria"]["size_le_max"])

    def test_holm_uses_the_erofs_family(self):
        # p=0.004 on its own is < 0.05 but not < 0.001 after Holm across 6
        comps = [comp("A6", 0.70, 0.004, 2.0)]
        s = ana.s_qualification(self.res(comps), {"A0": 1000, "A6": 1000})
        r = s["comparisons"][0]
        self.assertLess(r["welch_p"], 0.05)
        self.assertGreater(r["holm_p"], 0.001)
        self.assertFalse(r["qualifies"])

    def test_holm_keeps_failed_gate_ah_entries_as_p_one(self):
        comps = [comp("A6", 0.70, 0.0001, 2.0)]
        s = ana.s_qualification(self.res(comps), {"A0": 1000, "A6": 1000})
        self.assertEqual(s["erofs_configs"],
                         ["A6", "A6-file", "A9", "A9-file", "AH", "AH-file"])
        a6 = next(r for r in s["comparisons"] if r["arm"] == "A6")
        ah = next(r for r in s["comparisons"] if r["arm"] == "AH")
        self.assertAlmostEqual(a6["holm_p"], 0.0006)
        self.assertFalse(ah["tested"])
        self.assertEqual(ah["welch_p"], 1.0)
        self.assertFalse(ah["qualifies"])
        self.assertIn("| AH | untested |", "\n".join(ana.report_s_md(s)))

    def test_d_criterion_blocks(self):
        comps = [comp("A6", 0.70, 1e-12, 0.5)]
        s = ana.s_qualification(self.res(comps), {"A0": 1000, "A6": 1000})
        self.assertFalse(s["qualifies_any"])

    def test_missing_sizes_cannot_qualify(self):
        comps = [comp("A6", 0.70, 1e-12, 2.0)]
        s = ana.s_qualification(self.res(comps), None)
        self.assertFalse(s["qualifies_any"])

    def test_file_backed_size_uses_same_image_size(self):
        comps = [comp("A6-file", 0.70, 1e-12, 2.0)]
        s = ana.s_qualification(self.res(comps), {"A0": 1000, "A6": 1050})
        r = next(r for r in s["comparisons"] if r["arm"] == "A6-file")
        self.assertEqual(r["size_bytes"], 1050)
        self.assertTrue(r["criteria"]["size_le_max"])

    def test_a1_and_a0_are_not_s_candidates(self):
        comps = [comp("A1", 0.60, 1e-12, 3.0, base="A1"),
                 comp("A6", 0.95, 1e-12, 2.0)]
        s = ana.s_qualification(self.res(comps),
                                {"A0": 1000, "A1": 900, "A6": 900})
        self.assertNotIn("A1", [r["arm"] for r in s["comparisons"]])


class TestPlumbing(unittest.TestCase):
    """analyse() must group by config, use composite_ms, and apply --sizes."""

    def csv_file(self):
        fd, path = tempfile.mkstemp(suffix=".csv")
        os.close(fd)
        rows = []
        base = {"A0": (1000, 30), "A6": (800, 30), "A6-file": (820, 30)}
        for cfg, (mean, sd) in base.items():
            for i in range(10):
                rows.append({"run": len(rows) + 1, "block": 1, "config": cfg,
                             "arm": cfg.split("-")[0], "warmup": 0,
                             "valid": 1, "profile": "nvme",
                             "composite_ms": mean + (i - 5) * sd / 3})
        with open(path, "w", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)
        return path

    def size_file(self):
        fd, path = tempfile.mkstemp(suffix=".tsv")
        os.close(fd)
        with open(path, "w") as fh:
            fh.write("config\tbytes\nA0\t3000000000\nA6\t3100000000\n"
                     "A6-file\t3100000000\n")
        return path

    def test_end_to_end(self):
        path = self.csv_file()
        sizes = ana.load_sizes(self.size_file())
        self.assertEqual(sizes["A0"], 3000000000)
        res = ana.analyse([path], "A0", [], group_column="config",
                          metric="composite_ms", sizes=sizes)
        self.assertEqual(res["metric"], "composite_ms")
        self.assertSubset({"A6", "A6-file"},
                          {c["arm"] for c in res["comparisons"]})
        self.assertIn("s", res)
        self.assertTrue(res["s"]["qualifies_any"])
        md = "\n".join(ana.report_s_md(res["s"]))
        self.assertIn("S qualifies at least one EROFS configuration: YES", md)

    def test_session_s_counts_and_phase_metrics(self):
        rows = []
        for i, valid in enumerate(("1", "0", "1")):
            row = {"config": "A6", "valid": valid,
                   "warmup": "1" if i == 2 else "0",
                   "replacement": "1" if i == 1 else "0",
                   "invalid_reason": "cotenant" if valid == "0" else ""}
            for phase in "abcd":
                row.update({f"{phase}_ms": "10", f"{phase}_read_sectors": "20",
                            f"{phase}_write_sectors": "3", f"{phase}_cpu_ticks": "4",
                            f"{phase}_cached_before_kb": "100",
                            f"{phase}_cached_after_kb": "110",
                            f"{phase}_slab_before_kb": "50",
                            f"{phase}_slab_after_kb": "53"})
            row["composite_ms"] = "30"
            rows.append(row)
        s = ana.session_s_summary(rows)
        cfg = s["configs"]["A6"]
        self.assertEqual((cfg["n_valid"], cfg["n_invalid"], cfg["rows_warmup"]),
                         (1, 1, 1))
        self.assertEqual(cfg["invalid_reasons"], {"cotenant": 1})
        self.assertEqual(cfg["replacements"], 1)
        self.assertEqual(cfg["phases"]["a"]["read_sectors"]["median"], 20)
        self.assertEqual(cfg["phases"]["a"]["cached_growth_kb"]["median"], 10)
        self.assertEqual(cfg["phases"]["a"]["slab_growth_kb"]["median"], 3)
        norm = ana.normalized_invalid_reasons(
            "swap-nonresident-before-123;swap-nonresident-after-456;cotenant")
        self.assertEqual(norm, ["cotenant", "swap"])

    def test_aborted_all_invalid_session_is_reportable(self):
        fd, path = tempfile.mkstemp(suffix=".csv")
        os.close(fd)
        fields = ["run", "config", "arm", "warmup", "valid", "replacement",
                  "profile", "invalid_reason", "composite_ms"]
        for phase in "abcd":
            fields += [f"{phase}_{name}" for name in (
                "ms", "read_sectors", "write_sectors", "cpu_ticks",
                "cached_before_kb", "cached_after_kb", "slab_before_kb",
                "slab_after_kb")]
        with open(path, "w", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=fields)
            w.writeheader()
            for i, config in enumerate(("A0", "A6"), 1):
                row = {"run": i, "config": config, "arm": config,
                       "warmup": 0, "valid": 0, "replacement": 1,
                       "profile": "nvme", "invalid_reason": "swap",
                       "composite_ms": 30}
                for phase in "abcd":
                    row.update({f"{phase}_ms": 10,
                                f"{phase}_read_sectors": 20,
                                f"{phase}_write_sectors": 0,
                                f"{phase}_cpu_ticks": 4,
                                f"{phase}_cached_before_kb": 100,
                                f"{phase}_cached_after_kb": 110,
                                f"{phase}_slab_before_kb": 50,
                                f"{phase}_slab_after_kb": 53})
                w.writerow(row)
        res = ana.analyse([path], "A0", [], group_column="config",
                          metric="composite_ms",
                          sizes={"A0": 100, "A6": 90})
        self.assertEqual(res["session_s"]["configs"]["A6"]["n_valid"], 0)
        self.assertEqual(res["session_s"]["configs"]["A6"]["invalid_reasons"],
                         {"swap": 1})
        self.assertFalse(res["s"]["qualifies_any"])
        a6 = next(r for r in res["s"]["comparisons"] if r["arm"] == "A6")
        self.assertFalse(a6["tested"])
        self.assertEqual(a6["welch_p"], 1.0)
        self.assertIn("including invalid", ana.report_md(res))
        safe = ana.json_safe({"invalid": float("nan"), "nested": [float("inf")]})
        self.assertEqual(safe, {"invalid": None, "nested": [None]})

    def assertSubset(self, sub, sup):
        self.assertEqual(set(sub) - set(sup), set())


if __name__ == "__main__":
    import sys
    sys.exit(unittest.main())
