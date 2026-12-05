"""Tests for the bridge's DPAPI-protected device file."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(tempfile.mkdtemp(prefix="remote-mac-bridge-test-"))
os.environ["LOCALAPPDATA"] = str(ROOT)
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import remote_mac_bridge as bridge  # noqa: E402

CFG = {"target": "tester@192.168.50.46", "service_port": 8766}
SECRET = bytes(range(32))


@unittest.skipUnless(os.name == "nt", "DPAPI is Windows-only")
class DeviceStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        os.environ["LOCALAPPDATA"] = str(ROOT)
        try:
            bridge.device_path().unlink()
        except FileNotFoundError:
            pass

    def test_dpapi_roundtrip(self):
        blob = bridge.protect_bytes(SECRET)
        self.assertNotEqual(blob, SECRET)
        self.assertEqual(bridge.unprotect_bytes(blob), SECRET)

    def test_save_and_load_device(self):
        bridge.save_device(CFG, "a" * 32, SECRET, "Test PC")
        self.assertTrue(bridge.device_path().is_file())
        loaded = bridge.load_device(CFG)
        self.assertIsNotNone(loaded)
        self.assertEqual(loaded["deviceId"], "a" * 32)
        self.assertEqual(loaded["secret"], SECRET)
        self.assertEqual(loaded["label"], "Test PC")
        raw = bridge.device_path().read_text(encoding="utf-8")
        self.assertNotIn(SECRET.hex(), raw)
        self.assertNotIn(SECRET.decode("latin-1"), raw)

    def test_target_change_requires_reenrollment(self):
        bridge.save_device(CFG, "b" * 32, SECRET, "Test PC")
        other = dict(CFG, target="tester@192.168.60.46")
        self.assertIsNone(bridge.load_device(other))

    def test_corrupt_file_is_not_used(self):
        bridge.device_path().parent.mkdir(parents=True, exist_ok=True)
        bridge.device_path().write_text("{not json", encoding="utf-8")
        self.assertIsNone(bridge.load_device(CFG))

    def test_delete_device_is_idempotent(self):
        bridge.save_device(CFG, "c" * 32, SECRET, "Test PC")
        self.assertTrue(bridge.delete_device())
        self.assertFalse(bridge.delete_device())


if __name__ == "__main__":
    unittest.main()
