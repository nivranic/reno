#!/usr/bin/env python3
"""Remote Mac service.

A small, loopback-only service that owns the Mac connection secret. The DSH
plugin never receives that secret: it can only unlock a short-lived session and
ask the service to perform allow-listed upstream requests.

Auth:
  * TOTP (RFC 6238) verified here, with a server-side replay guard.
  * WebAuthn passkey verified here; the passkey page is served from
    http://localhost:<port>, never from the dsh-app:// origin.

Storage:
  * SQLite stores AES-GCM ciphertext for the TOTP secret and the upstream token.
  * The master key lives in the macOS login Keychain, not in the SQLite file.
  * Passkey public keys are stored in SQLite; they are public by definition.

Run:
  python3 remote_mac_service.py init --upstream http://127.0.0.1:8765
  python3 remote_mac_service.py serve
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import hmac
import ipaddress
import json
import os
import re
import secrets
import shutil
import sqlite3
import struct
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from contextlib import closing
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

try:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
except Exception as exc:  # pragma: no cover - startup guard
    AESGCM = None
    CRYPTO_IMPORT_ERROR = exc
else:
    CRYPTO_IMPORT_ERROR = None

try:
    from webauthn import (
        generate_authentication_options,
        generate_registration_options,
        options_to_json,
        verify_authentication_response,
        verify_registration_response,
    )
    from webauthn.helpers import base64url_to_bytes, bytes_to_base64url
    from webauthn.helpers.structs import (
        AuthenticatorSelectionCriteria,
        PublicKeyCredentialDescriptor,
        ResidentKeyRequirement,
        UserVerificationRequirement,
    )
except Exception as exc:  # pragma: no cover - startup guard
    WEBAUTHN_IMPORT_ERROR = exc
else:
    WEBAUTHN_IMPORT_ERROR = None


APP_NAME = "RemoteMac"
KEYCHAIN_SERVICE = "remote-mac-service"
KEYCHAIN_ACCOUNT = "master-key"
PORT = 8766
RP_ID = "localhost"
ORIGIN = "http://localhost:8766"
SESSION_TTL = 15 * 60
SESSION_TTL_REMEMBER = 24 * 60 * 60
PAIR_TTL = 10 * 60
FLOW_TTL = 3 * 60
TOTP_PERIOD = 30
TOTP_DIGITS = 6
MAX_BODY = 64 * 1024
MAX_UPSTREAM_BYTES = 256 * 1024
UPSTREAM_TIMEOUT = 6.0
DEVICE_SECRET_BYTES = 32
DEVICE_NONCE_BYTES = 32
DEVICE_NONCE_TTL = 60
MAX_DEVICES = 5
MAX_NONCES_PER_DEVICE = 10
LAN_BASELINE_META = "lan_baseline"
FEATURES = ("device-unlock", "lan-baseline", "restart-zcode")
DEVICE_ID_RE = re.compile(r"^[0-9a-f]{32}$")
MAC_RE = re.compile(r"^(?:[0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}$")
DEFAULT_UPSTREAM = "http://127.0.0.1:8765"
DEFAULT_TOKEN_HEADER = "X-Reno-Token"
ALLOWED_ORIGINS = {
    "dsh-app://app",
    "http://127.0.0.1:61168",
    "http://localhost:61168",
    ORIGIN,
}

METRICS_LOCK = threading.Lock()
METRICS_PREV = None


def origin_allowed(origin: str) -> bool:
    if origin in ALLOWED_ORIGINS:
        return True
    try:
        parsed = urllib.parse.urlparse(origin)
    except Exception:
        return False
    return parsed.scheme == "http" and parsed.hostname in {"localhost", "127.0.0.1", "::1"}


def mac_cpu_percent() -> float:
    try:
        completed = subprocess.run(
            ["ps", "-A", "-o", "%cpu="],
            capture_output=True, text=True, timeout=2, check=False,
        )
        values = [float(value) for value in completed.stdout.split() if value.replace(".", "", 1).isdigit()]
        cores = os.cpu_count() or 1
        return max(0.0, min(100.0, sum(values) / cores))
    except Exception:
        return 0.0


def mac_memory_percent() -> float:
    try:
        total = int(subprocess.run(
            ["sysctl", "-n", "hw.memsize"],
            capture_output=True, text=True, timeout=2, check=False,
        ).stdout.strip())
        output = subprocess.run(
            ["vm_stat"],
            capture_output=True, text=True, timeout=2, check=False,
        ).stdout
        page_size = 4096
        page_match = re.search(r"page size of (\d+) bytes", output)
        if page_match:
            page_size = int(page_match.group(1))
        pages: Dict[str, int] = {}
        for line in output.splitlines():
            match = re.match(r"Pages ([^:]+):\s+(\d+)\.", line)
            if match:
                pages[match.group(1).strip().lower()] = int(match.group(2))
        available = sum(
            pages.get(name, 0)
            for name in ("free", "inactive", "speculative")
        ) * page_size
        if total <= 0:
            return 0.0
        return max(0.0, min(100.0, (total - available) * 100.0 / total))
    except Exception:
        return 0.0


def mac_disk_percent() -> float:
    try:
        usage = shutil.disk_usage("/")
        if usage.total <= 0:
            return 0.0
        return max(0.0, min(100.0, usage.used * 100.0 / usage.total))
    except Exception:
        return 0.0


def mac_net_counters() -> Tuple[int, int]:
    try:
        output = subprocess.run(
            ["netstat", "-ibn"],
            capture_output=True, text=True, timeout=3, check=False,
        ).stdout
        rx_bytes = 0
        tx_bytes = 0
        for line in output.splitlines():
            parts = line.split()
            if len(parts) < 11:
                continue
            if parts[0].startswith(("lo", "utun", "awdl", "llw", "bridge", "gif", "stf", "anpi", "ap")):
                continue
            if not parts[2].startswith("<Link#"):
                continue
            try:
                rx_bytes += int(parts[-5])
                tx_bytes += int(parts[-2])
            except ValueError:
                continue
        return rx_bytes, tx_bytes
    except Exception:
        return 0, 0


def system_metrics() -> Dict[str, Any]:
    global METRICS_PREV
    with METRICS_LOCK:
        now = time.monotonic()
        rx_bytes, tx_bytes = mac_net_counters()
        up = 0.0
        down = 0.0
        if METRICS_PREV is not None:
            previous_time, previous_rx, previous_tx = METRICS_PREV
            elapsed = max(0.001, now - previous_time)
            if rx_bytes >= previous_rx:
                down = max(0.0, (rx_bytes - previous_rx) / elapsed)
            if tx_bytes >= previous_tx:
                up = max(0.0, (tx_bytes - previous_tx) / elapsed)
        METRICS_PREV = (now, rx_bytes, tx_bytes)
        return {
            "ok": True,
            "cpu": round(mac_cpu_percent(), 1),
            "memory": round(mac_memory_percent(), 1),
            "disk": round(mac_disk_percent(), 1),
            "up": round(up, 1),
            "down": round(down, 1),
            "timestamp": int(time.time()),
        }


def _zcode_process_count() -> int:
    """Number of running ZCode main processes; -1 when pgrep itself fails."""
    try:
        result = subprocess.run(
            ["/usr/bin/pgrep", "-x", "ZCode"], capture_output=True, timeout=5
        )
    except (OSError, subprocess.SubprocessError):
        return -1
    return len(
        [line for line in result.stdout.decode("utf-8", "replace").splitlines() if line.strip()]
    )


def restart_zcode() -> Dict[str, Any]:
    """Quit and relaunch ZCode on this Mac. Unsaved ZCode sessions are lost."""
    app_path = Path("/Applications/ZCode.app")
    if not app_path.exists():
        raise ApiError(HTTPStatus.NOT_FOUND, "没有找到 /Applications/ZCode.app")
    before = _zcode_process_count()
    try:
        subprocess.run(
            ["/usr/bin/pkill", "-TERM", "-x", "ZCode"], capture_output=True, timeout=5
        )
    except (OSError, subprocess.SubprocessError):
        pass
    deadline = time.monotonic() + 4.0
    while time.monotonic() < deadline and _zcode_process_count() > 0:
        time.sleep(0.2)
    forced = _zcode_process_count() > 0
    if forced:
        try:
            subprocess.run(
                ["/usr/bin/pkill", "-KILL", "-x", "ZCode"], capture_output=True, timeout=5
            )
        except (OSError, subprocess.SubprocessError):
            pass
        time.sleep(0.5)
    try:
        subprocess.Popen(
            ["/usr/bin/open", "-a", str(app_path)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except OSError as exc:
        raise ApiError(HTTPStatus.INTERNAL_SERVER_ERROR, "启动 ZCode 失败: %s" % exc)
    return {"ok": True, "before": before, "forced": forced}


STATIC_FILES = {
    "/static/qrcode.js": ("qrcode.js", "text/javascript; charset=utf-8"),
    "/static/webauthn.js": ("webauthn.js", "text/javascript; charset=utf-8"),
    "/static/setup.js": ("setup.js", "text/javascript; charset=utf-8"),
    "/static/passkey.js": ("passkey.js", "text/javascript; charset=utf-8"),
    "/static/style.css": ("style.css", "text/css; charset=utf-8"),
}
PAIR_RE = re.compile(r"^/pair/([A-Za-z0-9]{6,24})/?$")
PAIR_API_RE = re.compile(r"^/api/pair/([A-Za-z0-9]{6,24})/(info|activate|webauthn/options|webauthn/verify)$")
PASSKEY_FLOW_RE = re.compile(r"^/passkey/?$")


class ApiError(Exception):
    def __init__(self, status: int, message: str, code: Optional[str] = None):
        super().__init__(message)
        self.status = status
        self.message = message
        self.code = code


def home_dir() -> Path:
    raw = os.environ.get("REMOTE_MAC_HOME")
    if raw:
        return Path(raw).expanduser()
    return Path.home() / "Library" / "Application Support" / APP_NAME


def static_dir() -> Path:
    return Path(__file__).resolve().parent / "static"


def db_path() -> Path:
    return home_dir() / "service.sqlite3"


def config_path() -> Path:
    return home_dir() / "config.json"


def ensure_home() -> None:
    home_dir().mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(home_dir(), 0o700)
    except OSError:
        pass


def now() -> int:
    return int(time.time())


def b64u(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def b64u_decode(value: str) -> bytes:
    pad = "=" * (-len(value) % 4)
    return base64.urlsafe_b64decode(value + pad)


def read_json_file(path: Path) -> Dict[str, Any]:
    with path.open("r", encoding="utf-8") as fh:
        data = json.load(fh)
    if not isinstance(data, dict):
        raise ValueError("config must be a JSON object")
    return data


def load_config() -> Dict[str, Any]:
    if not config_path().exists():
        raise SystemExit("service not initialised; run: remote_mac_service.py init")
    data = read_json_file(config_path())
    data.setdefault("port", PORT)
    data.setdefault("upstream", DEFAULT_UPSTREAM)
    data.setdefault("rp_id", RP_ID)
    data.setdefault("origin", ORIGIN)
    data.setdefault("token_header", DEFAULT_TOKEN_HEADER)
    return data


def write_config(data: Dict[str, Any]) -> None:
    ensure_home()
    tmp = config_path().with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.chmod(tmp, 0o600)
    tmp.replace(config_path())


def connect() -> sqlite3.Connection:
    conn = sqlite3.connect(str(db_path()), timeout=5)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def init_db() -> None:
    ensure_home()
    with closing(connect()) as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS meta (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS sessions (
                token_hash TEXT PRIMARY KEY,
                expires_at INTEGER NOT NULL,
                created_at INTEGER NOT NULL,
                auth_method TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS attempts (
                scope TEXT NOT NULL,
                at INTEGER NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_attempts_scope_at ON attempts(scope, at);
            CREATE TABLE IF NOT EXISTS passkey_credentials (
                id TEXT PRIMARY KEY,
                public_key TEXT NOT NULL,
                sign_count INTEGER NOT NULL,
                transports TEXT NOT NULL,
                created_at INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS passkey_flows (
                flow_id TEXT PRIMARY KEY,
                client_hash TEXT NOT NULL,
                challenge TEXT,
                expires_at INTEGER NOT NULL,
                status TEXT NOT NULL,
                remember INTEGER NOT NULL,
                created_at INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS audit (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                at INTEGER NOT NULL,
                kind TEXT NOT NULL,
                detail TEXT
            );
            CREATE TABLE IF NOT EXISTS devices (
                device_id TEXT PRIMARY KEY,
                secret_ciphertext TEXT NOT NULL,
                label TEXT NOT NULL,
                created_at INTEGER NOT NULL,
                last_seen_at INTEGER,
                revoked_at INTEGER
            );
            CREATE TABLE IF NOT EXISTS device_nonces (
                nonce_hash TEXT PRIMARY KEY,
                device_id TEXT NOT NULL,
                expires_at INTEGER NOT NULL,
                used_at INTEGER,
                created_at INTEGER NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_device_nonces_device
                ON device_nonces(device_id, expires_at);
            """
        )
        conn.commit()
    try:
        os.chmod(db_path(), 0o600)
    except OSError:
        pass


