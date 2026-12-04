#!/usr/bin/env python3
"""test_step6.py -- unit tests for the Step 6 runner additions.

Covers the three changes the Step 6 matrix needs:
  * per-arm mount mode (session F: A0/A1 loop, A4/A9/A10 file-backed);
  * the app-namespace verdict, which is what proves a file-backed arm has
    no loop device (fed synthetic mountinfo here);
  * warm mode for a multi-arm schedule: the first --warmup runs of every
    arm block are priming runs flagged warmup=1, so each production warm run
    follows a same-arm run;
  * frozen-pcluster image selection for A9/A10 (unique tagged image).

Run with the analysis venv or system python3 (no third-party imports):
  python3 -m unittest bench/test_step6.py
"""
import importlib.util
import os
import shutil
import tempfile
import types
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))


def load(name):
    path = os.path.join(HERE, name)
    spec = importlib.util.spec_from_file_location(
        name.replace("-", "_").replace(".py", ""), path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


guest = load("guest-run.py")

ARMS12 = ["A0", "A1", "A1b", "A2", "A3", "A4", "A5", "A6", "A7", "A8",
          "A9", "A10"]


class TestMountModes(unittest.TestCase):
    def test_global_modes(self):
        self.assertEqual(guest.parse_mount_modes("loop", ["A0", "A4"]),
                         {"A0": "loop", "A4": "loop"})
        self.assertEqual(guest.parse_mount_modes("noloop", ["A4"]),
                         {"A4": "noloop"})

    def test_per_arm_map_used_by_session_f(self):
        spec = "A0:loop,A1:loop,A4:noloop,A9:noloop,A10:noloop"
        self.assertEqual(
            guest.parse_mount_modes(spec, ["A0", "A1", "A4", "A9", "A10"]),
            {"A0": "loop", "A1": "loop", "A4": "noloop", "A9": "noloop",
             "A10": "noloop"})

    def test_unlisted_arms_default_to_loop(self):
        modes = guest.parse_mount_modes("A4:noloop", ["A0", "A4"])
        self.assertEqual(modes, {"A0": "loop", "A4": "noloop"})

    def test_bad_entries_are_rejected(self):
        with self.assertRaises(SystemExit):
            guest.parse_mount_modes("A4:file", ["A4"])
        with self.assertRaises(SystemExit):
            guest.parse_mount_modes("A4", ["A4"])  # no colon and not a mode
        with self.assertRaises(SystemExit):
            guest.parse_mount_modes("A99:loop", ["A4"])

    def test_noloop_is_erofs_only(self):
        # squashfs has no file-backed mount, so noloop on A1 is a user error
        guest.validate_mount_modes({"A4": "noloop", "A9": "noloop"})
        with self.assertRaises(SystemExit):
            guest.validate_mount_modes({"A1": "noloop"})

    def test_fstype_map(self):
        self.assertEqual(guest.fstype("A0"), "squashfs")
        self.assertEqual(guest.fstype("A3"), "squashfs")
        for arm in ("A4", "A5", "A6", "A7", "A8", "A9", "A10"):
            self.assertEqual(guest.fstype(arm), "erofs")


class TestAppNamespace(unittest.TestCase):
    """app_ns_verdict() on synthetic mountinfo, with real image paths."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="step6-test-")
        self._work = guest.WORK
        guest.WORK = self.tmp
        for snap, _rev in guest.SNAPS:
            d = os.path.join(self.tmp, snap, "img")
            os.makedirs(d)
            for arm in ("A1", "A9"):
                with open(os.path.join(d, f"{arm}_P16384.img"
                                       if arm == "A9" else f"{arm}.img"),
                          "w") as fh:
                    fh.write("x")

    def tearDown(self):
        guest.WORK = self._work
        shutil.rmtree(self.tmp)

    def line(self, mnt, fstype, src, opts="ro,relatime"):
        return f"36 35 0:32 / {mnt} {opts} master:277 - {fstype} {src} rw"

    def entries(self, arm, kind):
        out = []
        for i, (snap, rev) in enumerate(guest.SNAPS):
            img = guest.image_path(snap, rev, arm)
            src = img if kind == "file" else f"/dev/loop{20 + i}"
            out.append(self.line(f"/snap/{snap}/{rev}", guest.fstype(arm), src))
        return out

    def test_file_backed_arm_has_no_loop(self):
        arm, mode = "A9", "noloop"
        ents = guest.parse_mountinfo(self.entries(arm, "file"))
        detail, ok = guest.app_ns_verdict(ents, arm, mode, {})
        self.assertTrue(ok, detail)
        self.assertIn("firefox=file", detail)

    def test_file_backed_arm_with_its_own_loop_device_fails(self):
        arm, mode = "A9", "noloop"
        ents = guest.parse_mountinfo(self.entries(arm, "file"))
        img = guest.image_path("firefox", "9263", arm)
        detail, ok = guest.app_ns_verdict(ents, arm, mode, {"/dev/loop31": img})
        self.assertFalse(ok)
        self.assertIn("firefox=", detail)

    def test_loop_arm_shows_a_loop_device_backed_by_the_image(self):
        arm, mode = "A1", "loop"
        ents = guest.parse_mountinfo(self.entries(arm, "loop"))
        backing = {}
        for i, (snap, _rev) in enumerate(guest.SNAPS):
            backing[f"/dev/loop{20 + i}"] = guest.image_path(snap, "r", arm)
        # image_path ignores the rev for non-A0 arms, so the map is consistent
        detail, ok = guest.app_ns_verdict(ents, arm, mode, backing)
        self.assertTrue(ok, detail)
        self.assertIn("firefox=loop", detail)

    def test_missing_path_fails(self):
        arm, mode = "A9", "noloop"
        ents = guest.parse_mountinfo(self.entries(arm, "file")[:-1])
        detail, ok = guest.app_ns_verdict(ents, arm, mode, {})
        self.assertFalse(ok)
        self.assertIn("mesa-2604=absent", detail)

    def test_wrong_source_fails(self):
        arm, mode = "A9", "noloop"
        lines = self.entries(arm, "file")
        lines[0] = self.line("/snap/firefox/9263", "erofs", "/dev/loop20")
        ents = guest.parse_mountinfo(lines)
        _, ok = guest.app_ns_verdict(ents, arm, mode, {"/dev/loop20": "/other"})
        self.assertFalse(ok)


class TestWarmSchedule(unittest.TestCase):
    def test_multi_arm_warm_has_one_priming_run_per_arm(self):
        args = types.SimpleNamespace(seed=20261206, warmup=1)
        plan = guest.schedule(args, ARMS12, 10, "warm")
        self.assertEqual(len(plan), len(ARMS12) * 11)
        blocks = {}
        for block, arm, pos, warmup in plan:
            blocks.setdefault(block, []).append((arm, pos, warmup))
        self.assertEqual(len(blocks), len(ARMS12))
        for rows in blocks.values():
            arms = {a for a, _p, _w in rows}
            self.assertEqual(len(arms), 1)          # one arm per block
            self.assertEqual([p for _a, p, _w in rows], list(range(1, 12)))
            self.assertEqual([w for _a, _p, w in rows], [1] + [0] * 10)
        # every production run follows a same-arm run
        prev = None
        for _b, arm, _p, warmup in plan:
            if not warmup:
                self.assertEqual(prev, arm)
            prev = arm

    def test_warmup_two_primes_twice(self):
        args = types.SimpleNamespace(seed=1, warmup=2)
        plan = guest.schedule(args, ["A0", "A4"], 3, "warm")
        self.assertEqual(len(plan), 2 * 5)
        for block, _arm, _pos, warmup in plan:
            if block == 1:
                self.assertEqual(warmup, _pos <= 2)

    def test_warm_blocks_are_shuffled_but_complete(self):
        args = types.SimpleNamespace(seed=7, warmup=1)
        arm_order = [arm for _b, arm, pos, _w in
                     guest.schedule(args, ARMS12, 1, "warm") if pos == 1]
        self.assertEqual(sorted(arm_order), sorted(ARMS12))
        self.assertNotEqual(arm_order, ARMS12)   # seed 7 permutes

    def test_cold_blocks_flag_only_the_leading_warmup_blocks(self):
        args = types.SimpleNamespace(seed=20261203, warmup=6)
        blocks = guest.cold_blocks(args, ARMS12, 6 + 30)
        self.assertEqual(len(blocks), 36)
        for blk in blocks:
            self.assertEqual(sorted(blk["order"]), sorted(ARMS12))
            self.assertEqual(blk["warmup"], blk["block"] <= 6)


class TestFrozenImageSelection(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="step6-img-")
        self._work = guest.WORK
        guest.WORK = self.tmp
        self.dir = os.path.join(self.tmp, "firefox", "img")
        os.makedirs(self.dir)

    def tearDown(self):
        guest.WORK = self._work
        shutil.rmtree(self.tmp)

    def touch(self, name):
        open(os.path.join(self.dir, name), "w").close()

    def test_a9_uses_the_single_frozen_image(self):
        self.touch("A9_P16384.img")
        self.assertEqual(guest.image_path("firefox", "9263", "A9"),
                         os.path.join(self.dir, "A9_P16384.img"))

    def test_ambiguous_sweep_is_an_error(self):
        self.touch("A9_P16384.img")
        self.touch("A9_P32768.img")
        with self.assertRaises(RuntimeError):
            guest.image_path("firefox", "9263", "A9")

    def test_untagged_image_wins(self):
        self.touch("A9.img")
        self.touch("A9_P16384.img")
        self.assertEqual(guest.image_path("firefox", "9263", "A9"),
                         os.path.join(self.dir, "A9.img"))

    def test_a0_is_the_shipped_snap(self):
        self.assertEqual(guest.image_path("firefox", "9263", "A0"),
                         f"{guest.PAYLOAD_DIR}/firefox_9263.snap")


if __name__ == "__main__":
    unittest.main()
