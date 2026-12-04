#!/usr/bin/env python3
"""Unit tests for boot/rules.py -- the C.3 validity and sector rules.

Run: python3 -m unittest tests.test_boot_rules -v   (from the repo root)
"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))), "boot"))

import rules  # noqa: E402


def sample(t, other_pct, load1=4.0, busy=0.2):
    return {"t": t, "load1": load1, "busy": busy,
            "qemu_other_cpu_pct": other_pct}


class WindowTest(unittest.TestCase):
    def test_includes_one_second_of_slop_each_side(self):
        s = [sample(99.0, 0), sample(100.5, 0), sample(110.0, 0),
             sample(111.5, 0), sample(112.5, 0)]
        got = rules.window_samples(s, 100.0, 110.0)
        # [t0-1, t1+1]: a sample at 99.0 covers the first second of the boot
        # and one at 110.9 the last; 112.5 belongs to the next boot.
        self.assertEqual([x["t"] for x in got], [99.0, 100.5, 110.0])

    def test_no_t0_returns_empty(self):
        self.assertEqual(rules.window_samples([sample(1.0, 5)], None, 10), [])


class CotenantTest(unittest.TestCase):
    def test_quiet_window_is_valid(self):
        s = [sample(t, 0.0) for t in range(100, 200)]
        v = rules.judge({"ok": True, "t0_epoch": 100, "duration_s": 90},
                        {"cgroup_anon_bytes": 1 << 30,
                         "cgroup_memory_current_bytes": 3 << 30}, s)
        self.assertTrue(v["valid"], v)
        self.assertEqual(v["reasons"], [])
        self.assertEqual(v["cotenant_samples_over"], 0)

    def test_single_sample_above_100_pct_invalidates(self):
        # The C.1 finding: 3 pilot later boots ran at 376-752% co-tenant CPU
        # and were still marked valid.  One such sample is enough now.
        s = [sample(t, 2.0) for t in range(100, 200)]
        s[40] = sample(140, 376.1)
        v = rules.judge({"ok": True, "t0_epoch": 100, "duration_s": 90},
                        {"cgroup_anon_bytes": 1 << 30,
                         "cgroup_memory_current_bytes": 3 << 30}, s)
        self.assertFalse(v["valid"])
        self.assertIn("cotenant", v["reasons"])
        self.assertEqual(v["cotenant_samples_over"], 1)
        self.assertAlmostEqual(v["cotenant_max_pct"], 376.1)

    def test_exactly_100_pct_is_not_over(self):
        s = [sample(t, 100.0) for t in range(100, 200)]
        v = rules.judge({"ok": True, "t0_epoch": 100, "duration_s": 90},
                        {}, s)
        self.assertNotIn("cotenant", v["reasons"])

    def test_sample_outside_the_window_does_not_count(self):
        s = [sample(50.0, 900.0), sample(120.0, 300.0), sample(400.0, 900.0)]
        v = rules.judge({"ok": True, "t0_epoch": 119, "duration_s": 2},
                        {}, s)
        self.assertIn("cotenant", v["reasons"])  # 120.0 is inside
        v = rules.judge({"ok": True, "t0_epoch": 200, "duration_s": 10},
                        {}, s)
        self.assertNotIn("cotenant", v["reasons"])  # nothing at 199..211

    def test_missing_samples_invalidate(self):
        v = rules.judge({"ok": True, "t0_epoch": 100, "duration_s": 10}, {}, [])
        self.assertFalse(v["valid"])
        self.assertIn("no-host-samples", v["reasons"])


class CgroupTest(unittest.TestCase):
    def test_anon_above_16_gib_invalidates(self):
        v = rules.judge({"ok": True, "t0_epoch": 1, "duration_s": 1},
                        {"cgroup_anon_bytes": 17 << 30,
                         "cgroup_memory_current_bytes": 18 << 30},
                        [sample(1.0, 0)])
        self.assertIn("cgroup-anon", v["reasons"])

    def test_current_above_20_gib_invalidates(self):
        v = rules.judge({"ok": True, "t0_epoch": 1, "duration_s": 1},
                        {"cgroup_anon_bytes": 2 << 30,
                         "cgroup_memory_current_bytes": 21 << 30},
                        [sample(1.0, 0)])
        self.assertIn("cgroup-current", v["reasons"])

    def test_unknown_cgroup_is_not_a_failure(self):
        v = rules.judge({"ok": True, "t0_epoch": 1, "duration_s": 1},
                        {"cgroup_anon_bytes": None,
                         "cgroup_memory_current_bytes": None},
                        [sample(1.0, 0)])
        self.assertTrue(v["valid"], v)


class FailedBootTest(unittest.TestCase):
    def test_failed_boot_is_invalid_but_has_no_cotenant_reason(self):
        v = rules.judge({"ok": False, "error": "probe timed out",
                         "t0_epoch": 1, "duration_s": 1},
                        {"cgroup_anon_bytes": 1 << 30,
                         "cgroup_memory_current_bytes": 1 << 30},
                        [sample(1.0, 0)])
        self.assertFalse(v["valid"])
        self.assertEqual(v["reasons"], ["boot-failed"])


class SectorTest(unittest.TestCase):
    def delta(self, **kw):
        return {dev: {"reads": 1, "sectors": sec} for dev, sec in kw.items()}

    def test_counts_backing_disk_only(self):
        # The C.1 triple count: vda + its partitions + every loop device.
        d = self.delta(vda=14982500, vda1=100, vda2=14982400,
                       vda14=14982300, loop0=5000000, loop1=4000000,
                       **{"dm-0": 900}
                       )
        dev, sectors, all_sectors = rules.backing_disk_sectors(d)
        self.assertEqual(dev, "vda")
        self.assertEqual(sectors, 14982500)
        self.assertEqual(all_sectors, 14982500 + 100 + 14982400 + 14982300
                         + 5000000 + 4000000 + 900)

    def test_prefers_vda_even_if_another_disk_sorts_first(self):
        d = self.delta(**{"sda": 10, "vda": 20})
        self.assertEqual(rules.backing_disk_sectors(d)[:2], ("vda", 20))

    def test_falls_back_to_first_whole_disk(self):
        d = self.delta(**{"sdb": 7, "sdb1": 7, "loop3": 99})
        self.assertEqual(rules.backing_disk_sectors(d)[:2], ("sdb", 7))

    def test_nvme_whole_disk_is_recognised(self):
        d = self.delta(**{"nvme0n1": 5, "nvme0n1p1": 5})
        self.assertEqual(rules.backing_disk_sectors(d, prefer="")[:2],
                         ("nvme0n1", 5))

    def test_no_whole_disk_returns_zero(self):
        d = self.delta(**{"loop0": 5, "dm-0": 6, "vda1": 7})
        dev, sectors, all_sectors = rules.backing_disk_sectors(d)
        self.assertEqual((dev, sectors), ("", 0))
        self.assertEqual(all_sectors, 18)

    def test_string_values_are_tolerated(self):
        d = {"vda": {"reads": "1", "sectors": "42"}}
        self.assertEqual(rules.backing_disk_sectors(d)[:2], ("vda", 42))


class HostJoinTest(unittest.TestCase):
    def test_join_records_window_max_and_over_count(self):
        rows = ["t_epoch,iso,load1,load5,busy,qemu_other_cpu_pct,n_other_qemu,"
                "pswpin,pswpout,mem_available_kb,our_vmswap_kb,other_qemu_pids",
                "99.0,x,3.0,3.0,0.10,900.0,1,0,0,1000,0,",
                "101.0,x,5.0,3.0,0.20,10.0,1,0,0,1000,0,",
                "105.0,x,9.0,3.0,0.40,250.0,1,0,0,1000,0,",
                "120.0,x,2.0,3.0,0.10,0.0,0,0,0,1000,0,"]
        with tempfile.TemporaryDirectory() as tmp:
            sampler = os.path.join(tmp, "s.csv")
            boot = os.path.join(tmp, "b.json")
            meta = os.path.join(tmp, "h.json")
            with open(sampler, "w") as fh:
                fh.write("\n".join(rows) + "\n")
            with open(boot, "w") as fh:
                fh.write('{"t0_epoch": 100.0, "duration_s": 10.0}')
            with open(meta, "w") as fh:
                fh.write('{"load1_before": "4.0"}')
            m = rules.join_host(sampler, boot, meta)
        # 99.0 is outside (t0-1 = 99.0 inclusive) -- it is included, and its
        # 900% sample is what makes the join strict; the boot is invalid.
        self.assertEqual(m["cotenant_max_pct"], "900.0")
        self.assertEqual(m["cotenant_samples"], 3)
        self.assertEqual(m["cotenant_samples_over"], 2)
        self.assertEqual(m["load1_max"], "9.00")


if __name__ == "__main__":
    unittest.main()
