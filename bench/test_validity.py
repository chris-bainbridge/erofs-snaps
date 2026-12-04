#!/usr/bin/env python3
"""test_validity.py -- Step 6 amendment 1/1a validity-rule unit tests.

Two pre-registered changes are pinned here:

  * co-tenant/load/busy/steal validity is judged on a FIXED 3 s window from
    exec instead of the whole launch window, so a slow run is not penalised
    more often than a fast one.  The synthetic case is the one the
    amendment names: a 6 s run with a co-tenant spike at 4.5 s must stay
    VALID (it would have been invalid under the old whole-window rule);
  * the `swap` reason, as narrowed by amendment 1a: a run is invalid iff
    (i) our own qemu's VmSwap grows across the run window, (ii) fincore/
    mincore reports a non-resident page of the RAM session's disk files
    (before and after the run), or (iii) host MemAvailable < 8 GiB.
    Host-wide pswpin/pswpout is a covariate only: a busy host swap file must
    NOT invalidate anything (that was amendment 1, and it made every run
    invalid on this shared host).

Synthetic sampler logs only: no VM, no host measurement.  Run with the
system python3 (no third-party imports):
  python3 -m unittest bench/test_validity.py
"""
import importlib.util
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))


def load(name):
    path = os.path.join(HERE, name)
    spec = importlib.util.spec_from_file_location(
        name.replace("-", "_").replace(".py", ""), path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


gate = load("host-gate.py")
guest = load("guest-run.py")

BASE = 1_800_000_000.0


def sample(t, *, load1=1.0, busy=0.05, other=0.0, pswpin=0, pswpout=0,
           mem_kb=30 * 1024 * 1024, vmswap_kb=0):
    return {"t": t, "load1": load1, "load5": 1.0, "busy": busy,
            "qemu_other_cpu_pct": other, "n_other": 1,
            "pswpin": pswpin, "pswpout": pswpout,
            "mem_available_kb": mem_kb, "our_vmswap_kb": vmswap_kb}


def residency(nonresident, ok=True, method="fincore+mincore"):
    return {"ok": ok, "nonresident_pages": nonresident, "method": method,
            "files": []}


class TestWindowStats(unittest.TestCase):
    def test_busy_cotenant_and_join_slop(self):
        samples = [sample(BASE + i, busy=0.10 * i, other=40.0 * i)
                   for i in range(4)]
        w = gate.window_stats(samples, BASE, BASE + 3.0)
        self.assertEqual(w["n"], 4)          # 1 s slop on each side
        self.assertAlmostEqual(w["mean_busy"], (0 + 0.1 + 0.2 + 0.3) / 4)
        self.assertEqual(w["max_qemu_other_cpu_pct"], 120.0)

    def test_swap_counters_are_covariate_deltas(self):
        samples = [sample(BASE, pswpin=5, pswpout=10),
                   sample(BASE + 1, pswpin=5, pswpout=12),
                   sample(BASE + 2, pswpin=8, pswpout=12)]
        w = gate.window_stats(samples, BASE, BASE + 3.0)
        self.assertEqual(w["pswpin_delta"], 3)
        self.assertEqual(w["pswpout_delta"], 2)
        self.assertEqual(w["min_mem_available_kb"], 30 * 1024 * 1024)

    def test_our_vmswap_delta(self):
        samples = [sample(BASE, vmswap_kb=0), sample(BASE + 1, vmswap_kb=0),
                   sample(BASE + 2, vmswap_kb=4096)]
        w = gate.window_stats(samples, BASE, BASE + 3.0)
        self.assertEqual(w["our_vmswap_delta_kb"], 4096)
        self.assertEqual(w["our_vmswap_max_kb"], 4096)

    def test_missing_new_fields_are_null_not_zero(self):
        old = [{"t": BASE, "load1": 1.0, "load5": 1.0, "busy": 0.05,
                "qemu_other_cpu_pct": 0.0, "n_other": 1}]
        w = gate.window_stats(old, BASE, BASE + 3.0)
        self.assertIsNone(w["pswpin_delta"])
        self.assertIsNone(w["min_mem_available_kb"])
        self.assertIsNone(w["our_vmswap_delta_kb"])

    def test_empty_window(self):
        w = gate.window_stats([], BASE, BASE + 3.0)
        self.assertEqual(w["n"], 0)
        self.assertIn("error", w)


class TestResidencyScan(unittest.TestCase):
    """The host-side residency measurement itself (fincore + mincore)."""

    def setUp(self):
        import tempfile
        self.dir = tempfile.mkdtemp(prefix="hgres-", dir=None)
        self.path = os.path.join(self.dir, "disk.qcow2")

    def tearDown(self):
        import shutil
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_sparse_file_counts_only_allocated_pages(self):
        with open(self.path, "wb") as fh:
            fh.write(b"A" * (2 * 4096))
            fh.seek(8 * 1024 * 1024)
            fh.write(b"B" * 4096)
        st = gate.mincore_nonresident_pages(self.path)
        self.assertEqual(st["nonresident_pages"], 0)
        self.assertEqual(st["pages_scanned"], 3)
        fc = gate.fincore_pages(self.path)
        self.assertEqual(fc["evicted_pages"], 0)

    def test_unconfigured_dir_is_not_a_pass(self):
        st = gate.residency_status("")
        self.assertFalse(st["ok"])
        self.assertIn("error", st)
        self.assertIsNone(guest.residency_nonresident(st))

    def test_files_and_aggregate(self):
        with open(self.path, "wb") as fh:
            fh.write(b"A" * 8192)
        with open(os.path.join(self.dir, "VARS.fd"), "wb") as fh:
            fh.write(b"V" * 4096)
        with open(os.path.join(self.dir, "ignore.txt"), "w") as fh:
            fh.write("x")
        st = gate.residency_status(self.dir)
        self.assertTrue(st["ok"])
        self.assertEqual(st["nonresident_pages"], 0)
        self.assertEqual(len(st["files"]), 2)
        self.assertEqual(guest.residency_nonresident(st), 0)
        self.assertEqual(st["files"][0]["method"] if "method" in st["files"][0]
                         else st["method"], st["method"])


class TestFixedGuardWindow(unittest.TestCase):
    """The amendment's headline case: slow run, late spike, still valid."""

    def long_run(self):
        # 0..6 s, quiet on the guard side; a co-tenant starts at 4.5 s
        return [sample(BASE + 0.5 * i,
                       other=(500.0 if 0.5 * i >= 4.5 else 0.0))
                for i in range(13)]

    def test_spike_at_4_5s_is_outside_the_3s_guard_window(self):
        samples = self.long_run()
        guard = gate.window_stats(samples, BASE, BASE + guest.VALIDITY_WINDOW_S)
        self.assertEqual(guest.VALIDITY_WINDOW_S, 3.0)
        self.assertEqual(guard["max_qemu_other_cpu_pct"], 0.0)
        self.assertEqual(guest.guard_reasons(guard, 0.001), [])

    def test_the_old_whole_window_rule_would_have_invalidated_it(self):
        samples = self.long_run()
        whole = gate.window_stats(samples, BASE, BASE + 6.0)
        self.assertEqual(whole["max_qemu_other_cpu_pct"], 500.0)
        self.assertIn("cotenant", guest.guard_reasons(whole, 0.001))

    def test_spike_inside_the_guard_window_invalidates(self):
        samples = [sample(BASE + 0.5 * i, other=(500.0 if i == 2 else 0.0))
                   for i in range(7)]
        guard = gate.window_stats(samples, BASE, BASE + 3.0)
        self.assertIn("cotenant", guest.guard_reasons(guard, 0.001))

    def test_busy_and_steal_rules(self):
        busy = [sample(BASE + i, busy=0.80) for i in range(4)]
        guard = gate.window_stats(busy, BASE, BASE + 3.0)
        self.assertIn("contention-host-busy-0.80",
                      guest.guard_reasons(guard, 0.001))
        quiet = gate.window_stats([sample(BASE + i) for i in range(4)],
                                  BASE, BASE + 3.0)
        self.assertIn("contention-steal-0.200",
                      guest.guard_reasons(quiet, 0.20))

    def test_missing_window_and_unknown_steal(self):
        reasons = guest.guard_reasons({"n": 0}, None)
        self.assertIn("contention-host-stats-missing", reasons)
        self.assertIn("contention-steal-unknown", reasons)


class TestSwapReason(unittest.TestCase):
    def win(self, samples=None, **kw):
        samples = samples or [sample(BASE + i, **kw) for i in range(4)]
        return gate.window_stats(samples, BASE, BASE + 4.0)

    def quiet(self, **kw):
        return guest.swap_reasons(self.win(**kw),
                                  residency_before=residency(0),
                                  residency_after=residency(0),
                                  require_residency=True)

    def test_quiet_window_has_no_swap_reason(self):
        self.assertEqual(self.quiet(), [])

    def test_our_vmswap_growth_invalidates(self):
        w = self.win([sample(BASE, vmswap_kb=0), sample(BASE + 1, vmswap_kb=0),
                      sample(BASE + 2, vmswap_kb=20480)])
        reasons = guest.swap_reasons(w, residency_before=residency(0),
                                     residency_after=residency(0))
        self.assertIn("swap-vmswap-20480kB", reasons)

    def test_vmswap_constant_is_fine(self):
        w = self.win([sample(BASE + i, vmswap_kb=4096) for i in range(4)])
        self.assertEqual(guest.swap_reasons(w, residency_before=residency(0),
                                            residency_after=residency(0)), [])

    def test_host_wide_swap_traffic_alone_does_not_invalidate(self):
        # every sample swaps: this is the normal state of the shared host
        w = self.win([sample(BASE, pswpin=100, pswpout=5000),
                      sample(BASE + 1, pswpin=140, pswpout=6000),
                      sample(BASE + 2, pswpin=190, pswpout=7100)])
        self.assertGreater(w["pswpin_delta"], 0)
        self.assertGreater(w["pswpout_delta"], 0)
        self.assertEqual(guest.swap_reasons(w, residency_before=residency(0),
                                            residency_after=residency(0),
                                            require_residency=True), [])

    def test_nonresident_before_invalidates(self):
        reasons = guest.swap_reasons(self.win(), residency_before=residency(3),
                                     residency_after=residency(0),
                                     require_residency=True)
        self.assertIn("swap-nonresident-before-3", reasons)

    def test_nonresident_after_invalidates(self):
        reasons = guest.swap_reasons(self.win(), residency_before=residency(0),
                                     residency_after=residency(7),
                                     require_residency=True)
        self.assertIn("swap-nonresident-after-7", reasons)
        self.assertIn("swap", ";".join(reasons))

    def test_ram_session_needs_a_residency_answer(self):
        reasons = guest.swap_reasons(self.win(), residency_before=None,
                                     residency_after=None,
                                     require_residency=True)
        self.assertIn("contention-host-stats-missing-residency-before", reasons)
        self.assertIn("contention-host-stats-missing-residency-after", reasons)
        # a failed scan is not a zero either
        bad = {"ok": False, "error": "fincore failed", "nonresident_pages": None}
        self.assertIn("contention-host-stats-missing-residency-after",
                      guest.swap_reasons(self.win(), residency_before=residency(0),
                                         residency_after=bad,
                                         require_residency=True))

    def test_nvme_session_does_not_need_residency(self):
        self.assertEqual(guest.swap_reasons(self.win()), [])

    def test_mem_available_floor(self):
        w = self.win(mem_kb=7 * 1024 * 1024)
        self.assertTrue(any(r.startswith("swap-memavailable-")
                            for r in guest.swap_reasons(
                                w, residency_before=residency(0),
                                residency_after=residency(0))))
        # exactly 8 GiB is allowed (floor is a strict less-than)
        self.assertEqual(self.quiet(mem_kb=8 * 1024 * 1024), [])

    def test_missing_vmswap_is_missing_stats_not_a_pass(self):
        w = self.win()
        w.pop("our_vmswap_delta_kb")
        self.assertIn("contention-host-stats-missing-vmswap",
                      guest.swap_reasons(w, residency_before=residency(0),
                                         residency_after=residency(0)))

    def test_missing_swap_window_is_missing_stats(self):
        self.assertIn("contention-host-stats-missing-swap-window",
                      guest.swap_reasons({"n": 0}))

    def test_swap_window_is_not_the_guard_window(self):
        # a page swapped out at 4 s of a 6 s run: outside the 3 s guard
        # window, inside the run window, so it must still invalidate
        run_win = self.win([sample(BASE + 0.5 * i,
                                   vmswap_kb=(0 if 0.5 * i < 4.0 else 8192))
                            for i in range(13)])
        guard = gate.window_stats([sample(BASE + 0.5 * i) for i in range(13)],
                                  BASE, BASE + guest.VALIDITY_WINDOW_S)
        reasons = guest.guard_reasons(guard, 0.001, swap_win=run_win,
                                      residency_before=residency(0),
                                      residency_after=residency(0))
        self.assertIn("swap-vmswap-8192kB", reasons)


class TestReplacement(unittest.TestCase):
    def test_swap_rows_are_replayed_inside_the_block(self):
        self.assertTrue(guest.is_contention_reason("swap-pswpout-12"))
        self.assertTrue(guest.is_contention_reason("swap-vmswap-4096kB"))
        self.assertTrue(guest.is_contention_reason(
            "swap-nonresident-after-3"))
        self.assertTrue(guest.should_replace(
            {"valid": 0, "invalid_reason": "swap-memavailable-7000MiB"},
            warmup=False))
        self.assertFalse(guest.should_replace(
            {"valid": 0, "invalid_reason": "no-window"}, warmup=False))


if __name__ == "__main__":
    sys.exit(unittest.main())
