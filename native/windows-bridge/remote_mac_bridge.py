#!/usr/bin/env python3
"""Local Windows bridge for the DSH Remote Mac plugin.

The DSH Client plugin is a browser module: it can fetch HTTP but it cannot
spawn ssh.exe or python.exe.  This process is the small, fixed-purpose
boundary that owns two child processes:

  * the local reno API on 127.0.0.1:8765;
  * an ssh.exe tunnel with both
      -L 8766:127.0.0.1:8766   (DSH -> Mac service)
      -R 8765:127.0.0.1:8765   (Mac service -> local reno)

It binds 127.0.0.1:8767 and exposes:
  GET  /status, /network
  POST /ensure, /disconnect, /device/enroll, /baseline, /auto-unlock,
       /device/forget

A request must come from the DSH page origin and carry the
X-Remote-Mac-Bridge header.  The new endpoints accept only fixed JSON
fields (session token, remember flag); there is no path, command, host or
argument taken from the request body.  Everything executable comes from
the local config file `%LOCALAPPDATA%\\RemoteMac\\bridge.json`.
"""

from __future__ import annotations

import base64
import ctypes
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

try:
    import lan_identity
except Exception as exc:  # pragma: no cover - installed copies must include the file
    lan_identity = None
    LAN_IDENTITY_IMPORT_ERROR = exc
else:
    LAN_IDENTITY_IMPORT_ERROR = None

APP_NAME = "RemoteMacBridge"
DEFAULT_BRIDGE_PORT = 8767
DEFAULT_SERVICE_PORT = 8766
DEFAULT_UPSTREAM_PORT = 8765
CONFIG_ENV = "REMOTE_MAC_BRIDGE_CONFIG"
DEVICE_SCHEMA = 1
DEVICE_FILE_NAME = "device.json"
DEVICE_HMAC_LABEL = b"remote-mac-device-v1\n"
DEVICE_DPAPI_ENTROPY = b"RemoteMacBridge/device/v1"
SERVICE_ORIGIN = "http://localhost:8766"
SERVICE_TIMEOUT = 4.0
MAX_BRIDGE_BODY = 8 * 1024
DEVICE_ID_RE = re.compile(r"^[0-9a-f]{32}$")
LOCAL_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))

ALLOWED_ORIGINS = {
    "dsh-app://app",
    "http://127.0.0.1:61168",
    "http://localhost:61168",
}

CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

log = logging.getLogger(APP_NAME)


def app_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(base) / "RemoteMac"


def config_path() -> Path:
    override = os.environ.get(CONFIG_ENV)
    return Path(override) if override else app_dir() / "bridge.json"


def log_path() -> Path:
    return app_dir() / "logs" / "bridge.log"


def device_path() -> Path:
    return app_dir() / DEVICE_FILE_NAME


class BridgeError(RuntimeError):
    def __init__(self, reason: str, message: str):
        super().__init__(message)
        self.reason = reason
        self.message = message


class _DATA_BLOB(ctypes.Structure):
    _fields_ = [
        ("cbData", ctypes.c_ulong),
        ("pbData", ctypes.POINTER(ctypes.c_ubyte)),
    ]


def _blob(data: bytes) -> Tuple[_DATA_BLOB, Any]:
    buffer = ctypes.create_string_buffer(data, max(1, len(data)))
    return (
        _DATA_BLOB(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_ubyte))),
        buffer,
    )


def _dpapi():
    if os.name != "nt":
        raise OSError("DPAPI is only available on Windows")
    try:
        return ctypes.windll.crypt32, ctypes.windll.kernel32
    except AttributeError as exc:
        raise OSError("DPAPI is unavailable") from exc


