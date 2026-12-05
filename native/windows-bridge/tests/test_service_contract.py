"""Contract test between the Windows bridge and a real Mac service instance."""

from __future__ import annotations

import base64
import json
import os
import secrets
import shutil
import sys
import tempfile
import threading
import unittest
import urllib.request
from contextlib import closing
from pathlib import Path
from unittest import mock

SERVICE_HOME = tempfile.mkdtemp(prefix="remote-mac-contract-service-")
BRIDGE_HOME = tempfile.mkdtemp(prefix="remote-mac-contract-bridge-")
os.environ["REMOTE_MAC_HOME"] = SERVICE_HOME
os.environ["REMOTE_MAC_MASTER_KEY_B64"] = (
    base64.urlsafe_b64encode(b"c" * 32).decode("ascii").rstrip("=")
)
os.environ["LOCALAPPDATA"] = BRIDGE_HOME
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "macos-service"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import lan_identity as lan  # noqa: E402
import remote_mac_bridge as bridge  # noqa: E402
import remote_mac_service as svc  # noqa: E402


def _fake_encrypt(text: str) -> str:
    return "test:" + base64.urlsafe_b64encode(text.encode("utf-8")).decode("ascii")


def _fake_decrypt(blob: str) -> str:
    if not blob.startswith("test:"):
        raise ValueError("not a test ciphertext")
    return base64.urlsafe_b64decode(blob[5:].encode("ascii")).decode("utf-8")


if svc.AESGCM is None:
    svc.encrypt_text = _fake_encrypt
    svc.decrypt_text = _fake_decrypt

DEVICE_ID = "1" * 32
SECRET = secrets.token_bytes(32)
CURRENT = {
    "schema": 1,
    "ssid": "ContractNet",
    "bssid": "02:aa:bb:cc:dd:01",
    "gateway_ip": "192.168.50.1",
    "gateway_mac": "02:aa:bb:cc:dd:02",
    "local_ip": "192.168.50.21",
    "prefix_length": 24,
    "network": "192.168.50.0/24",
    "target_ip": "192.168.50.46",
    "collected_at": 1796390203,
}
BASELINE = lan.make_baseline(CURRENT)


class ServiceServer:
    def __init__(self) -> None:
        self.server = svc.ThreadingHTTPServer(("127.0.0.1", 0), svc.Handler)
        self.server.daemon_threads = True
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = "http://127.0.0.1:%d" % self.server.server_address[1]
        self.port = self.server.server_address[1]

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)


SERVER: ServiceServer


def setUpModule() -> None:
    svc.init_db()
    svc.meta_set("paired", "1")
    global SERVER
    SERVER = ServiceServer()


def tearDownModule() -> None:
    SERVER.stop()
    shutil.rmtree(SERVICE_HOME, ignore_errors=True)
    shutil.rmtree(BRIDGE_HOME, ignore_errors=True)


def session_get(token: str):
    request = urllib.request.Request(SERVER.base + "/api/session", method="GET")
    request.add_header("Origin", "http://localhost:8766")
    request.add_header("Authorization", "Bearer " + token)
    with urllib.request.urlopen(request, timeout=5) as response:
        return json.loads(response.read())


class BridgeServiceContractTests(unittest.TestCase):
    def setUp(self) -> None:
        os.environ["LOCALAPPDATA"] = BRIDGE_HOME
        with closing(svc.connect()) as conn:
            conn.execute("DELETE FROM devices")
            conn.execute("DELETE FROM device_nonces")
            conn.execute("DELETE FROM sessions")
            conn.execute("DELETE FROM attempts")
            conn.execute("DELETE FROM audit")
            conn.execute("DELETE FROM meta WHERE key = ?", (svc.LAN_BASELINE_META,))
            conn.commit()
        try:
            bridge.device_path().unlink()
        except FileNotFoundError:
            pass
        self.human_token, _ = svc.new_session("totp", False)
        self.cfg = {
            "target": "tester@192.168.50.46",
            "service_port": SERVER.port,
        }
        self.bridge = bridge.Bridge(dict(self.cfg))
        svc.device_register(DEVICE_ID, SECRET, "Contract PC")

    def test_auto_unlock_uses_the_real_service_challenge_and_hmac(self):
        device = {"deviceId": DEVICE_ID, "secret": SECRET, "label": "Contract PC"}
        with mock.patch.object(bridge, "load_device", return_value=device), \
             mock.patch.object(self.bridge, "_tunnel_owned", return_value=True), \
             mock.patch.object(self.bridge, "_collect_current", return_value=CURRENT), \
             mock.patch.object(self.bridge, "_get_baseline", return_value=BASELINE):
            result = self.bridge.auto_unlock(False)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["authMethod"], "device")
        session = session_get(result["token"])
        self.assertEqual(session["authMethod"], "device")

    def test_auto_unlock_rejects_a_wrong_device_secret(self):
        device = {"deviceId": DEVICE_ID, "secret": b"\x00" * 32, "label": "Wrong"}
        with mock.patch.object(bridge, "load_device", return_value=device), \
             mock.patch.object(self.bridge, "_tunnel_owned", return_value=True), \
             mock.patch.object(self.bridge, "_collect_current", return_value=CURRENT), \
             mock.patch.object(self.bridge, "_get_baseline", return_value=BASELINE):
            result = self.bridge.auto_unlock(False)
        self.assertFalse(result["ok"])
        self.assertIn(result["reason"], ("device_rejected", "rate_limited"))

    def test_set_baseline_then_network_matches(self):
        with mock.patch.object(self.bridge, "_collect_current", return_value=CURRENT):
            result = self.bridge.set_baseline(self.human_token)
        self.assertTrue(result["ok"], result)
        with mock.patch.object(self.bridge, "_collect_current", return_value=CURRENT):
            network = self.bridge.network()
        self.assertTrue(network["ok"], network)
        self.assertTrue(network["baselineConfigured"])
        self.assertTrue(network["evaluation"]["match"])
        self.assertNotIn("ContractNet", json.dumps(network))

    @unittest.skipUnless(os.name == "nt", "DPAPI is Windows-only")
    def test_enroll_roundtrip_through_the_real_service(self):
        result = self.bridge.enroll(self.human_token)
        self.assertTrue(result["ok"], result)
        loaded = bridge.load_device(self.cfg)
        self.assertIsNotNone(loaded)
        self.assertEqual(loaded["deviceId"], result["deviceId"])
        with closing(svc.connect()) as conn:
            row = conn.execute(
                "SELECT label FROM devices WHERE device_id = ?",
                (result["deviceId"],),
            ).fetchone()
        self.assertIsNotNone(row)


if __name__ == "__main__":
    unittest.main()
