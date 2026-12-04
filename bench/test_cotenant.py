#!/usr/bin/env python3
"""test_cotenant.py -- unit tests for the Step 3e co-tenant guard.

Covers the three pieces the pre-registration names:
  * host-gate.py must not count our own qemu as a co-tenant, whether it is
    identified by PID (--our-pid-file), by MAC or by -name; and it must
    exclude a process without a mac= token only via those identifiers;
  * host-gate.py /window must report the co-tenant samples joined to a launch
    window, including the peak used by the validity rule;
  * guest-run.py must set valid=0 with reason `cotenant` when any synthetic
    joined sample exceeds the threshold (the "feed the joiner a synthetic
    sampler log" smoke test), and must replay such a run inside its block.

Run with the analysis venv (numpy only needs to exist for import parity):
  python3 -m unittest bench/test_cotenant.py
or with the system python3 (no third-party imports here).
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


def argv(*tokens):
    return [t.encode() for t in tokens]


class TestOwnQemuDetection(unittest.TestCase):
    OUR_MAC = "52:54:00:5a:00:01"
    OUR_NAME = "erofs-erofsbench"

    def classify(self, tokens, pid=100, our_pid=None):
        return gate.parse_qemu_argv(
            argv(*tokens), pid=pid, our_mac=self.OUR_MAC,
            our_name=self.OUR_NAME, our_pid=our_pid)

    def test_own_vm_by_mac(self):
        info = self.classify([
            "/usr/bin/qemu-system-x86_64", "-name", self.OUR_NAME,
            "-device", f"virtio-net-pci,netdev=net0,mac={self.OUR_MAC}"])
        self.assertTrue(info["ours"])
        self.assertEqual(info["mac"], self.OUR_MAC)
        self.assertEqual(info["name"], self.OUR_NAME)

    def test_own_vm_by_pid_when_mac_is_absent(self):
        # no mac= token at all (e.g. a tap/netdev without an explicit MAC)
        info = self.classify(["/usr/bin/qemu-system-x86_64", "-m", "8G"],
                             pid=100, our_pid=100)
        self.assertTrue(info["ours"])
        self.assertEqual(info["mac"], "")

    def test_own_vm_by_pid_when_mac_file_is_wrong(self):
        # a stale/mistyped MAC must not turn our own VM into a co-tenant
        info = gate.parse_qemu_argv(
            argv("/usr/bin/qemu-system-x86_64", "-device",
                 "virtio-net-pci,mac=52:54:00:de:ad:be"),
            pid=100, our_mac="52:54:00:5a:00:01",
            our_name="erofs-erofsbench", our_pid=100)
        self.assertTrue(info["ours"])

    def test_own_vm_by_name_when_mac_is_upper_case(self):
        info = self.classify([
            "/usr/bin/qemu-system-x86_64", "-name", self.OUR_NAME,
            "-device", "virtio-net-pci,mac=52:54:00:5A:00:01"])
        self.assertTrue(info["ours"])

    def test_other_agents_vm_is_not_ours(self):
        for pid in (200, 300):
            info = self.classify(
                ["/usr/bin/qemu-system-x86_64", "-name", "erofs-t32b1",
                 "-device",
                 f"virtio-net-pci,mac=52:54:00:5a:00:0{pid // 100 + 2}"],
                pid=pid, our_pid=100)
            self.assertFalse(info["ours"], pid)


class TestWindowJoin(unittest.TestCase):
    def setUp(self):
        self._saved = list(gate.SAMPLES)
        gate.SAMPLES.clear()
        base = 1_800_000_000.0
        # samples 0.5 s apart covering [base, base+4]; sample 2 is a burst
        for i, (busy, other) in enumerate(
                [(0.05, 0.0), (0.08, 40.0), (0.09, 350.0), (0.07, 20.0)]):
            gate.SAMPLES.append({"t": base + 0.5 * i, "load1": 1.0,
                                 "load5": 1.0, "busy": busy,
                                 "qemu_other_cpu_pct": other, "n_other": 1})

    def tearDown(self):
        gate.SAMPLES[:] = self._saved

    def test_window_reports_peak_and_mean(self):
        base = 1_800_000_000.0
        w = gate.window(base, base + 3.0)
        # the join includes one 1 s sample of slop on each side
        self.assertEqual(w["n"], 4)
        self.assertEqual(w["max_qemu_other_cpu_pct"], 350.0)
        self.assertAlmostEqual(w["mean_qemu_other_cpu_pct"],
                               (0.0 + 40.0 + 350.0 + 20.0) / 4)

    def test_gate_blocks_on_cotenant_mean(self):
        # samplers are "now"-relative, so rebuild them at the current time
        gate.SAMPLES.clear()
        import time
        now = time.time()
        for i in range(10):
            gate.SAMPLES.append({"t": now - 9 + i, "load1": 1.0, "load5": 1.0,
                                 "busy": 0.05, "qemu_other_cpu_pct": 150.0,
                                 "n_other": 1})
        snap = gate.snapshot(16.0, 0.50, 100.0)
        self.assertFalse(snap["ok"])
        self.assertIn("cotenant-qemu", snap["blocked_by"])
        for s in gate.SAMPLES:
            s["qemu_other_cpu_pct"] = 90.0
        snap = gate.snapshot(16.0, 0.50, 100.0)
        self.assertTrue(snap["ok"], snap)


class TestCotenantValidity(unittest.TestCase):
    """The joiner: a synthetic sampler log -> valid=0 reason `cotenant`."""

    def hw(self, pcts):
        base = 1_800_000_000.0
        return {"n": len(pcts),
                "max_load1": 2.0, "mean_busy": 0.05,
                "mean_qemu_other_cpu_pct": sum(pcts) / len(pcts),
                "max_qemu_other_cpu_pct": max(pcts),
                "samples": [[base + i, 2.0, 0.05, p]
                            for i, p in enumerate(pcts)]}

    def test_quiet_window_is_valid(self):
        self.assertFalse(guest.cotenant_exceeded(self.hw([0.0, 40.0, 90.0]), 100.0))

    def test_burst_window_is_cotenant(self):
        self.assertTrue(guest.cotenant_exceeded(self.hw([0.0, 400.0, 20.0]), 100.0))
        self.assertEqual(guest.cotenant_peak(self.hw([0.0, 400.0, 20.0])), 400.0)

    def test_peak_falls_back_to_summary_when_samples_absent(self):
        hw = {"n": 2, "mean_qemu_other_cpu_pct": 120.0,
              "max_qemu_other_cpu_pct": 130.0, "samples": []}
        self.assertTrue(guest.cotenant_exceeded(hw, 100.0))

    def test_reason_is_replayable(self):
        self.assertTrue(guest.is_contention_reason("cotenant"))
        self.assertTrue(guest.is_contention_reason("cotenant;contention-steal-0.010"))
        self.assertTrue(guest.is_contention_reason("contention-host-busy-0.60"))
        self.assertFalse(guest.is_contention_reason("no-window"))

    def test_should_replace_uses_the_int_valid_column(self):
        # regression: `row["valid"] == "0"` compared an int to a string, so
        # attempt 2 never queued a replacement for 47 invalid runs
        bad = {"valid": 0, "invalid_reason": "cotenant"}
        self.assertTrue(guest.should_replace(bad, warmup=False))
        self.assertFalse(guest.should_replace(bad, warmup=True))
        self.assertFalse(guest.should_replace(
            {"valid": 1, "invalid_reason": ""}, warmup=False))
        self.assertFalse(guest.should_replace(
            {"valid": 0, "invalid_reason": "no-window"}, warmup=False))
        self.assertTrue(guest.should_replace(
            {"valid": "0", "invalid_reason": "contention-host-busy-0.60"},
            warmup=False))

    def test_threshold_is_strictly_greater(self):
        self.assertFalse(guest.cotenant_exceeded(self.hw([100.0]), 100.0))

    def test_session_meta_update_defines_every_key(self):
        # regression: the first Step 3e attempt wrote row 1 and then died in
        # the meta update on an undefined name, aborting the session
        import types
        opts = types.SimpleNamespace(gate_waited_total=12.34,
                                     cotenant_waited_total=5.6,
                                     cotenant_waits=2, _gate_base="http://x")
        meta = {}
        out = guest.update_session_meta(meta, opts, {"A1": 0}, 7)
        self.assertEqual(out["last_run"], 7)
        self.assertEqual(out["replacements"], {"A1": 0})
        self.assertEqual(out["gate_waited_total_s"], 12.3)
        self.assertEqual(out["cotenant_waited_total_s"], 5.6)
        self.assertEqual(out["cotenant_waits"], 2)
        self.assertEqual(out["gate_url_used"], "http://x")


if __name__ == "__main__":
    sys.exit(unittest.main())