def protect_bytes(data: bytes) -> bytes:
    crypt32, kernel32 = _dpapi()
    crypt32.CryptProtectData.argtypes = [
        ctypes.POINTER(_DATA_BLOB),
        ctypes.c_wchar_p,
        ctypes.POINTER(_DATA_BLOB),
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_ulong,
        ctypes.POINTER(_DATA_BLOB),
    ]
    crypt32.CryptProtectData.restype = ctypes.c_int
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p
    in_blob, in_buffer = _blob(data)
    entropy_blob, entropy_buffer = _blob(DEVICE_DPAPI_ENTROPY)
    out_blob = _DATA_BLOB()
    ok = crypt32.CryptProtectData(
        ctypes.byref(in_blob),
        None,
        ctypes.byref(entropy_blob),
        None,
        None,
        0x1,
        ctypes.byref(out_blob),
    )
    if not ok:
        raise OSError("CryptProtectData failed")
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        kernel32.LocalFree(out_blob.pbData)


def unprotect_bytes(data: bytes) -> bytes:
    crypt32, kernel32 = _dpapi()
    crypt32.CryptUnprotectData.argtypes = [
        ctypes.POINTER(_DATA_BLOB),
        ctypes.POINTER(ctypes.c_wchar_p),
        ctypes.POINTER(_DATA_BLOB),
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_ulong,
        ctypes.POINTER(_DATA_BLOB),
    ]
    crypt32.CryptUnprotectData.restype = ctypes.c_int
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p
    in_blob, in_buffer = _blob(data)
    entropy_blob, entropy_buffer = _blob(DEVICE_DPAPI_ENTROPY)
    out_blob = _DATA_BLOB()
    description = ctypes.c_wchar_p()
    ok = crypt32.CryptUnprotectData(
        ctypes.byref(in_blob),
        ctypes.byref(description),
        ctypes.byref(entropy_blob),
        None,
        None,
        0x1,
        ctypes.byref(out_blob),
    )
    if not ok:
        raise OSError("CryptUnprotectData failed")
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        kernel32.LocalFree(out_blob.pbData)
        if description:
            kernel32.LocalFree(ctypes.cast(description, ctypes.c_void_p))


