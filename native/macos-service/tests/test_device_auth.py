"""HTTP-level tests for the Mac service device and LAN baseline APIs.

The service module is imported with a temporary REMOTE_MAC_HOME. When
cryptography is unavailable in the host test environment, the tests replace
encrypt_text/decrypt_text with a reversible test codec; the real AES-GCM path
is used when cryptography is installed.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import shutil
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from contextlib import closing
from pathlib import Path

HOME = tempfile.mkdtemp(prefix="remote-mac-service-test-")
os.environ["REMOTE_MAC_HOME"] = HOME
os.environ["REMOTE_MAC_MASTER_KEY_B64"] = (
    base64.urlsafe_b64encode(b"k" * 32).decode("ascii").rstrip("=")
)

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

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


class ServiceServer:
    def __init__(self) -> None:
        self.server = svc.ThreadingHTTPServer(("127.0.0.1", 0), svc.Handler)
        self.server.daemon_threads = True
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = "http://127.0.0.1:%d" % self.server.server_address[1]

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
    shutil.rmtree(HOME, ignore_errors=True)


def request(
    method: str,
    path: str,
    body=None,
    token: str = "",
    origin: str = "http://localhost:8766",
):
    data = None if body is None else json.dumps(body).encode("utf-8")
    req = urllib.request.Request(SERVER.base + path, data=data, method=method)
    req.add_header("Origin", origin)
    if data is not None:
        req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", "Bearer " + token)
    try:
        with urllib.request.urlopen(req, timeout=5) as response:
            return response.status, json.loads(response.read() or b"{}")
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read() or b"{}")


class DeviceAuthTests(unittest.TestCase):
    def setUp(self) -> None:
        with closing(svc.connect()) as conn:
            for table in ("devices", "device_nonces", "sessions", "attempts", "audit"):
                conn.execute("DELETE FROM " + table)
            conn.execute("DELETE FROM meta WHERE key = ?", (svc.LAN_BASELINE_META,))
            conn.commit()
        self.human_token, _ = svc.new_session("totp", False)
        self.device_id = secrets.token_hex(16)
        self.secret = secrets.token_bytes(32)

    def register(self, device_id: str = "", secret: bytes = b"") -> tuple:
        device_id = device_id or self.device_id
        secret = secret or self.secret
        return request(
            "POST",
            "/api/device/register",
            {
                "deviceId": device_id,
                "secret": svc.b64u(secret),
                "label": "Test PC",
            },
            token=self.human_token,
        )

    def challenge(self, device_id: str = "") -> tuple:
        return request(
            "POST",
            "/api/device/challenge",
            {"deviceId": device_id or self.device_id},
        )

    def unlock(self, nonce: str, mac: str, device_id: str = "", remember: bool = False):
        return request(
            "POST",
            "/api/device/unlock",
            {
                "deviceId": device_id or self.device_id,
                "nonce": nonce,
                "mac": mac,
                "remember": remember,
            },
        )

    def valid_mac(self, nonce: str, device_id: str = "", secret: bytes = b"") -> str:
        device_id = device_id or self.device_id
        secret = secret or self.secret
        message = (
            b"remote-mac-device-v1\n"
            + device_id.encode("ascii")
            + b"\n"
            + nonce.encode("ascii")
        )
        return hmac.new(secret, message, hashlib.sha256).hexdigest()

    def test_health_reports_feature_and_counts(self):
        status, payload = request("GET", "/health")
        self.assertEqual(status, 200)
        self.assertIn("device-unlock", payload["features"])
        self.assertIn("lan-baseline", payload["features"])
        self.assertEqual(payload["devices"], 0)
        self.assertFalse(payload["lanBaseline"])

    def test_register_requires_human_session(self):
        status, _ = request(
            "POST",
            "/api/device/register",
            {"deviceId": self.device_id, "secret": svc.b64u(self.secret), "label": "x"},
        )
        self.assertEqual(status, 401)

        device_token, _ = svc.new_session("device", False)
        status, payload = request(
            "POST",
            "/api/device/register",
            {"deviceId": self.device_id, "secret": svc.b64u(self.secret), "label": "x"},
            token=device_token,
        )
        self.assertEqual(status, 403)
        self.assertEqual(payload["code"], "human_auth_required")

    def test_register_challenge_unlock_roundtrip(self):
        status, payload = self.register()
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload["deviceId"], self.device_id)

        status, payload = request("GET", "/api/device/list", token=self.human_token)
        self.assertEqual(status, 200)
        self.assertEqual(len(payload["devices"]), 1)
        self.assertEqual(payload["devices"][0]["deviceId"], self.device_id)

        status, payload = self.challenge()
        self.assertEqual(status, 200, payload)
        nonce = payload["nonce"]
        self.assertGreater(payload["expiresAt"], 0)
        status, payload = self.unlock(nonce, self.valid_mac(nonce))
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload["authMethod"], "device")

        status, payload = request("GET", "/api/session", token=payload["token"])
        self.assertEqual(status, 200)
        self.assertEqual(payload["authMethod"], "device")

        with closing(svc.connect()) as conn:
            kinds = [row["kind"] for row in conn.execute("SELECT kind FROM audit")]
        self.assertIn("device_registered", kinds)
        self.assertIn("device_unlock", kinds)

    def test_replayed_nonce_is_rejected(self):
        self.register()
        status, payload = self.challenge()
        nonce = payload["nonce"]
        mac = self.valid_mac(nonce)
        self.assertEqual(self.unlock(nonce, mac)[0], 200)
        status, payload = self.unlock(nonce, mac)
        self.assertEqual(status, 401)
        self.assertEqual(payload["code"], "nonce_invalid")

    def test_wrong_hmac_is_rejected(self):
        self.register()
        status, payload = self.challenge()
        status, payload = self.unlock(payload["nonce"], "00" * 32)
        self.assertEqual(status, 401)
        self.assertEqual(payload["code"], "device_rejected")
        with closing(svc.connect()) as conn:
            rows = conn.execute(
                "SELECT kind FROM audit WHERE kind = 'device_unlock_failed'"
            ).fetchall()
        self.assertEqual(len(rows), 1)

    def test_revoked_device_cannot_request_a_challenge(self):
        self.register()
        status, payload = request(
            "POST", "/api/device/revoke", {"deviceId": self.device_id}, token=self.human_token
        )
        self.assertEqual(status, 200)
        self.assertTrue(payload["revoked"])
        status, payload = self.challenge()
        self.assertEqual(status, 401)
        self.assertEqual(payload["code"], "device_unknown")
        status, payload = request("GET", "/api/device/list", token=self.human_token)
        self.assertEqual(payload["devices"], [])

    def test_revoke_invalidates_existing_device_sessions(self):
        self.register()
        status, payload = self.challenge()
        status, payload = self.unlock(payload["nonce"], self.valid_mac(payload["nonce"]))
        self.assertEqual(status, 200)
        token = payload["token"]
        status, _ = request(
            "POST", "/api/device/revoke", {"deviceId": self.device_id}, token=self.human_token
        )
        self.assertEqual(status, 200)
        status, _ = request("GET", "/api/session", token=token)
        self.assertEqual(status, 401)

    def test_device_limit(self):
        for _ in range(svc.MAX_DEVICES):
            device_id = secrets.token_hex(16)
            status, payload = self.register(device_id, secrets.token_bytes(32))
            self.assertEqual(status, 200, payload)
        status, payload = self.register(secrets.token_hex(16), secrets.token_bytes(32))
        self.assertEqual(status, 409)
        self.assertEqual(payload["code"], "device_limit")

    def test_expired_nonce_is_rejected(self):
        self.register()
        status, payload = self.challenge()
        nonce = payload["nonce"]
        with closing(svc.connect()) as conn:
            conn.execute(
                "UPDATE device_nonces SET expires_at = ? WHERE device_id = ?",
                (svc.now() - 1, self.device_id),
            )
            conn.commit()
        status, payload = self.unlock(nonce, self.valid_mac(nonce))
        self.assertEqual(status, 401)
        self.assertEqual(payload["code"], "nonce_invalid")

    def test_rate_limit_after_five_failures(self):
        self.register()
        for _ in range(5):
            status, payload = self.challenge()
            self.assertEqual(status, 200)
            self.assertEqual(self.unlock(payload["nonce"], "00" * 32)[0], 401)
        status, payload = self.challenge()
        self.assertEqual(status, 200)
        status, payload = self.unlock(payload["nonce"], "00" * 32)
        self.assertEqual(status, 429)
        self.assertIn("尝试次数过多", payload["error"])

    def test_device_session_can_read_but_not_manage(self):
        self.register()
        status, payload = self.challenge()
        nonce = payload["nonce"]
        status, payload = self.unlock(nonce, self.valid_mac(nonce))
        self.assertEqual(status, 200)
        device_token = payload["token"]
        status, _ = request("GET", "/api/device/list", token=device_token)
        self.assertEqual(status, 200)
        status, payload = request(
            "POST",
            "/api/device/revoke",
            {"deviceId": self.device_id},
            token=device_token,
        )
        self.assertEqual(status, 403)
        self.assertEqual(payload["code"], "human_auth_required")

    def test_cors_rejects_untrusted_origin(self):
        status, _ = request(
            "POST",
            "/api/device/challenge",
            {"deviceId": self.device_id},
            origin="http://evil.example",
        )
        self.assertEqual(status, 403)

    def test_secret_is_not_stored_in_plaintext(self):
        self.register()
        with closing(svc.connect()) as conn:
            row = conn.execute(
                "SELECT secret_ciphertext FROM devices WHERE device_id = ?",
                (self.device_id,),
            ).fetchone()
        self.assertIsNotNone(row)
        self.assertNotIn(svc.b64u(self.secret), row["secret_ciphertext"])


class LegacyTotpTests(unittest.TestCase):
    def setUp(self) -> None:
        with closing(svc.connect()) as conn:
            for table in ("devices", "device_nonces", "sessions", "attempts", "audit"):
                conn.execute("DELETE FROM " + table)
            conn.execute("DELETE FROM meta WHERE key IN ('last_totp_step', 'totp_secret')")
            conn.commit()
        self.secret_text = svc.base32_secret()
        svc.meta_set("totp_secret", svc.encrypt_text(self.secret_text))
        svc.meta_set("last_totp_step", "0")

    def test_totp_unlock_and_lock_still_work(self):
        code, _step = svc.totp_at(svc.base32_decode(self.secret_text))
        status, payload = request(
            "POST", "/api/unlock", {"code": code, "remember": False}
        )
        self.assertEqual(status, 200, payload)
        token = payload["token"]
        status, session = request("GET", "/api/session", token=token)
        self.assertEqual(status, 200)
        self.assertEqual(session["authMethod"], "totp")
        status, _ = request("POST", "/api/lock", {}, token=token)
        self.assertEqual(status, 200)
        status, _ = request("GET", "/api/session", token=token)
        self.assertEqual(status, 401)

    def test_reused_totp_code_is_rejected(self):
        code, _step = svc.totp_at(svc.base32_decode(self.secret_text))
        status, _ = request("POST", "/api/unlock", {"code": code, "remember": False})
        self.assertEqual(status, 200)
        status, payload = request(
            "POST", "/api/unlock", {"code": code, "remember": False}
        )
        self.assertEqual(status, 401)
        self.assertIn("已被使用", payload["error"])


class BaselineTests(unittest.TestCase):
    def setUp(self) -> None:
        with closing(svc.connect()) as conn:
            conn.execute("DELETE FROM devices")
            conn.execute("DELETE FROM device_nonces")
            conn.execute("DELETE FROM sessions")
            conn.execute("DELETE FROM attempts")
            conn.execute("DELETE FROM audit")
            conn.execute("DELETE FROM meta WHERE key = ?", (svc.LAN_BASELINE_META,))
            conn.commit()
        self.human_token, _ = svc.new_session("totp", False)
        self.payload = {
            "ssid": "HomeNet-5G",
            "bssid": "02:11:22:33:44:55",
            "gateway_mac": "02:11:22:33:44:66",
            "network": "192.168.50.21/24",
        }

    def test_baseline_roundtrip_and_known_bssid_merge(self):
        status, payload = request(
            "POST", "/api/lan/baseline", self.payload, token=self.human_token
        )
        self.assertEqual(status, 200, payload)
        baseline = payload["baseline"]
        self.assertEqual(baseline["ssid"], "HomeNet-5G")
        self.assertEqual(baseline["network"], "192.168.50.0/24")
        self.assertEqual(baseline["known_bssids"], ["02:11:22:33:44:55"])

        second = dict(self.payload, bssid="02:11:22:33:44:aa")
        status, payload = request(
            "POST", "/api/lan/baseline", second, token=self.human_token
        )
        self.assertEqual(status, 200, payload)
        self.assertEqual(
            payload["baseline"]["known_bssids"],
            ["02:11:22:33:44:55", "02:11:22:33:44:aa"],
        )

        status, payload = request("GET", "/api/lan/baseline")
        self.assertEqual(status, 200)
        self.assertEqual(payload["baseline"]["id"], baseline["id"])

        status, payload = request("GET", "/health")
        self.assertTrue(payload["lanBaseline"])

    def test_baseline_requires_human_session(self):
        status, _ = request("POST", "/api/lan/baseline", self.payload)
        self.assertEqual(status, 401)
        device_token, _ = svc.new_session("device", False)
        status, payload = request(
            "POST", "/api/lan/baseline", self.payload, token=device_token
        )
        self.assertEqual(status, 403)
        self.assertEqual(payload["code"], "human_auth_required")

    def test_baseline_rejects_invalid_payload(self):
        for bad in (
            dict(self.payload, gateway_mac="not-a-mac"),
            dict(self.payload, network="not-a-network"),
            dict(self.payload, ssid=""),
        ):
            status, payload = request(
                "POST", "/api/lan/baseline", bad, token=self.human_token
            )
            self.assertEqual(status, 400, payload)
            self.assertEqual(payload["code"], "invalid_baseline")

    def test_baseline_is_encrypted_at_rest(self):
        status, _ = request(
            "POST", "/api/lan/baseline", self.payload, token=self.human_token
        )
        self.assertEqual(status, 200)
        raw = svc.meta_get(svc.LAN_BASELINE_META)
        self.assertIsNotNone(raw)
        self.assertNotIn("HomeNet-5G", raw)
        self.assertNotIn("192.168.50.0/24", raw)

    def test_baseline_get_requires_cors(self):
        status, _ = request(
            "GET", "/api/lan/baseline", origin="http://evil.example"
        )
        self.assertEqual(status, 403)


if __name__ == "__main__":
    unittest.main()
