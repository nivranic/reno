"""HTTP routing tests for the new bridge endpoints."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

ROOT = Path(tempfile.mkdtemp(prefix="remote-mac-bridge-handler-"))
os.environ["LOCALAPPDATA"] = str(ROOT)
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import remote_mac_bridge as bridge  # noqa: E402


class FakeBridge:
    def __init__(self) -> None:
        self.calls = []

    def status(self):
        return {
            "ok": True,
            "config": True,
            "paused": False,
            "reno": True,
            "tunnel": True,
            "tunnelOwned": True,
            "deviceEnrolled": False,
        }

    def network(self):
        self.calls.append(("network",))
        return {
            "ok": True,
            "enrolled": False,
            "baselineConfigured": False,
            "evaluation": {"match": False, "reasons": ["no_baseline"]},
            "network": {"cidr": "192.168.50.0/24"},
        }

    def enroll(self, token):
        self.calls.append(("enroll", token))
        return {"ok": True, "deviceId": "e" * 32}

    def set_baseline(self, token):
        self.calls.append(("baseline", token))
        return {"ok": True, "baselineId": "abc123"}

    def auto_unlock(self, remember):
        self.calls.append(("auto_unlock", remember))
        return {"ok": True, "token": "tok", "expiresAt": 123, "authMethod": "device"}

    def forget_device(self):
        self.calls.append(("forget",))
        return {"ok": True, "removed": True}


SERVER: bridge.ThreadingHTTPServer
THREAD: threading.Thread
FAKE: FakeBridge


def setUpModule() -> None:
    global SERVER, THREAD, FAKE
    FAKE = FakeBridge()
    bridge.BRIDGE = FAKE
    SERVER = bridge.ThreadingHTTPServer(("127.0.0.1", 0), bridge.Handler)
    SERVER.daemon_threads = True
    THREAD = threading.Thread(target=SERVER.serve_forever, daemon=True)
    THREAD.start()


def tearDownModule() -> None:
    SERVER.shutdown()
    SERVER.server_close()
    THREAD.join(timeout=5)
    bridge.BRIDGE = None


def request(
    method: str,
    path: str,
    body=None,
    origin: str = "dsh-app://app",
    header: bool = True,
    raw: bytes = None,
):
    data = raw if raw is not None else (
        None if body is None else json.dumps(body).encode("utf-8")
    )
    req = urllib.request.Request(
        "http://127.0.0.1:%d%s" % (SERVER.server_address[1], path),
        data=data,
        method=method,
    )
    if origin:
        req.add_header("Origin", origin)
    if header:
        req.add_header("X-Remote-Mac-Bridge", "1")
    if data is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=5) as response:
            return response.status, json.loads(response.read() or b"{}")
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read() or b"{}")


class HandlerTests(unittest.TestCase):
    def setUp(self) -> None:
        FAKE.calls.clear()

    def test_missing_bridge_header_is_rejected(self):
        status, payload = request("GET", "/network", header=False)
        self.assertEqual(status, 403)
        self.assertIn("error", payload)

    def test_untrusted_origin_is_rejected(self):
        status, payload = request("GET", "/network", origin="http://evil.example")
        self.assertEqual(status, 403)

    def test_status_has_new_fields(self):
        status, payload = request("GET", "/status")
        self.assertEqual(status, 200)
        self.assertTrue(payload["tunnelOwned"])
        self.assertFalse(payload["deviceEnrolled"])

    def test_network_route(self):
        status, payload = request("GET", "/network")
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertEqual(FAKE.calls, [("network",)])

    def test_enroll_forwards_the_token(self):
        status, payload = request(
            "POST", "/device/enroll", {"token": "human-token"}
        )
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertEqual(FAKE.calls, [("enroll", "human-token")])

    def test_baseline_forwards_the_token(self):
        status, payload = request("POST", "/baseline", {"token": "human-token"})
        self.assertEqual(status, 200)
        self.assertEqual(payload["baselineId"], "abc123")
        self.assertEqual(FAKE.calls, [("baseline", "human-token")])

    def test_auto_unlock_forwards_remember(self):
        status, payload = request("POST", "/auto-unlock", {"remember": True})
        self.assertEqual(status, 200)
        self.assertEqual(payload["authMethod"], "device")
        self.assertEqual(FAKE.calls, [("auto_unlock", True)])

    def test_forget_route(self):
        status, payload = request("POST", "/device/forget", {})
        self.assertEqual(status, 200)
        self.assertTrue(payload["removed"])
        self.assertEqual(FAKE.calls, [("forget",)])

    def test_invalid_json_is_rejected(self):
        status, payload = request("POST", "/device/enroll", raw=b"{not json")
        self.assertEqual(status, 400)
        self.assertEqual(payload["reason"], "bad_request")

    def test_json_array_is_rejected(self):
        status, payload = request("POST", "/device/enroll", raw=b"[]")
        self.assertEqual(status, 400)
        self.assertEqual(payload["reason"], "bad_request")

    def test_oversized_body_is_rejected(self):
        status, payload = request(
            "POST", "/device/enroll", raw=b"x" * (bridge.MAX_BRIDGE_BODY + 1)
        )
        self.assertEqual(status, 413)
        self.assertEqual(payload["reason"], "too_large")

    def test_unknown_route_is_404(self):
        status, _ = request("GET", "/not-a-route")
        self.assertEqual(status, 404)

    def test_bridge_error_becomes_a_reason(self):
        def fail(_token):
            raise bridge.BridgeError("storage_failed", "cannot save")

        with mock.patch.object(FAKE, "enroll", side_effect=fail):
            status, payload = request(
                "POST", "/device/enroll", {"token": "human-token"}
            )
        self.assertEqual(status, 200)
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["reason"], "storage_failed")


if __name__ == "__main__":
    unittest.main()