def load_device(cfg: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    path = device_path()
    if not path.is_file():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(payload, dict) or payload.get("schema") != DEVICE_SCHEMA:
            return None
        if payload.get("target") != cfg.get("target"):
            return None
        device_id = str(payload.get("deviceId") or "").lower()
        if not DEVICE_ID_RE.fullmatch(device_id):
            return None
        secret_blob = base64.b64decode(str(payload.get("secretBlob") or ""), validate=True)
        secret = unprotect_bytes(secret_blob)
        if len(secret) != 32:
            return None
        label = str(payload.get("label") or "Windows")[:64]
        return {"deviceId": device_id, "secret": secret, "label": label}
    except Exception as exc:
        log.warning("device file is unusable: %s", exc)
        return None


def save_device(
    cfg: Dict[str, Any], device_id: str, secret: bytes, label: str
) -> None:
    payload = {
        "schema": DEVICE_SCHEMA,
        "deviceId": device_id,
        "target": cfg.get("target"),
        "label": label[:64],
        "secretBlob": base64.b64encode(protect_bytes(secret)).decode("ascii"),
        "createdAt": int(time.time()),
    }
    path = device_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    try:
        os.chmod(temporary, 0o600)
    except OSError:
        pass
    os.replace(temporary, path)


def delete_device() -> bool:
    try:
        device_path().unlink()
        return True
    except FileNotFoundError:
        return False
    except OSError as exc:
        raise BridgeError("storage_failed", "无法删除本机设备密钥: " + str(exc)) from exc


def target_ip(cfg: Dict[str, Any]) -> str:
    target = str(cfg.get("target") or "")
    host = target.split("@", 1)[1] if "@" in target else target
    if host.startswith("[") and host.endswith("]"):
        host = host[1:-1]
    try:
        infos = socket.getaddrinfo(
            host,
            int(cfg["service_port"]),
            socket.AF_INET,
            socket.SOCK_STREAM,
        )
    except (OSError, ValueError) as exc:
        raise BridgeError(
            "target_unresolved",
            "无法把 Mac 地址解析为 IPv4；免密只支持局域网 IPv4",
        ) from exc
    for info in infos:
        address = info[4][0]
        if address:
            return address
    raise BridgeError(
        "target_unresolved",
        "没有可用的 IPv4 地址；免密只支持局域网 IPv4",
    )


def configure_logging() -> None:
    path = log_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(path, maxBytes=1_000_000, backupCount=2, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.addHandler(handler)
    if sys.stderr is not None:
        stream = logging.StreamHandler(sys.stderr)
        stream.setFormatter(logging.Formatter("%(levelname)s %(message)s"))
        root.addHandler(stream)


def expand_path(value: str) -> Path:
    return Path(os.path.expandvars(os.path.expanduser(str(value)))).resolve()


def port_open(port: int, timeout: float = 0.5) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", int(port)), timeout=timeout):
            return True
    except OSError:
        return False


def wait_port(port: int, seconds: float, cancel: Optional[threading.Event] = None) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if cancel is not None and cancel.is_set():
            return False
        if port_open(port):
            return True
        time.sleep(0.25)
    return False


class ConfigError(ValueError):
    pass


def load_config() -> Optional[Dict[str, Any]]:
    path = config_path()
    if not path.exists():
        log.warning("bridge config not found: %s", path)
        return None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        log.warning("bridge config unreadable: %s", exc)
        return None
    if not isinstance(raw, dict):
        raise ConfigError("配置必须是 JSON 对象")

    target = str(raw.get("target", "")).strip()
    if not re.fullmatch(r"[A-Za-z0-9._-]+@[A-Za-z0-9.:[\]-]+", target):
        raise ConfigError("target 必须是 user@host")

    identity = expand_path(str(raw.get("identityFile", "")))
    if not identity.is_file():
        raise ConfigError("identityFile 不存在")
    reno_dir = expand_path(str(raw.get("renoDir", "")))
    if not reno_dir.is_dir():
        raise ConfigError("renoDir 不存在")
    python = expand_path(str(raw.get("python") or reno_dir / ".venv" / "Scripts" / "python.exe"))
    if not python.is_file():
        raise ConfigError("python 不存在")
    ssh = expand_path(str(raw.get("ssh") or r"C:\Windows\System32\OpenSSH\ssh.exe"))
    if not ssh.is_file():
        raise ConfigError("ssh 不存在")

    def port_value(name: str, default: int) -> int:
        value = int(raw.get(name, default))
        if not 1 <= value <= 65535:
            raise ConfigError(name + " 不是有效端口")
        return value

    return {
        "target": target,
        "identity_file": str(identity),
        "reno_dir": str(reno_dir),
        "python": str(python),
        "ssh": str(ssh),
        "service_port": port_value("servicePort", DEFAULT_SERVICE_PORT),
        "upstream_port": port_value("upstreamPort", DEFAULT_UPSTREAM_PORT),
        "bridge_port": port_value("bridgePort", DEFAULT_BRIDGE_PORT),
        "auto_start_reno": bool(raw.get("autoStartReno", True)),
    }


class Bridge:
    def __init__(self, cfg: Optional[Dict[str, Any]]):
        self.cfg = cfg
        self._lock = threading.Lock()
        self._reno: Optional[subprocess.Popen] = None
        self._tunnel: Optional[subprocess.Popen] = None
        self._stop = threading.Event()
        self._paused = False
        self._cancel = threading.Event()

    def _spawn(self, args: list[str], cwd: Optional[str] = None) -> subprocess.Popen:
        return subprocess.Popen(
            args,
            cwd=cwd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=CREATE_NO_WINDOW,
        )

    def _ensure_reno(self) -> bool:
        assert self.cfg is not None
        port = int(self.cfg["upstream_port"])
        if port_open(port):
            return True
        if not self.cfg["auto_start_reno"]:
            log.info("reno is not running and autoStartReno is false")
            return False
        if self._reno is not None and self._reno.poll() is None:
            return wait_port(port, 20, self._cancel)
        try:
            self._reno = self._spawn(
                [self.cfg["python"], "-m", "reno", "serve"],
                cwd=self.cfg["reno_dir"],
            )
            log.info("started reno pid=%s", self._reno.pid)
        except OSError as exc:
            log.warning("failed to start reno: %s", exc)
            return False
        if wait_port(port, 25, self._cancel):
            return True
        code = self._reno.poll()
        log.warning("reno did not open port %s (exit=%s)", port, code)
        return False

    def _ensure_tunnel(self) -> bool:
        assert self.cfg is not None
        service = int(self.cfg["service_port"])
        upstream = int(self.cfg["upstream_port"])
        if port_open(service):
            log.info("port %s already listening; assuming an existing tunnel", service)
            return True
        if self._tunnel is not None and self._tunnel.poll() is None:
            return wait_port(service, 12, self._cancel)
        args = [
            self.cfg["ssh"],
            "-F", "NUL",
            "-i", self.cfg["identity_file"],
            "-o", "BatchMode=yes",
            "-o", "ExitOnForwardFailure=yes",
            "-o", "ServerAliveInterval=30",
            "-o", "ServerAliveCountMax=3",
            "-N",
            "-L", "{}:127.0.0.1:{}".format(service, service),
            "-R", "{}:127.0.0.1:{}".format(upstream, upstream),
            self.cfg["target"],
        ]
        try:
            self._tunnel = self._spawn(args)
            log.info("started ssh tunnel pid=%s", self._tunnel.pid)
        except OSError as exc:
            log.warning("failed to start ssh: %s", exc)
            return False
        if wait_port(service, 12, self._cancel):
            return True
        code = self._tunnel.poll()
        self._terminate_tunnel()
        log.warning("ssh tunnel did not open port %s (exit=%s)", service, code)
        return False

    def _terminate_tunnel(self) -> None:
        process = self._tunnel
        self._tunnel = None
        if process is not None and process.poll() is None:
            try:
                process.terminate()
                process.wait(timeout=5)
            except (OSError, subprocess.TimeoutExpired):
                try:
                    process.kill()
                except OSError:
                    pass

    def _tunnel_owned(self) -> bool:
        if self.cfg is None:
            return False
        return (
            self._tunnel is not None
            and self._tunnel.poll() is None
            and port_open(int(self.cfg["service_port"]))
        )

    def _service_request(
        self,
        method: str,
        path: str,
        body: Optional[Dict[str, Any]] = None,
        token: str = "",
        device_flow: bool = False,
        timeout: float = SERVICE_TIMEOUT,
    ) -> Dict[str, Any]:
        if self.cfg is None:
            raise BridgeError("service_unreachable", "本地连接配置不存在")
        url = "http://127.0.0.1:%d%s" % (int(self.cfg["service_port"]), path)
        data = None if body is None else json.dumps(body).encode("utf-8")
        headers = {"Origin": SERVICE_ORIGIN, "Accept": "application/json"}
        if data is not None:
            headers["Content-Type"] = "application/json"
        if token:
            headers["Authorization"] = "Bearer " + token
        request = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with LOCAL_OPENER.open(request, timeout=timeout) as response:
                raw = response.read(64 * 1024)
                status = response.status
        except urllib.error.HTTPError as exc:
            raw = exc.read()
            status = exc.code
        except (urllib.error.URLError, OSError) as exc:
            raise BridgeError(
                "service_unreachable",
                "Mac 服务不可达；检查 SSH 隧道是否在运行",
            ) from exc
        try:
            payload = json.loads(raw.decode("utf-8")) if raw else {}
        except Exception as exc:
            raise BridgeError("bad_response", "Mac 服务返回了无效 JSON") from exc
        if not isinstance(payload, dict):
            raise BridgeError("bad_response", "Mac 服务返回格式错误")
        if status >= 400:
            message = str(payload.get("error") or payload.get("message") or "Mac 服务返回 HTTP %d" % status)
            code = str(payload.get("code") or "")
            if status == 401:
                reason = "device_rejected" if device_flow else "session_invalid"
            elif status == 403:
                reason = (
                    "human_auth_required"
                    if code == "human_auth_required"
                    else "session_invalid"
                )
            elif status == 404:
                reason = "service_unsupported"
            elif status == 409:
                reason = code if code in ("device_limit", "device_revoked") else "bad_response"
            elif status == 429:
                reason = "rate_limited"
            elif status == 400:
                reason = code or "bad_response"
            else:
                reason = "bad_response"
            raise BridgeError(reason, message)
        return payload

    def _collect_current(self) -> Dict[str, Any]:
        if self.cfg is None:
            raise BridgeError("service_unreachable", "本地连接配置不存在")
        if lan_identity is None:
            raise BridgeError(
                "collector_unavailable",
                "网络采集模块缺失；请重新运行连接桥安装脚本",
            )
        try:
            return lan_identity.collect(target_ip(self.cfg))
        except BridgeError:
            raise
        except lan_identity.CollectionError as exc:
            reason = "not_wifi" if exc.reason == "not_wifi" else "collect_failed"
            raise BridgeError(reason, str(exc)) from exc
        except (OSError, ValueError) as exc:
            raise BridgeError("collect_failed", "读取当前网络失败: " + str(exc)) from exc

    def _get_baseline(self) -> Optional[Dict[str, Any]]:
        payload = self._service_request("GET", "/api/lan/baseline")
        baseline = payload.get("baseline")
        return baseline if isinstance(baseline, dict) else None

    def _fail(self, reason: str, message: str, **extra: Any) -> Dict[str, Any]:
        result: Dict[str, Any] = {"ok": False, "reason": reason, "message": message}
        result.update(extra)
        return result

    def network(self) -> Dict[str, Any]:
        try:
            current = self._collect_current()
            baseline = self._get_baseline()
        except BridgeError as exc:
            return self._fail(exc.reason, exc.message)
        evaluation = (
            lan_identity.evaluate(current, baseline)
            if baseline is not None
            else {
                "match": False,
                "reasons": ["no_baseline"],
                "unknown_ap": False,
                "baseline_id": None,
            }
        )
        try:
            enrolled = load_device(self.cfg or {}) is not None
        except Exception:
            enrolled = False
        return {
            "ok": True,
            "enrolled": enrolled,
            "baselineConfigured": baseline is not None,
            "evaluation": evaluation,
            "network": {"cidr": current.get("network")},
        }

    def _new_device(self) -> Dict[str, Any]:
        return {
            "deviceId": secrets.token_hex(16),
            "secret": secrets.token_bytes(32),
        }

    def _register_device(self, token: str, device: Dict[str, Any]) -> None:
        label = re.sub(r"[\x00-\x1f\x7f]", "", socket.gethostname()).strip()[:64] or "Windows"
        self._service_request(
            "POST",
            "/api/device/register",
            {
                "deviceId": device["deviceId"],
                "secret": base64.urlsafe_b64encode(device["secret"]).rstrip(b"=").decode("ascii"),
                "label": label,
            },
            token=token,
        )

    def enroll(self, token: str) -> Dict[str, Any]:
        if not token:
            raise BridgeError("session_invalid", "缺少 Mac 会话")
        if self.cfg is None:
            raise BridgeError("service_unreachable", "本地连接配置不存在")
        device = load_device(self.cfg)
        created_new = device is None
        if device is None:
            device = self._new_device()
        try:
            self._register_device(token, device)
        except BridgeError as exc:
            if exc.reason != "device_revoked":
                raise
            device = self._new_device()
            created_new = True
            self._register_device(token, device)
        label = re.sub(r"[\x00-\x1f\x7f]", "", socket.gethostname()).strip()[:64] or "Windows"
        try:
            save_device(self.cfg, device["deviceId"], device["secret"], label)
        except OSError as exc:
            if created_new:
                try:
                    self._service_request(
                        "POST",
                        "/api/device/revoke",
                        {"deviceId": device["deviceId"]},
                        token=token,
                    )
                except BridgeError:
                    pass
            raise BridgeError("storage_failed", "无法保存本机设备密钥: " + str(exc)) from exc
        log.info("device enrolled prefix=%s", device["deviceId"][:8])
        return {"ok": True, "deviceId": device["deviceId"]}

    def auto_unlock(self, remember: bool) -> Dict[str, Any]:
        if not self._tunnel_owned():
            return self._fail(
                "transport_unknown",
                "当前 8766 不是连接桥持有的 SSH 隧道；请用「一键连接」重建",
            )
        device = load_device(self.cfg or {})
        if device is None:
            if device_path().is_file():
                return self._fail(
                    "storage_failed",
                    "本机设备密钥无法解密；请先用验证码解锁后重新启用",
                )
            return self._fail("not_enrolled", "本机尚未启用家庭局域网免密")
        try:
            current = self._collect_current()
            baseline = self._get_baseline()
        except BridgeError as exc:
            return self._fail(exc.reason, exc.message)
        if baseline is None:
            return self._fail("no_baseline", "还没有标记家庭网络")
        evaluation = lan_identity.evaluate(current, baseline)
        if not evaluation.get("match"):
            return self._fail(
                "not_home",
                "当前网络不是已标记的家庭网络",
                reasons=evaluation.get("reasons") or [],
            )
        try:
            challenge = self._service_request(
                "POST",
                "/api/device/challenge",
                {"deviceId": device["deviceId"]},
                device_flow=True,
            )
            nonce = str(challenge.get("nonce") or "")
            if not nonce:
                raise BridgeError("bad_response", "Mac 服务没有返回 nonce")
            message = (
                DEVICE_HMAC_LABEL
                + device["deviceId"].encode("ascii")
                + b"\n"
                + nonce.encode("ascii")
            )
            mac = hmac.new(device["secret"], message, hashlib.sha256).hexdigest()
            unlocked = self._service_request(
                "POST",
                "/api/device/unlock",
                {
                    "deviceId": device["deviceId"],
                    "nonce": nonce,
                    "mac": mac,
                    "remember": bool(remember),
                },
                device_flow=True,
            )
        except BridgeError as exc:
            return self._fail(exc.reason, exc.message)
        token = str(unlocked.get("token") or "")
        expires_at = unlocked.get("expiresAt")
        if not token or not expires_at:
            return self._fail("bad_response", "Mac 服务没有返回有效会话")
        log.info("auto-unlock device=%s", device["deviceId"][:8])
        return {
            "ok": True,
            "token": token,
            "expiresAt": int(expires_at),
            "authMethod": "device",
        }

    def set_baseline(self, token: str) -> Dict[str, Any]:
        if not token:
            raise BridgeError("session_invalid", "缺少 Mac 会话")
        current = self._collect_current()
        result = self._service_request(
            "POST",
            "/api/lan/baseline",
            {
                "ssid": current.get("ssid"),
                "bssid": current.get("bssid"),
                "gateway_mac": current.get("gateway_mac"),
                "network": current.get("network"),
            },
            token=token,
        )
        baseline = result.get("baseline")
        if not isinstance(baseline, dict) or not baseline.get("id"):
            raise BridgeError("bad_response", "Mac 服务没有返回有效基线")
        log.info("baseline updated id=%s", baseline.get("id"))
        return {"ok": True, "baselineId": baseline.get("id")}

    def forget_device(self) -> Dict[str, Any]:
        removed = delete_device()
        log.info("device key removed=%s", removed)
        return {"ok": True, "removed": removed}

    def ensure(self) -> Dict[str, Any]:
        with self._lock:
            self._paused = False
            self._cancel.clear()
            if self.cfg is None:
                return {
                    "ok": False,
                    "reno": False,
                    "tunnel": False,
                    "message": "本地连接配置不存在；请先运行安装脚本",
                }
            reno = self._ensure_reno()
            if self._paused or self._cancel.is_set():
                return {"ok": False, "paused": True, "reno": reno, "tunnel": False, "message": "连接尝试已停止"}
            tunnel = self._ensure_tunnel()
            if self._paused or self._cancel.is_set():
                self._terminate_tunnel()
                return {"ok": False, "paused": True, "reno": reno, "tunnel": False, "message": "连接尝试已停止"}
            ok = reno and tunnel
            if not ok:
                # Do not let the 15-second maintenance loop hammer an
                # unreachable Mac. A failed attempt pauses until the user
                # explicitly asks for /ensure again.
                self._paused = True
            message = "本地连接已就绪" if ok else "reno 或 SSH 隧道未能就绪；已暂停自动重试，请查看 bridge.log"
            return {"ok": ok, "paused": self._paused, "reno": reno, "tunnel": tunnel, "message": message}

    def disconnect(self) -> Dict[str, Any]:
        self._paused = True
        self._cancel.set()
        acquired = self._lock.acquire(timeout=2)
        try:
            if self.cfg is None:
                return {
                    "ok": False,
                    "paused": True,
                    "reno": False,
                    "tunnel": False,
                    "message": "本地连接配置不存在；没有可断开的隧道",
                }
            if acquired:
                self._terminate_tunnel()
            tunnel = port_open(int(self.cfg["service_port"]))
            reno = port_open(int(self.cfg["upstream_port"]))
            if not acquired:
                return {
                    "ok": True,
                    "paused": True,
                    "reno": reno,
                    "tunnel": tunnel,
                    "message": "已暂停自动重试；当前连接尝试正在结束",
                }
            ok = not tunnel
            message = "SSH 隧道已断开" if ok else "8766 仍被其他进程占用，未能断开"
            return {
                "ok": ok,
                "paused": True,
                "reno": reno,
                "tunnel": tunnel,
                "message": message,
            }
        finally:
            if acquired:
                self._lock.release()

    def status(self) -> Dict[str, Any]:
        cfg = self.cfg
        with self._lock:
            paused = self._paused
        try:
            enrolled = load_device(cfg or {}) is not None
        except Exception:
            enrolled = False
        return {
            "ok": cfg is not None,
            "config": cfg is not None,
            "paused": paused,
            "reno": port_open(int(cfg["upstream_port"])) if cfg else False,
            "tunnel": port_open(int(cfg["service_port"])) if cfg else False,
            "tunnelOwned": self._tunnel_owned(),
            "deviceEnrolled": enrolled,
        }

    def maintain(self) -> None:
        while not self._stop.wait(15):
            with self._lock:
                if self._paused:
                    continue
            try:
                self.ensure()
            except Exception as exc:  # keep the bridge alive
                log.warning("maintenance failed: %s", exc)

    def stop(self) -> None:
        self._stop.set()
        with self._lock:
            self._paused = True
            for proc in (self._tunnel, self._reno):
                if proc is not None and proc.poll() is None:
                    try:
                        proc.terminate()
                    except OSError:
                        pass


BRIDGE: Optional[Bridge] = None


class Handler(BaseHTTPRequestHandler):
    server_version = "RemoteMacBridge/1.0"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt: str, *args: Any) -> None:
        log.debug("%s - %s", self.address_string(), fmt % args)

    def _allowed_origin(self) -> Optional[str]:
        origin = self.headers.get("Origin", "")
        return origin if origin in ALLOWED_ORIGINS else None

    def _send(self, status: int, payload: Dict[str, Any], origin: Optional[str]) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        if origin:
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")
        self.end_headers()
        try:
            self.wfile.write(body)
        except OSError:
            pass

    def _trusted_origin(self) -> Optional[str]:
        origin = self._allowed_origin()
        if not origin:
            self._send(403, {"ok": False, "error": "来源不在允许列表"}, None)
            return None
        if self.headers.get("X-Remote-Mac-Bridge") != "1":
            self._send(403, {"ok": False, "error": "缺少本地连接标记"}, origin)
            return None
        return origin

    def do_OPTIONS(self) -> None:
        origin = self._allowed_origin()
        if not origin:
            self._send(403, {"ok": False, "error": "来源不在允许列表"}, None)
            return
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", origin)
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "X-Remote-Mac-Bridge, Content-Type")
        self.send_header("Access-Control-Max-Age", "600")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self) -> None:
        origin = self._trusted_origin()
        if not origin:
            return
        path = self.path.split("?", 1)[0]
        assert BRIDGE is not None
        if path == "/status":
            self._send(200, BRIDGE.status(), origin)
            return
        if path == "/network":
            self._send_action(origin, BRIDGE.network)
            return
        self._send(404, {"ok": False, "error": "未找到"}, origin)

    def _read_json(self) -> Dict[str, Any]:
        raw_length = self.headers.get("Content-Length", "0")
        try:
            length = int(raw_length)
        except ValueError as exc:
            raise BridgeError("bad_request", "Content-Length 无效") from exc
        if length < 0:
            raise BridgeError("bad_request", "Content-Length 无效")
        if length > MAX_BRIDGE_BODY:
            raise BridgeError("too_large", "请求体过大")
        raw = self.rfile.read(length)
        if not raw:
            return {}
        try:
            payload = json.loads(raw.decode("utf-8"))
        except Exception as exc:
            raise BridgeError("bad_request", "JSON 无效") from exc
        if not isinstance(payload, dict):
            raise BridgeError("bad_request", "JSON 必须是对象")
        return payload

    def _send_action(self, origin: Optional[str], action: Any) -> None:
        try:
            payload = action()
        except BridgeError as exc:
            payload = {"ok": False, "reason": exc.reason, "message": exc.message}
        except Exception as exc:  # keep the bridge alive
            log.warning("bridge action failed: %s", exc)
            payload = {
                "ok": False,
                "reason": "bad_response",
                "message": "本地连接桥内部错误",
            }
        self._send(200, payload, origin)

    def do_POST(self) -> None:
        origin = self._trusted_origin()
        if not origin:
            return
        path = self.path.split("?", 1)[0]
        assert BRIDGE is not None
        if path == "/ensure":
            result = BRIDGE.ensure()
            self._send(200 if result["ok"] else 503, result, origin)
            return
        if path == "/disconnect":
            result = BRIDGE.disconnect()
            self._send(200 if result["ok"] else 409, result, origin)
            return
        if path == "/device/forget":
            self._send_action(origin, BRIDGE.forget_device)
            return
        if path not in ("/network", "/device/enroll", "/baseline", "/auto-unlock"):
            self._send(404, {"ok": False, "error": "未找到"}, origin)
            return
        try:
            body = self._read_json()
        except BridgeError as exc:
            self._send(
                413 if exc.reason == "too_large" else 400,
                {"ok": False, "reason": exc.reason, "message": exc.message},
                origin,
            )
            return
        if path == "/network":
            self._send_action(origin, BRIDGE.network)
            return
        if path == "/device/enroll":
            self._send_action(origin, lambda: BRIDGE.enroll(str(body.get("token") or "")))
            return
        if path == "/baseline":
            self._send_action(origin, lambda: BRIDGE.set_baseline(str(body.get("token") or "")))
            return
        self._send_action(origin, lambda: BRIDGE.auto_unlock(bool(body.get("remember"))))


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def main() -> int:
    configure_logging()
    log.info("starting %s", APP_NAME)
    try:
        cfg = load_config()
    except ConfigError as exc:
        log.warning("invalid config: %s", exc)
        cfg = None
    global BRIDGE
    BRIDGE = Bridge(cfg)
    port = int(cfg["bridge_port"]) if cfg else DEFAULT_BRIDGE_PORT
    try:
        server = Server(("127.0.0.1", port), Handler)
    except OSError as exc:
        log.warning("cannot bind 127.0.0.1:%s: %s", port, exc)
        return 1

    def shutdown(_signum: int, _frame: Any) -> None:
        threading.Thread(target=server.shutdown, daemon=True).start()

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            signal.signal(sig, shutdown)
        except (ValueError, OSError):
            pass
    threading.Thread(target=BRIDGE.maintain, daemon=True).start()
    log.info("listening on http://127.0.0.1:%s", port)
    try:
        server.serve_forever(poll_interval=0.5)
    finally:
        BRIDGE.stop()
        server.server_close()
        log.info("stopped %s", APP_NAME)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