def meta_get(key: str, default: Optional[str] = None) -> Optional[str]:
    with closing(connect()) as conn:
        row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else default


def meta_set(key: str, value: str) -> None:
    with closing(connect()) as conn:
        conn.execute(
            "INSERT INTO meta(key, value) VALUES(?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )
        conn.commit()


def meta_delete(key: str) -> None:
    with closing(connect()) as conn:
        conn.execute("DELETE FROM meta WHERE key = ?", (key,))
        conn.commit()


def audit(kind: str, detail: str = "") -> None:
    try:
        with closing(connect()) as conn:
            conn.execute(
                "INSERT INTO audit(at, kind, detail) VALUES(?, ?, ?)",
                (now(), kind, detail[:500]),
            )
            conn.commit()
    except Exception:
        pass


def keychain_set(value: str) -> None:
    # -U updates an existing item; the value is briefly visible in the process
    # argument list. This is a one-time init step, not a request path.
    proc = subprocess.run(
        [
            "/usr/bin/security",
            "add-generic-password",
            "-U",
            "-a",
            KEYCHAIN_ACCOUNT,
            "-s",
            KEYCHAIN_SERVICE,
            "-w",
            value,
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError("could not write Keychain master key: " + (proc.stderr or "").strip())


def keychain_get() -> str:
    env_value = os.environ.get("REMOTE_MAC_MASTER_KEY_B64")
    if env_value:
        return env_value
    proc = subprocess.run(
        [
            "/usr/bin/security",
            "find-generic-password",
            "-a",
            KEYCHAIN_ACCOUNT,
            "-s",
            KEYCHAIN_SERVICE,
            "-w",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError("Keychain master key not found; run init first")
    return proc.stdout.strip()


def master_key() -> bytes:
    raw = b64u_decode(keychain_get())
    if len(raw) != 32:
        raise RuntimeError("invalid master key length")
    return raw


def encrypt_text(plaintext: str) -> str:
    if AESGCM is None:
        raise RuntimeError("cryptography is not installed")
    key = master_key()
    nonce = secrets.token_bytes(12)
    ct = AESGCM(key).encrypt(nonce, plaintext.encode("utf-8"), b"remote-mac-service")
    return json.dumps({"nonce": b64u(nonce), "data": b64u(ct)}, separators=(",", ":"))


def decrypt_text(blob: str) -> str:
    if AESGCM is None:
        raise RuntimeError("cryptography is not installed")
    obj = json.loads(blob)
    key = master_key()
    pt = AESGCM(key).decrypt(
        b64u_decode(obj["nonce"]), b64u_decode(obj["data"]), b"remote-mac-service"
    )
    return pt.decode("utf-8")


def base32_secret() -> str:
    alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567"
    return "".join(secrets.choice(alphabet) for _ in range(32))


def base32_decode(secret: str) -> bytes:
    cleaned = secret.replace(" ", "").replace("-", "").upper()
    pad = "=" * (-len(cleaned) % 8)
    return base64.b32decode(cleaned + pad, casefold=True)


def totp_at(secret: bytes, at: Optional[int] = None) -> Tuple[str, int]:
    step = int((at if at is not None else time.time()) // TOTP_PERIOD)
    msg = struct.pack(">Q", step)
    digest = hmac.new(secret, msg, hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    value = struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF
    return str(value % (10 ** TOTP_DIGITS)).zfill(TOTP_DIGITS), step


def verify_totp(secret: bytes, code: str, at: Optional[int] = None) -> int:
    if not re.fullmatch(r"\d{6}", code or ""):
        raise ApiError(HTTPStatus.BAD_REQUEST, "验证码格式不正确")
    candidate_time = at if at is not None else int(time.time())
    base_step = candidate_time // TOTP_PERIOD
    for drift in (-1, 0, 1):
        expected, step = totp_at(secret, (base_step + drift) * TOTP_PERIOD)
        if hmac.compare_digest(expected, code):
            return step
    raise ApiError(HTTPStatus.UNAUTHORIZED, "验证码不正确或已过期")


def pair_hash(code: str) -> str:
    return hashlib.sha256(("pair:" + code.upper()).encode("utf-8")).hexdigest()


def valid_pair_code(code: str) -> bool:
    with closing(connect()) as conn:
        row = conn.execute("SELECT value FROM meta WHERE key = 'pairing_hash'").fetchone()
        if not row:
            return False
        expected = row["value"]
    return hmac.compare_digest(expected, pair_hash(code))


def require_pair_code(code: str) -> None:
    if not valid_pair_code(code):
        raise ApiError(HTTPStatus.NOT_FOUND, "配对码无效或已使用")


def is_paired() -> bool:
    return meta_get("paired") == "1"


def otpauth_uri(secret: str) -> str:
    label = urllib.parse.quote("Remote Mac:我的Mac", safe="")
    params = urllib.parse.urlencode(
        {
            "secret": secret,
            "issuer": "Remote Mac",
            "algorithm": "SHA1",
            "digits": str(TOTP_DIGITS),
            "period": str(TOTP_PERIOD),
        }
    )
    return "otpauth://totp/" + label + "?" + params


def passkey_count() -> int:
    with closing(connect()) as conn:
        row = conn.execute("SELECT COUNT(*) AS n FROM passkey_credentials").fetchone()
    return int(row["n"])


def rate_check(scope: str) -> None:
    cutoff = now() - 300
    with closing(connect()) as conn:
        rows = conn.execute(
            "SELECT at FROM attempts WHERE scope = ? AND at >= ? ORDER BY at ASC",
            (scope, cutoff),
        ).fetchall()
    if len(rows) >= 5:
        raise ApiError(HTTPStatus.TOO_MANY_REQUESTS, "尝试次数过多，请稍后再试")


def rate_fail(scope: str) -> None:
    with closing(connect()) as conn:
        conn.execute("INSERT INTO attempts(scope, at) VALUES(?, ?)", (scope, now()))
        conn.execute("DELETE FROM attempts WHERE at < ?", (now() - 900,))
        conn.commit()


def rate_clear(scope: str) -> None:
    with closing(connect()) as conn:
        conn.execute("DELETE FROM attempts WHERE scope = ?", (scope,))
        conn.commit()


def new_session(auth_method: str, remember: bool) -> Tuple[str, int]:
    token = secrets.token_urlsafe(32)
    expires_at = now() + (SESSION_TTL_REMEMBER if remember else SESSION_TTL)
    with closing(connect()) as conn:
        conn.execute(
            "INSERT INTO sessions(token_hash, expires_at, created_at, auth_method) VALUES(?, ?, ?, ?)",
            (hashlib.sha256(token.encode("utf-8")).hexdigest(), expires_at, now(), auth_method),
        )
        conn.commit()
    return token, expires_at


def session_from_token(token: str) -> Optional[sqlite3.Row]:
    if not token:
        return None
    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    with closing(connect()) as conn:
        row = conn.execute(
            "SELECT token_hash, expires_at, auth_method FROM sessions WHERE token_hash = ?",
            (token_hash,),
        ).fetchone()
        if not row:
            return None
        if int(row["expires_at"]) <= now():
            conn.execute("DELETE FROM sessions WHERE token_hash = ?", (token_hash,))
            conn.commit()
            return None
    return row


def delete_session(token: str) -> None:
    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    with closing(connect()) as conn:
        conn.execute("DELETE FROM sessions WHERE token_hash = ?", (token_hash,))
        conn.commit()


def bearer_token(headers: Any) -> str:
    raw = headers.get("Authorization", "")
    if not raw.lower().startswith("bearer "):
        return ""
    return raw[7:].strip()


def require_session(headers: Any) -> sqlite3.Row:
    token = bearer_token(headers)
    row = session_from_token(token)
    if not row:
        raise ApiError(HTTPStatus.UNAUTHORIZED, "会话无效或已过期")
    return row


def require_human_session(headers: Any) -> sqlite3.Row:
    row = require_session(headers)
    if row["auth_method"] == "device":
        raise ApiError(
            HTTPStatus.FORBIDDEN,
            "请先用验证码或 Passkey 解锁后再修改",
            "human_auth_required",
        )
    return row


def normalize_mac_value(value: Any) -> Optional[str]:
    if not isinstance(value, str):
        return None
    text = value.strip().replace("-", ":")
    if not MAC_RE.match(text):
        return None
    return text.lower()


def validate_baseline_payload(payload: Dict[str, Any]) -> Dict[str, Any]:
    ssid = str(payload.get("ssid") or "").strip()
    if not 1 <= len(ssid) <= 64:
        raise ApiError(HTTPStatus.BAD_REQUEST, "SSID 无效", "invalid_baseline")
    gateway_mac = normalize_mac_value(payload.get("gateway_mac"))
    if not gateway_mac:
        raise ApiError(HTTPStatus.BAD_REQUEST, "网关 MAC 无效", "invalid_baseline")
    bssid = None
    if payload.get("bssid"):
        bssid = normalize_mac_value(payload.get("bssid"))
        if not bssid:
            raise ApiError(HTTPStatus.BAD_REQUEST, "BSSID 无效", "invalid_baseline")
    try:
        network = ipaddress.IPv4Network(str(payload.get("network") or ""), strict=False)
    except ValueError as exc:
        raise ApiError(HTTPStatus.BAD_REQUEST, "网段无效", "invalid_baseline") from exc
    if not 8 <= network.prefixlen <= 32:
        raise ApiError(HTTPStatus.BAD_REQUEST, "网段前缀无效", "invalid_baseline")
    return {
        "ssid": ssid,
        "bssid": bssid,
        "gateway_mac": gateway_mac,
        "network": str(network),
    }


def baseline_id(ssid: str, gateway_mac: str, network: str) -> str:
    material = "|".join([ssid.casefold(), gateway_mac, network])
    return hashlib.sha256(material.encode("utf-8")).hexdigest()[:16]


def lan_baseline_get() -> Optional[Dict[str, Any]]:
    raw = meta_get(LAN_BASELINE_META)
    if not raw:
        return None
    try:
        payload = json.loads(decrypt_text(raw))
    except Exception:
        return None
    return payload if isinstance(payload, dict) else None


def lan_baseline_present() -> bool:
    return bool(meta_get(LAN_BASELINE_META))


def lan_baseline_set(payload: Dict[str, Any]) -> Dict[str, Any]:
    clean = validate_baseline_payload(payload)
    existing = lan_baseline_get() or {}
    known: List[str] = []
    candidates = list(existing.get("known_bssids") or [])
    if clean.get("bssid"):
        candidates.append(clean["bssid"])
    for item in candidates:
        normalized = normalize_mac_value(item)
        if normalized and normalized not in known:
            known.append(normalized)
    baseline = {
        "schema": 1,
        "id": baseline_id(clean["ssid"], clean["gateway_mac"], clean["network"]),
        "ssid": clean["ssid"],
        "gateway_mac": clean["gateway_mac"],
        "network": clean["network"],
        "known_bssids": known[:8],
        "confirmed_at": now(),
    }
    meta_set(
        LAN_BASELINE_META,
        encrypt_text(json.dumps(baseline, ensure_ascii=False)),
    )
    audit("lan_baseline_set", baseline["id"])
    return baseline


def device_count() -> int:
    with closing(connect()) as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS n FROM devices WHERE revoked_at IS NULL"
        ).fetchone()
    return int(row["n"])


def device_get_active(device_id: str) -> Optional[sqlite3.Row]:
    with closing(connect()) as conn:
        row = conn.execute(
            "SELECT device_id, secret_ciphertext, label, created_at, last_seen_at "
            "FROM devices WHERE device_id = ? AND revoked_at IS NULL",
            (device_id,),
        ).fetchone()
    return row


def device_register(device_id: str, secret: bytes, label: str) -> None:
    ciphertext = encrypt_text(b64u(secret))
    with closing(connect()) as conn:
        existing = conn.execute(
            "SELECT device_id, revoked_at FROM devices WHERE device_id = ?",
            (device_id,),
        ).fetchone()
        if existing is not None and existing["revoked_at"] is not None:
            raise ApiError(HTTPStatus.CONFLICT, "设备已撤销，请重新启用", "device_revoked")
        if existing is None:
            active = conn.execute(
                "SELECT COUNT(*) AS n FROM devices WHERE revoked_at IS NULL"
            ).fetchone()
            if int(active["n"]) >= MAX_DEVICES:
                raise ApiError(
                    HTTPStatus.CONFLICT,
                    "设备数量已达上限，请先撤销不需要的设备",
                    "device_limit",
                )
            conn.execute(
                "INSERT INTO devices(device_id, secret_ciphertext, label, created_at) "
                "VALUES(?, ?, ?, ?)",
                (device_id, ciphertext, label, now()),
            )
        else:
            conn.execute(
                "UPDATE devices SET secret_ciphertext = ?, label = ? WHERE device_id = ?",
                (ciphertext, label, device_id),
            )
        conn.commit()
    audit(
        "device_registered" if existing is None else "device_reenrolled",
        device_id[:8] + " " + label[:40],
    )


def device_list() -> List[Dict[str, Any]]:
    with closing(connect()) as conn:
        rows = conn.execute(
            "SELECT device_id, label, created_at, last_seen_at FROM devices "
            "WHERE revoked_at IS NULL ORDER BY created_at ASC"
        ).fetchall()
    return [
        {
            "deviceId": row["device_id"],
            "label": row["label"],
            "createdAt": int(row["created_at"]),
            "lastSeenAt": int(row["last_seen_at"]) if row["last_seen_at"] else None,
        }
        for row in rows
    ]


def device_revoke(device_id: str) -> bool:
    with closing(connect()) as conn:
        cursor = conn.execute(
            "UPDATE devices SET revoked_at = ? "
            "WHERE device_id = ? AND revoked_at IS NULL",
            (now(), device_id),
        )
        revoked = bool(cursor.rowcount)
        if revoked:
            conn.execute("DELETE FROM device_nonces WHERE device_id = ?", (device_id,))
            conn.execute("DELETE FROM sessions WHERE auth_method = 'device'")
        conn.commit()
    if revoked:
        audit("device_revoked", device_id[:8])
    return revoked


def device_issue_nonce(device_id: str) -> Tuple[str, int]:
    if device_get_active(device_id) is None:
        raise ApiError(HTTPStatus.UNAUTHORIZED, "设备未登记或已撤销", "device_unknown")
    with closing(connect()) as conn:
        conn.execute(
            "DELETE FROM device_nonces WHERE expires_at <= ?",
            (now(),),
        )
        active = conn.execute(
            "SELECT COUNT(*) AS n FROM device_nonces "
            "WHERE device_id = ? AND used_at IS NULL AND expires_at > ?",
            (device_id, now()),
        ).fetchone()
        if int(active["n"]) >= MAX_NONCES_PER_DEVICE:
            raise ApiError(HTTPStatus.TOO_MANY_REQUESTS, "挑战请求过多", "nonce_invalid")
        nonce = b64u(secrets.token_bytes(DEVICE_NONCE_BYTES))
        expires_at = now() + DEVICE_NONCE_TTL
        conn.execute(
            "INSERT INTO device_nonces(nonce_hash, device_id, expires_at, created_at) "
            "VALUES(?, ?, ?, ?)",
            (
                hashlib.sha256(nonce.encode("utf-8")).hexdigest(),
                device_id,
                expires_at,
                now(),
            ),
        )
        conn.commit()
    return nonce, expires_at


def device_consume_nonce(device_id: str, nonce: str) -> bool:
    nonce_hash = hashlib.sha256(nonce.encode("utf-8")).hexdigest()
    with closing(connect()) as conn:
        cursor = conn.execute(
            "UPDATE device_nonces SET used_at = ? "
            "WHERE nonce_hash = ? AND device_id = ? "
            "AND used_at IS NULL AND expires_at > ?",
            (now(), nonce_hash, device_id, now()),
        )
        consumed = cursor.rowcount == 1
        conn.commit()
    return consumed


def device_hmac(secret: bytes, device_id: str, nonce: str) -> str:
    message = (
        b"remote-mac-device-v1\n"
        + device_id.encode("ascii")
        + b"\n"
        + nonce.encode("ascii")
    )
    return hmac.new(secret, message, hashlib.sha256).hexdigest()


def device_verify_hmac(device_id: str, nonce: str, mac: str) -> bool:
    row = device_get_active(device_id)
    if row is None:
        return False
    try:
        secret = b64u_decode(decrypt_text(row["secret_ciphertext"]))
    except Exception:
        return False
    if len(secret) != DEVICE_SECRET_BYTES:
        return False
    return hmac.compare_digest(device_hmac(secret, device_id, nonce), mac.lower())


def device_touch(device_id: str) -> None:
    with closing(connect()) as conn:
        conn.execute(
            "UPDATE devices SET last_seen_at = ? WHERE device_id = ?",
            (now(), device_id),
        )
        conn.commit()


def reset_device_state() -> None:
    """Clear device and LAN state when the service is freshly initialised."""
    with closing(connect()) as conn:
        conn.execute("DELETE FROM devices")
        conn.execute("DELETE FROM device_nonces")
        conn.execute("DELETE FROM attempts WHERE scope LIKE 'device-unlock:%'")
        conn.execute("DELETE FROM sessions")
        conn.commit()
    meta_delete(LAN_BASELINE_META)


def upstream_probe() -> Dict[str, Any]:
    config = load_config()
    upstream = str(config.get("upstream", DEFAULT_UPSTREAM)).rstrip("/")
    token = decrypt_text(meta_get("access_token", "") or "")
    headers = {"Accept": "application/json", "User-Agent": "remote-mac-service/1"}
    if token:
        headers[str(config.get("token_header", DEFAULT_TOKEN_HEADER))] = token
    req = urllib.request.Request(upstream + "/api/capabilities", headers=headers, method="GET")
    started = time.time()
    try:
        with urllib.request.urlopen(req, timeout=UPSTREAM_TIMEOUT) as resp:
            body = resp.read(MAX_UPSTREAM_BYTES + 1)
            status = resp.status
            ctype = resp.headers.get("Content-Type", "")
    except urllib.error.HTTPError as exc:
        body = exc.read(MAX_UPSTREAM_BYTES + 1)
        status = exc.code
        ctype = exc.headers.get("Content-Type", "") if exc.headers else ""
    except Exception as exc:
        raise ApiError(HTTPStatus.BAD_GATEWAY, "上游不可达：" + str(exc)[:120])
    elapsed_ms = int((time.time() - started) * 1000)
    truncated = len(body) > MAX_UPSTREAM_BYTES
    body = body[:MAX_UPSTREAM_BYTES]
    text = body.decode("utf-8", "replace")
    payload: Any = text
    if "json" in ctype.lower():
        try:
            payload = json.loads(text)
        except Exception:
            payload = text
    return {
        "ok": status < 400,
        "status": status,
        "contentType": ctype,
        "elapsedMs": elapsed_ms,
        "truncated": truncated,
        "body": payload,
    }


def registration_options(code: str) -> Tuple[Dict[str, Any], bytes]:
    if passkey_count() >= 5:
        raise ApiError(HTTPStatus.CONFLICT, "已注册的 Passkey 过多")
    existing: List[PublicKeyCredentialDescriptor] = []
    with closing(connect()) as conn:
        for row in conn.execute("SELECT id FROM passkey_credentials").fetchall():
            existing.append(PublicKeyCredentialDescriptor(id=base64url_to_bytes(row["id"])))
    user_id = b64u_decode(meta_get("passkey_user_id", "") or "") or secrets.token_bytes(16)
    if not meta_get("passkey_user_id"):
        meta_set("passkey_user_id", b64u(user_id))
    options = generate_registration_options(
        rp_id=RP_ID,
        rp_name="Remote Mac",
        user_name="remote-mac",
        user_id=user_id,
        user_display_name="Remote Mac",
        authenticator_selection=AuthenticatorSelectionCriteria(
            resident_key=ResidentKeyRequirement.PREFERRED,
            user_verification=UserVerificationRequirement.REQUIRED,
        ),
        exclude_credentials=existing,
        supported_pub_key_algs=[-7, -257],
    )
    return json.loads(options_to_json(options)), options.challenge


def registration_verify(code: str, credential: Dict[str, Any]) -> None:
    challenge_hex = meta_get("pair_reg_challenge")
    if not challenge_hex:
        raise ApiError(HTTPStatus.BAD_REQUEST, "Passkey 注册挑战已过期")
    challenge = bytes.fromhex(challenge_hex)
    try:
        verified = verify_registration_response(
            credential=credential,
            expected_challenge=challenge,
            expected_rp_id=RP_ID,
            expected_origin=ORIGIN,
            require_user_verification=True,
        )
    except Exception as exc:
        raise ApiError(HTTPStatus.BAD_REQUEST, "Passkey 注册验证失败：" + str(exc)[:160])
    cred_id = bytes_to_base64url(verified.credential_id)
    transports = credential.get("response", {}).get("transports", []) or []
    with closing(connect()) as conn:
        conn.execute(
            "INSERT OR REPLACE INTO passkey_credentials(id, public_key, sign_count, transports, created_at) "
            "VALUES(?, ?, ?, ?, ?)",
            (
                cred_id,
                bytes_to_base64url(verified.credential_public_key),
                int(verified.sign_count),
                json.dumps(transports, ensure_ascii=False),
                now(),
            ),
        )
        conn.commit()
    meta_delete("pair_reg_challenge")
    audit("passkey_registered", cred_id[:12])


def authentication_options_for_flow(flow_id: str) -> Dict[str, Any]:
    with closing(connect()) as conn:
        flow = conn.execute("SELECT * FROM passkey_flows WHERE flow_id = ?", (flow_id,)).fetchone()
    if not flow or flow["status"] != "pending" or int(flow["expires_at"]) <= now():
        raise ApiError(HTTPStatus.NOT_FOUND, "验证流程无效或已过期")
    with closing(connect()) as conn:
        rows = conn.execute("SELECT id, transports FROM passkey_credentials").fetchall()
    if not rows:
        raise ApiError(HTTPStatus.CONFLICT, "尚未注册 Passkey，请使用验证码")
    allow = [
        PublicKeyCredentialDescriptor(id=base64url_to_bytes(row["id"]))
        for row in rows
    ]
    options = generate_authentication_options(
        rp_id=RP_ID,
        allow_credentials=allow,
        user_verification=UserVerificationRequirement.REQUIRED,
    )
    with closing(connect()) as conn:
        conn.execute(
            "UPDATE passkey_flows SET challenge = ? WHERE flow_id = ?",
            (options.challenge.hex(), flow_id),
        )
        conn.commit()
    return json.loads(options_to_json(options))


def verify_flow_assertion(flow_id: str, credential: Dict[str, Any]) -> None:
    with closing(connect()) as conn:
        flow = conn.execute("SELECT * FROM passkey_flows WHERE flow_id = ?", (flow_id,)).fetchone()
    if not flow or flow["status"] != "pending" or int(flow["expires_at"]) <= now():
        raise ApiError(HTTPStatus.NOT_FOUND, "验证流程无效或已过期")
    if not flow["challenge"]:
        raise ApiError(HTTPStatus.BAD_REQUEST, "验证挑战不存在，请刷新验证页")
    raw_id = credential.get("id") or credential.get("rawId")
    if not raw_id:
        raise ApiError(HTTPStatus.BAD_REQUEST, "Passkey 凭据缺少 id")
    with closing(connect()) as conn:
        stored = conn.execute(
            "SELECT * FROM passkey_credentials WHERE id = ?", (str(raw_id),)
        ).fetchone()
    if not stored:
        raise ApiError(HTTPStatus.UNAUTHORIZED, "未知的 Passkey")
    try:
        verified = verify_authentication_response(
            credential=credential,
            expected_challenge=bytes.fromhex(flow["challenge"]),
            expected_rp_id=RP_ID,
            expected_origin=ORIGIN,
            credential_public_key=base64url_to_bytes(stored["public_key"]),
            credential_current_sign_count=int(stored["sign_count"]),
            require_user_verification=True,
        )
    except Exception as exc:
        raise ApiError(HTTPStatus.UNAUTHORIZED, "Passkey 验证失败：" + str(exc)[:160])
    with closing(connect()) as conn:
        conn.execute(
            "UPDATE passkey_credentials SET sign_count = ? WHERE id = ?",
            (int(verified.new_sign_count), stored["id"]),
        )
        conn.execute(
            "UPDATE passkey_flows SET status = 'complete' WHERE flow_id = ?",
            (flow_id,),
        )
        conn.commit()
    audit("passkey_auth", stored["id"][:12])


def create_flow(remember: bool) -> Dict[str, Any]:
    flow_id = secrets.token_urlsafe(18)
    client_secret = secrets.token_urlsafe(32)
    with closing(connect()) as conn:
        conn.execute(
            "INSERT INTO passkey_flows(flow_id, client_hash, challenge, expires_at, status, remember, created_at) "
            "VALUES(?, ?, NULL, ?, 'pending', ?, ?)",
            (
                flow_id,
                hashlib.sha256(client_secret.encode("utf-8")).hexdigest(),
                now() + FLOW_TTL,
                1 if remember else 0,
                now(),
            ),
        )
        conn.commit()
    return {
        "flowId": flow_id,
        "clientSecret": client_secret,
        "authUrl": ORIGIN + "/passkey?flow=" + urllib.parse.quote(flow_id),
        "expiresAt": now() + FLOW_TTL,
    }


def flow_status(flow_id: str, client_secret: str) -> Dict[str, Any]:
    with closing(connect()) as conn:
        flow = conn.execute("SELECT * FROM passkey_flows WHERE flow_id = ?", (flow_id,)).fetchone()
        if not flow:
            raise ApiError(HTTPStatus.NOT_FOUND, "验证流程不存在")
        expected = flow["client_hash"]
        if not hmac.compare_digest(
            expected, hashlib.sha256((client_secret or "").encode("utf-8")).hexdigest()
        ):
            raise ApiError(HTTPStatus.FORBIDDEN, "验证流程凭据不匹配")
        if int(flow["expires_at"]) <= now():
            conn.execute("DELETE FROM passkey_flows WHERE flow_id = ?", (flow_id,))
            conn.commit()
            raise ApiError(HTTPStatus.GONE, "验证流程已过期")
        if flow["status"] != "complete":
            return {"status": "pending"}
        token, expires_at = new_session("passkey", bool(flow["remember"]))
        conn.execute("DELETE FROM passkey_flows WHERE flow_id = ?", (flow_id,))
        conn.commit()
    audit("passkey_session")
    return {"status": "complete", "token": token, "expiresAt": expires_at}


class Handler(BaseHTTPRequestHandler):
    server_version = "RemoteMacService/1"
    sys_version = ""

    def log_message(self, fmt: str, *args: Any) -> None:
        sys.stderr.write("%s %s\n" % (self.log_date_time_string(), fmt % args))

    # -- response helpers -------------------------------------------------
    def _common_headers(self) -> None:
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Options", "DENY")

    def send_bytes(self, status: int, body: bytes, ctype: str, cors: bool = False) -> None:
        self.send_response(status)
        self._common_headers()
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        if cors:
            self._cors_headers()
        self.end_headers()
        self.wfile.write(body)

    def send_json(self, status: int, payload: Dict[str, Any], cors: bool = False) -> None:
        self.send_bytes(
            status,
            json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            "application/json; charset=utf-8",
            cors=cors,
        )

    def send_html(self, name: str) -> None:
        path = static_dir() / name
        if not path.exists():
            raise ApiError(HTTPStatus.INTERNAL_SERVER_ERROR, "页面资源缺失")
        self.send_bytes(HTTPStatus.OK, path.read_bytes(), "text/html; charset=utf-8")

    def _cors_headers(self) -> None:
        origin = self.headers.get("Origin", "")
        if origin_allowed(origin):
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")
            self.send_header("Access-Control-Allow-Headers", "Authorization, Content-Type")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Max-Age", "600")

    def read_json(self) -> Dict[str, Any]:
        length_raw = self.headers.get("Content-Length", "0")
        try:
            length = int(length_raw)
        except ValueError:
            raise ApiError(HTTPStatus.BAD_REQUEST, "Content-Length 无效")
        if length < 0 or length > MAX_BODY:
            raise ApiError(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "请求体过大")
        raw = self.rfile.read(length)
        if not raw:
            return {}
        try:
            obj = json.loads(raw.decode("utf-8"))
        except Exception:
            raise ApiError(HTTPStatus.BAD_REQUEST, "JSON 无效")
        if not isinstance(obj, dict):
            raise ApiError(HTTPStatus.BAD_REQUEST, "JSON 必须是对象")
        return obj

    def require_cors(self, allow_no_origin: bool = False) -> None:
        origin = self.headers.get("Origin", "")
        if not origin:
            if allow_no_origin:
                return
            raise ApiError(HTTPStatus.FORBIDDEN, "缺少 Origin")
        if not origin_allowed(origin):
            raise ApiError(HTTPStatus.FORBIDDEN, "来源不在允许列表")

    def client_scope(self) -> str:
        return "ip:" + (self.client_address[0] if self.client_address else "unknown")

    # -- routes -----------------------------------------------------------
    def do_OPTIONS(self) -> None:
        try:
            self.require_cors(allow_no_origin=True)
            self.send_response(HTTPStatus.NO_CONTENT)
            self._common_headers()
            self._cors_headers()
            self.send_header("Content-Length", "0")
            self.end_headers()
        except ApiError as exc:
            self.send_json(exc.status, {"error": exc.message})

    def do_GET(self) -> None:
        try:
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            if path in STATIC_FILES:
                name, ctype = STATIC_FILES[path]
                file_path = static_dir() / name
                if not file_path.exists():
                    raise ApiError(HTTPStatus.NOT_FOUND, "资源不存在")
                self.send_bytes(HTTPStatus.OK, file_path.read_bytes(), ctype)
                return
            if path == "/health":
                self.send_json(
                    HTTPStatus.OK,
                    {
                        "ok": True,
                        "paired": is_paired(),
                        "passkeys": passkey_count(),
                        "totp": bool(meta_get("totp_secret")),
                        "origin": ORIGIN,
                        "features": list(FEATURES),
                        "devices": device_count(),
                        "lanBaseline": lan_baseline_present(),
                    },
                    cors=True,
                )
                return
            pair_match = PAIR_RE.match(path)
            if pair_match:
                require_pair_code(pair_match.group(1))
                self.send_html("setup.html")
                return
            if PASSKEY_FLOW_RE.match(path):
                self.send_html("passkey.html")
                return
            if path == "/api/session":
                self.require_cors()
                row = require_session(self.headers)
                self.send_json(
                    HTTPStatus.OK,
                    {
                        "ok": True,
                        "expiresAt": int(row["expires_at"]),
                        "authMethod": row["auth_method"],
                    },
                    cors=True,
                )
                return
            if path == "/api/system":
                self.require_cors()
                require_session(self.headers)
                self.send_json(HTTPStatus.OK, system_metrics(), cors=True)
                return
            if path == "/api/lan/baseline":
                self.require_cors()
                self.send_json(
                    HTTPStatus.OK,
                    {"baseline": lan_baseline_get()},
                    cors=True,
                )
                return
            if path == "/api/device/list":
                self.require_cors()
                require_session(self.headers)
                self.send_json(
                    HTTPStatus.OK,
                    {"devices": device_list()},
                    cors=True,
                )
                return
            if path == "/api/passkey/status":
                self.require_cors()
                query = urllib.parse.parse_qs(parsed.query)
                flow_id = (query.get("flowId") or [""])[0]
                secret = (query.get("clientSecret") or [""])[0]
                self.send_json(HTTPStatus.OK, flow_status(flow_id, secret), cors=True)
                return
            if path in ("/", "/index.html"):
                self.send_bytes(
                    HTTPStatus.OK,
                    b"<!doctype html><meta charset=utf-8><title>Remote Mac service</title>"
                    b"<p>Remote Mac service is running. Open the pairing URL printed by init.</p>",
                    "text/html; charset=utf-8",
                )
                return
            raise ApiError(HTTPStatus.NOT_FOUND, "未找到")
        except ApiError as exc:
            self._safe_error(exc)
        except Exception as exc:
            sys.stderr.write("GET error: %r\n" % (exc,))
            self._safe_error(ApiError(HTTPStatus.INTERNAL_SERVER_ERROR, "服务内部错误"))

    def do_POST(self) -> None:
        try:
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            if path.startswith("/api/pair/"):
                self._post_pair(path)
                return
            if path == "/api/unlock":
                self.require_cors()
                self._post_unlock()
                return
            if path == "/api/lock":
                self.require_cors()
                self._post_lock()
                return
            if path == "/api/probe":
                self.require_cors()
                self._post_probe()
                return
            if path == "/api/system/restart-zcode":
                self.require_cors()
                require_session(self.headers)
                self.send_json(HTTPStatus.OK, restart_zcode(), cors=True)
                return
            if path == "/api/lan/baseline":
                self.require_cors()
                self._post_lan_baseline()
                return
            if path == "/api/device/register":
                self.require_cors()
                self._post_device_register()
                return
            if path == "/api/device/revoke":
                self.require_cors()
                self._post_device_revoke()
                return
            if path == "/api/device/challenge":
                self.require_cors()
                self._post_device_challenge()
                return
            if path == "/api/device/unlock":
                self.require_cors()
                self._post_device_unlock()
                return
            if path == "/api/passkey/start":
                self.require_cors()
                body = self.read_json()
                self.send_json(HTTPStatus.OK, create_flow(bool(body.get("remember"))), cors=True)
                return
            if path == "/api/passkey/options":
                self.require_cors(allow_no_origin=True)
                body = self.read_json()
                flow_id = str(body.get("flowId", ""))
                if not flow_id:
                    raise ApiError(HTTPStatus.BAD_REQUEST, "缺少 flowId")
                self.send_json(
                    HTTPStatus.OK, authentication_options_for_flow(flow_id), cors=True
                )
                return
            if path == "/api/passkey/verify":
                self.require_cors(allow_no_origin=True)
                body = self.read_json()
                flow_id = str(body.get("flowId", ""))
                credential = body.get("credential")
                if not flow_id or not isinstance(credential, dict):
                    raise ApiError(HTTPStatus.BAD_REQUEST, "请求参数不完整")
                verify_flow_assertion(flow_id, credential)
                self.send_json(HTTPStatus.OK, {"ok": True}, cors=True)
                return
            raise ApiError(HTTPStatus.NOT_FOUND, "未找到")
        except ApiError as exc:
            self._safe_error(exc)
        except Exception as exc:
            sys.stderr.write("POST error: %r\n" % (exc,))
            self._safe_error(ApiError(HTTPStatus.INTERNAL_SERVER_ERROR, "服务内部错误"))

    def _post_pair(self, path: str) -> None:
        match = PAIR_API_RE.match(path)
        if not match:
            raise ApiError(HTTPStatus.NOT_FOUND, "未找到")
        code, action = match.group(1), match.group(2)
        require_pair_code(code)
        body = self.read_json()
        if action == "info":
            secret = decrypt_text(meta_get("totp_secret", "") or "")
            self.send_json(
                HTTPStatus.OK,
                {
                    "otpauth": otpauth_uri(secret),
                    "paired": is_paired(),
                    "passkeys": passkey_count(),
                },
            )
            return
        if action == "activate":
            if is_paired():
                raise ApiError(HTTPStatus.CONFLICT, "已经完成绑定")
            secret = decrypt_text(meta_get("totp_secret", "") or "")
            code_value = str(body.get("code", ""))
            step = verify_totp(base32_decode(secret), code_value)
            last = int(meta_get("last_totp_step", "0") or "0")
            if step <= last:
                raise ApiError(HTTPStatus.UNAUTHORIZED, "验证码已被使用，请等待下一个")
            meta_set("last_totp_step", str(step))
            meta_set("paired", "1")
            meta_delete("pairing_hash")
            reset_device_state()
            try:
                (home_dir() / "pairing-url.txt").unlink()
            except OSError:
                pass
            audit("paired")
            self.send_json(HTTPStatus.OK, {"ok": True})
            return
        if action == "webauthn/options":
            options, challenge = registration_options(code)
            meta_set("pair_reg_challenge", challenge.hex())
            self.send_json(HTTPStatus.OK, options)
            return
        if action == "webauthn/verify":
            credential = body.get("credential")
            if not isinstance(credential, dict):
                raise ApiError(HTTPStatus.BAD_REQUEST, "缺少 credential")
            registration_verify(code, credential)
            self.send_json(HTTPStatus.OK, {"ok": True})
            return

    def _post_unlock(self) -> None:
        scope = self.client_scope()
        rate_check(scope)
        body = self.read_json()
        code_value = str(body.get("code", ""))
        remember = bool(body.get("remember"))
        try:
            secret = decrypt_text(meta_get("totp_secret", "") or "")
            step = verify_totp(base32_decode(secret), code_value)
        except ApiError:
            rate_fail(scope)
            audit("totp_failed", scope)
            raise
        last = int(meta_get("last_totp_step", "0") or "0")
        if step <= last:
            rate_fail(scope)
            raise ApiError(HTTPStatus.UNAUTHORIZED, "验证码已被使用，请等待下一个")
        meta_set("last_totp_step", str(step))
        rate_clear(scope)
        token, expires_at = new_session("totp", remember)
        audit("totp_session", scope)
        self.send_json(
            HTTPStatus.OK,
            {"token": token, "expiresAt": expires_at},
            cors=True,
        )

    def _post_lock(self) -> None:
        token = bearer_token(self.headers)
        if not token:
            raise ApiError(HTTPStatus.UNAUTHORIZED, "缺少会话")
        require_session(self.headers)
        delete_session(token)
        self.send_json(HTTPStatus.OK, {"ok": True}, cors=True)

    def _post_probe(self) -> None:
        require_session(self.headers)
        self.send_json(HTTPStatus.OK, upstream_probe(), cors=True)

    def _post_lan_baseline(self) -> None:
        require_human_session(self.headers)
        body = self.read_json()
        baseline = lan_baseline_set(body)
        self.send_json(
            HTTPStatus.OK,
            {"ok": True, "baseline": baseline},
            cors=True,
        )

    def _post_device_register(self) -> None:
        require_human_session(self.headers)
        body = self.read_json()
        device_id = str(body.get("deviceId") or "").strip().lower()
        if not DEVICE_ID_RE.fullmatch(device_id):
            raise ApiError(HTTPStatus.BAD_REQUEST, "deviceId 无效", "missing_field")
        secret_text = str(body.get("secret") or "")
        try:
            secret = b64u_decode(secret_text)
        except Exception as exc:
            raise ApiError(HTTPStatus.BAD_REQUEST, "secret 无效", "missing_field") from exc
        if len(secret) != DEVICE_SECRET_BYTES:
            raise ApiError(HTTPStatus.BAD_REQUEST, "secret 长度无效", "missing_field")
        label = re.sub(r"[\x00-\x1f\x7f]", "", str(body.get("label") or "")).strip()
        label = label[:64] or "Windows"
        device_register(device_id, secret, label)
        self.send_json(
            HTTPStatus.OK,
            {"ok": True, "deviceId": device_id},
            cors=True,
        )

    def _post_device_revoke(self) -> None:
        require_human_session(self.headers)
        body = self.read_json()
        device_id = str(body.get("deviceId") or "").strip().lower()
        if not DEVICE_ID_RE.fullmatch(device_id):
            raise ApiError(HTTPStatus.BAD_REQUEST, "deviceId 无效", "missing_field")
        revoked = device_revoke(device_id)
        self.send_json(
            HTTPStatus.OK,
            {"ok": True, "revoked": revoked},
            cors=True,
        )

    def _post_device_challenge(self) -> None:
        body = self.read_json()
        device_id = str(body.get("deviceId") or "").strip().lower()
        if not DEVICE_ID_RE.fullmatch(device_id):
            raise ApiError(HTTPStatus.BAD_REQUEST, "deviceId 无效", "missing_field")
        nonce, expires_at = device_issue_nonce(device_id)
        self.send_json(
            HTTPStatus.OK,
            {"nonce": nonce, "expiresAt": expires_at},
            cors=True,
        )

    def _post_device_unlock(self) -> None:
        body = self.read_json()
        device_id = str(body.get("deviceId") or "").strip().lower()
        scope = "device-unlock:" + (device_id if DEVICE_ID_RE.fullmatch(device_id) else "invalid")
        rate_check(scope)
        nonce = str(body.get("nonce") or "")
        mac = str(body.get("mac") or "").strip().lower()
        remember = bool(body.get("remember"))
        if (
            not DEVICE_ID_RE.fullmatch(device_id)
            or not nonce
            or len(nonce) > 128
            or not re.fullmatch(r"[0-9a-f]{64}", mac)
        ):
            rate_fail(scope)
            audit("device_unlock_failed", device_id[:8] + " malformed")
            raise ApiError(HTTPStatus.BAD_REQUEST, "设备校验参数无效", "missing_field")
        if not device_consume_nonce(device_id, nonce):
            rate_fail(scope)
            audit("device_unlock_failed", device_id[:8] + " nonce")
            raise ApiError(HTTPStatus.UNAUTHORIZED, "设备校验失败", "nonce_invalid")
        if not device_verify_hmac(device_id, nonce, mac):
            rate_fail(scope)
            audit("device_unlock_failed", device_id[:8] + " hmac")
            raise ApiError(HTTPStatus.UNAUTHORIZED, "设备校验失败", "device_rejected")
        rate_clear(scope)
        device_touch(device_id)
        token, expires_at = new_session("device", remember)
        audit("device_unlock", device_id[:8])
        self.send_json(
            HTTPStatus.OK,
            {
                "token": token,
                "expiresAt": expires_at,
                "authMethod": "device",
            },
            cors=True,
        )

    def _safe_error(self, exc: ApiError) -> None:
        try:
            origin = self.headers.get("Origin", "")
            cors = origin_allowed(origin)
            payload = {"error": exc.message}
            if exc.code:
                payload["code"] = exc.code
            self.send_json(exc.status, payload, cors=cors)
        except Exception:
            pass


def cmd_init(args: argparse.Namespace) -> int:
    init_db()
    if is_paired():
        print("service already paired; refusing to overwrite", file=sys.stderr)
        return 1
    reset_device_state()
    if args.port != PORT:
        print("passkey binding requires port %d; --port is fixed" % PORT, file=sys.stderr)
        return 1
    master = secrets.token_bytes(32)
    if not os.environ.get("REMOTE_MAC_MASTER_KEY_B64"):
        keychain_set(b64u(master))
    else:
        master = b64u_decode(os.environ["REMOTE_MAC_MASTER_KEY_B64"])
        if len(master) != 32:
            print("REMOTE_MAC_MASTER_KEY_B64 must decode to 32 bytes", file=sys.stderr)
            return 1
    secret = base32_secret()
    meta_set("totp_secret", encrypt_text(secret))
    pairing = secrets.token_hex(4).upper()
    meta_set("pairing_hash", pair_hash(pairing))
    meta_set("paired", "0")
    token = ""
    if args.token_stdin:
        token = sys.stdin.readline().strip()
    else:
        import getpass

        token = getpass.getpass("Access token for the upstream Mac service (optional, Enter to skip): ").strip()
    if not token:
        print("no access token supplied; proxy requests will not attach one", file=sys.stderr)
    meta_set("access_token", encrypt_text(token))
    config = {
        "port": args.port,
        "upstream": args.upstream.rstrip("/"),
        "rp_id": RP_ID,
        "origin": ORIGIN,
        "token_header": args.token_header,
    }
    write_config(config)
    pairing_url = ORIGIN + "/pair/" + pairing
    pairing_file = home_dir() / "pairing-url.txt"
    pairing_file.write_text(pairing_url + "\n", encoding="utf-8")
    os.chmod(pairing_file, 0o600)
    print("Remote Mac service initialised.")
    print("Pairing URL (open through SSH tunnel):")
    print("  " + pairing_url)
    print("Pairing code: " + pairing)
    print("Start: python3 remote_mac_service.py serve")
    return 0


def cmd_set_token(args: argparse.Namespace) -> int:
    load_config()
    init_db()
    if not meta_get("totp_secret"):
        print("service not initialised", file=sys.stderr)
        return 1
    if args.token_stdin:
        token = sys.stdin.readline().strip()
    else:
        import getpass

        token = getpass.getpass("New access token (Enter to clear): ").strip()
    meta_set("access_token", encrypt_text(token))
    print("access token updated")
    return 0


def cmd_serve(args: argparse.Namespace) -> int:
    if CRYPTO_IMPORT_ERROR is not None:
        print("cryptography missing: " + str(CRYPTO_IMPORT_ERROR), file=sys.stderr)
        return 1
    if WEBAUTHN_IMPORT_ERROR is not None:
        print("webauthn missing: " + str(WEBAUTHN_IMPORT_ERROR), file=sys.stderr)
        return 1
    load_config()
    init_db()
    port = int(load_config().get("port", PORT))
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.daemon_threads = True
    print("Remote Mac service listening on http://127.0.0.1:%d" % port, flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Remote Mac local service")
    sub = parser.add_subparsers(dest="command", required=True)
    init = sub.add_parser("init", help="initialise the service and print a pairing URL")
    init.add_argument("--upstream", default=DEFAULT_UPSTREAM)
    init.add_argument("--port", type=int, default=PORT)
    init.add_argument("--token-header", default=DEFAULT_TOKEN_HEADER)
    init.add_argument("--token-stdin", action="store_true")
    init.set_defaults(func=cmd_init)
    serve = sub.add_parser("serve", help="run the service")
    serve.set_defaults(func=cmd_serve)
    set_token = sub.add_parser("set-token", help="replace the upstream access token")
    set_token.add_argument("--token-stdin", action="store_true")
    set_token.set_defaults(func=cmd_set_token)
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
