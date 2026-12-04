#!/usr/bin/env python3
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "bench"))
from qemu_blocks import image_filenames, validate  # noqa: E402


class QemuBlockTests(unittest.TestCase):
    def test_includes_recursive_backing_file(self):
        rows = [{"inserted": {"image": {
            "filename": "/var/lib/ucd-ram/bench/overlay.qcow2",
            "backing-image": {
                "filename": "/srv/vm/base.qcow2"}}}}]
        files = image_filenames(rows)
        self.assertEqual(files, [
            "/var/lib/ucd-ram/bench/overlay.qcow2",
            "/srv/vm/base.qcow2"])

    def test_rejects_backing_file_outside_ram(self):
        rows = [{"inserted": {"image": {
            "filename": "/var/lib/ucd-ram/bench/overlay.qcow2",
            "backing-image": {
                "filename": "/srv/vm/nvme-base.qcow2"}}}}]
        with self.assertRaisesRegex(ValueError, "outside="):
            validate(rows, "/var/lib/ucd-ram")


if __name__ == "__main__":
    unittest.main()
