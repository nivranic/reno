"""Tests for the bridge auto-unlock orchestration."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(tempfile.mkdtemp(prefix="remote-mac-bridge-auto-"))
os.environ["LOCALAPPDATA"] = str(ROOT)
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import lan_identity as lan  # noqa: E402
import remote_mac_bridge as bridge  # noqa: E402

CFG = {"target": "tester@192.168.50.46", "service_port": 8766}
DEVICE_ID = "d" * 32
SECRET = b"\x42" * 32
DEVICE = {"deviceId": DEVICE_ID, "secret": SECRET, "label": "Test PC"}
CURRENT = {
    "schema": 1,
    "ssid": "HomeNet-5G",
    "bssid": "02:11:22:33:44:55",
    "gateway_ip": "192.168.50.1",
    "gateway_mac": "02:11:22:33:44:66",
    "local_ip": "192.168.50.21",
    "prefix_length": 24,
    "network": "192.168.50.0/24",
    "target_ip": "192.168.50.46",
    "collected_at": 1796390203,
}
BASELINE = lan.make_baseline(CURRENT)


class FakeService:
    def __init__(self, challenge=None, unlock=None):
        self.calls = []
        self.challenge = challenge
        self.unlock = unlock

    def __call__(self, method, path, body=None, token="", device_flow=False, timeout=4.0):
        self.calls.append((method, path, body, token, device_flow))
        if path == "/api/device/challenge":
            return self.challenge or {"nonce": "nonce-for-test", "expiresAt": 999}
        if path == "/api/device/unlock":
            assert body["mac"] == expected_mac("nonce-for-test")
            return self.unlock or {"token": "session-token", "expiresAt": 1234}
        raise AssertionError("unexpected service path: " + path)


def expected_mac(nonce: str) -> str:
    message = (
        b"remote-mac-device-v1\n"
        + DEVICE_ID.encode("ascii")
        + b"\n"
        + nonce.encode("ascii")
    )
    return hmac.new(SECRET, message, hashlib.sha256).hexdigest()


class AutoUnlockTests(unittest.TestCase):
    def setUp(self) -> None:
        os.environ["LOCALAPPDATA"] = str(ROOT)
        try:
            bridge.device_path().unlink()
        except FileNotFoundError:
            pass
        self.bridge = bridge.Bridge(dict(CFG))

    def test_success_returns_a_device_session(self):
        service = FakeService()
        with mock.patch.object(bridge, "load_device", return_value=DEVICE), \
             mock.patch.object(self.bridge, "_tunnel_owned", return_value=True), \
             mock.patch.object(self.bridge, "_collect_current", return_value=CURRENT), \
             mock.patch.object(self.bridge, "_get_baseline", return_value=BASELINE), \
             mock.patch.object(self.bridge, "_service_request", side_effect=service):
            result = self.bridge.auto_unlock(True)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["token"], "session-token")
        self.assertEqual(result["authMethod"], "device")
        self.assertEqual(len(service.calls), 2)
        self.assertEqual(service.calls[0][1], "/api/device/challenge")
        self.assertEqual(service.calls[1][2]["remember"], True)

    def test_tunnel_not_owned_does_not_touch_the_service(self):
        service = FakeService()
        with mock.patch.object(self.bridge, "_tunnel_owned", return_value=False), \
             mock.patch.object(self.bridge, "_service_request", side_effect=service):
            result = self.bridge.auto_unlock(True)
        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], "transport_unknown")
        self.assertEqual(service.calls, [])

    def test_no_baseline_does_not_attempt_a_challenge(self):
        service = FakeService()
        with mock.patch.object(bridge, "load_device", return_value=DEVICE), \
             mock.patch.object(self.bridge, "_tunnel_owned", return_value=True), \
             mock.patch.object(self.bridge, "_collect_current", return_value=CURRENT), \
             mock.patch.object(self.bridge, "_get_baseline", return_value=None), \
             mock.patch.object(self.bridge, "_service_request", side_effect=service):
            result = self.bridge.auto_unlock(True)
        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], "no_baseline")
        self.assertEqual(service.calls, [])

    def test_different_network_is_not_home(self):
        service = FakeService()
        other = lan.make_baseline(dict(CURRENT, ssid="OtherNet"))
        with mock.patch.object(bridge, "load_device", return_value=DEVICE), \
             mock.patch.object(self.bridge, "_tunnel_owned", return_value=True), \
             mock.patch.object(self.bridge, "_collect_current", return_value=CURRENT), \
             mock.patch.object(self.bridge, "_get_baseline", return_value=other), \
             mock.patch.object(self.bridge, "_service_request", side_effect=service):
            result = self.bridge.auto_unlock(True)
        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], "not_home")
        self.assertIn("ssid_changed", result["reasons"])

    def test_no_device_is_not_enrolled(self):
        with mock.patch.object(bridge, "load_device", return_value=None), \
             mock.patch.object(self.bridge, "_tunnel_owned", return_value=True):
            result = self.bridge.auto_unlock(True)
        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], "not_enrolled")

    def test_corrupt_device_file_is_a_storage_failure(self):
        bridge.device_path().parent.mkdir(parents=True, exist_ok=True)
        bridge.device_path().write_text("{bad", encoding="utf-8")
        with mock.patch.object(bridge, "load_device", return_value=None), \
             mock.patch.object(self.bridge, "_tunnel_owned", return_value=True):
            result = self.bridge.auto_unlock(True)
        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], "storage_failed")

    def test_rate_limit_is_returned(self):
        def rate_limited(*args, **kwargs):
            raise bridge.BridgeError("rate_limited", "尝试次数过多")

        with mock.patch.object(bridge, "load_device", return_value=DEVICE), \
             mock.patch.object(self.bridge, "_tunnel_owned", return_value=True), \
             mock.patch.object(self.bridge, "_collect_current", return_value=CURRENT), \
             mock.patch.object(self.bridge, "_get_baseline", return_value=BASELINE), \
             mock.patch.object(self.bridge, "_service_request", side_effect=rate_limited):
            result = self.bridge.auto_unlock(True)
        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], "rate_limited")

    def test_network_result_hides_ssid_and_bssid(self):
        with mock.patch.object(bridge, "load_device", return_value=DEVICE), \
             mock.patch.object(self.bridge, "_collect_current", return_value=CURRENT), \
             mock.patch.object(self.bridge, "_get_baseline", return_value=BASELINE):
            result = self.bridge.network()
        self.assertTrue(result["ok"], result)
        self.assertTrue(result["evaluation"]["match"])
        dumped = json.dumps(result, ensure_ascii=False)
        self.assertNotIn("HomeNet-5G", dumped)
        self.assertNotIn("02:11:22:33:44:55", dumped)
        self.assertNotIn("02:11:22:33:44:66", dumped)

    def test_enroll_saves_a_new_device_after_registration(self):
        saved = {}

        def fake_save(cfg, device_id, secret, label):
            saved.update(
                {"device_id": device_id, "secret": secret, "label": label, "cfg": cfg}
            )

        with mock.patch.object(bridge, "load_device", return_value=None), \
             mock.patch.object(bridge, "save_device", side_effect=fake_save), \
             mock.patch.object(self.bridge, "_service_request", return_value={"ok": True}):
            result = self.bridge.enroll("human-token")
        self.assertTrue(result["ok"], result)
        self.assertEqual(saved["device_id"], result["deviceId"])
        self.assertEqual(len(saved["secret"]), 32)
        self.assertEqual(saved["cfg"]["target"], CFG["target"])

    def test_baseline_result_only_returns_an_id(self):
        with mock.patch.object(self.bridge, "_collect_current", return_value=CURRENT), \
             mock.patch.object(
                 self.bridge,
                 "_service_request",
                 return_value={"baseline": {"id": "abc123"}},
             ):
            result = self.bridge.set_baseline("human-token")
        self.assertEqual(result, {"ok": True, "baselineId": "abc123"})


if __name__ == "__main__":
    unittest.main()
