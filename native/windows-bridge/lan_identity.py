"""Windows home-LAN fingerprint collection and comparison.

Standard library only. The DSH client half is browser JavaScript. It cannot
read the Wi-Fi SSID or the access point BSSID. The Windows bridge already runs
as the signed-in user, already accepts only the DSH page origin, and already
owns the SSH tunnel, so network collection belongs there.

The collection avoids PowerShell JSON, WMI, and new dependencies. It also
checks that the egress interface is really the Wi-Fi adapter, so a VPN,
tunnel, or wired adapter cannot be mistaken for the home network.

Two facts from the first run shaped it:

* This host has a tunnel adapter (198.18.0.1) with a default route metric 0
  and the Wi-Fi LAN on metric 30. Picking the lowest-metric default route
  describes the wrong network. The local interface is therefore resolved by
  asking the OS which source address reaches the configured Mac address.
* `route print -4` writes `On-link` in the gateway column on an English
  console, and a localized word on other display languages. Prefix selection
  ignores that column and only needs the numeric destination/mask/interface
  columns.

Console output is read as bytes and decoded with the first of UTF-8 / the
preferred ANSI code page / GB18030 that does not produce replacement
characters.
"""

from __future__ import annotations

import argparse
import ctypes
import hashlib
import ipaddress
import json
import locale
import os
import re
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Set

SCHEMA_VERSION = 1
DEFAULT_SSH_PORT = 22
IF_TYPE_IEEE80211 = 71
IF_OPER_STATUS_UP = 1
ERROR_BUFFER_OVERFLOW = 111
ERROR_NO_DATA = 232

_MAC_RE = re.compile(r"^(?:[0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}$")
_ARP_ROW_RE = re.compile(
    r"^\s*(\d{1,3}(?:\.\d{1,3}){3})\s+([0-9A-Fa-f]{2}(?:-[0-9A-Fa-f]{2}){5})\s+",
    re.MULTILINE,
)
_ROUTE_ROW_RE = re.compile(
    r"^\s*(\d{1,3}(?:\.\d{1,3}){3})\s+(\d{1,3}(?:\.\d{1,3}){3})\s+"
    r"(\S+)\s+(\d{1,3}(?:\.\d{1,3}){3})\s+(\d+)\s*$",
    re.MULTILINE,
)
_SSID_LINE_RE = re.compile(r"^\s*SSID\s*:\s*(.*?)\s*$", re.MULTILINE)
_BSSID_LINE_RE = re.compile(
    r"^\s*(?:AP\s+)?BSSID\s*:\s*([0-9A-Fa-f]{2}(?:[:-][0-9A-Fa-f]{2}){5})\s*$",
    re.MULTILINE,
)
_IPV4_RE = re.compile(r"\b(\d{1,3}(?:\.\d{1,3}){3})\b")


def _hidden_process_options() -> Dict[str, Any]:
    """Keep console helpers from flashing a Terminal window under pythonw."""
    if os.name != "nt":
        return {}
    startupinfo = subprocess.STARTUPINFO()
    startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    startupinfo.wShowWindow = subprocess.SW_HIDE
    return {
        "creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0),
        "startupinfo": startupinfo,
    }


class CollectionError(RuntimeError):
    """The current network cannot be described well enough to use as a baseline."""

    def __init__(self, message: str, reason: str = "collection_failed"):
        super().__init__(message)
        self.reason = reason


class _SOCKADDR_IN(ctypes.Structure):
    _fields_ = [
        ("sin_family", ctypes.c_ushort),
        ("sin_port", ctypes.c_ushort),
        ("sin_addr", ctypes.c_ubyte * 4),
        ("sin_zero", ctypes.c_char * 8),
    ]


class _SOCKET_ADDRESS(ctypes.Structure):
    _fields_ = [
        ("lpSockaddr", ctypes.c_void_p),
        ("iSockaddrLength", ctypes.c_int),
    ]


class _IP_ADAPTER_UNICAST_ADDRESS(ctypes.Structure):
    pass


_IP_ADAPTER_UNICAST_ADDRESS._fields_ = [
    ("Length", ctypes.c_ulong),
    ("Flags", ctypes.c_ulong),
    ("Next", ctypes.POINTER(_IP_ADAPTER_UNICAST_ADDRESS)),
    ("Address", _SOCKET_ADDRESS),
    ("PrefixOrigin", ctypes.c_int),
    ("SuffixOrigin", ctypes.c_int),
    ("DadState", ctypes.c_int),
    ("ValidLifetime", ctypes.c_ulong),
    ("PreferredLifetime", ctypes.c_ulong),
    ("LeaseLifetime", ctypes.c_ulong),
    ("OnLinkPrefixLength", ctypes.c_ubyte),
]


class _IP_ADAPTER_ADDRESSES(ctypes.Structure):
    pass


_IP_ADAPTER_ADDRESSES._fields_ = [
    ("Length", ctypes.c_ulong),
    ("IfIndex", ctypes.c_ulong),
    ("Next", ctypes.POINTER(_IP_ADAPTER_ADDRESSES)),
    ("AdapterName", ctypes.c_char_p),
    ("FirstUnicastAddress", ctypes.POINTER(_IP_ADAPTER_UNICAST_ADDRESS)),
    ("FirstAnycastAddress", ctypes.c_void_p),
    ("FirstMulticastAddress", ctypes.c_void_p),
    ("FirstDnsServerAddress", ctypes.c_void_p),
    ("DnsSuffix", ctypes.c_wchar_p),
    ("Description", ctypes.c_wchar_p),
    ("FriendlyName", ctypes.c_wchar_p),
    ("PhysicalAddress", ctypes.c_ubyte * 8),
    ("PhysicalAddressLength", ctypes.c_ulong),
    ("Flags", ctypes.c_ulong),
    ("Mtu", ctypes.c_ulong),
    ("IfType", ctypes.c_ulong),
    ("OperStatus", ctypes.c_uint),
]


def wifi_ipv4_addresses() -> Set[str]:
    """Return IPv4 addresses owned by an up IEEE 802.11 adapter.

    GetAdaptersAddresses is used instead of parsing localized `ipconfig` text.
    Any failure is surfaced as OSError; callers must fail closed rather than
    guessing that a non-Wi-Fi interface is the home network.
    """
    if os.name != "nt":
        raise OSError("GetAdaptersAddresses is only available on Windows")
    try:
        iphlpapi = ctypes.windll.iphlpapi
    except AttributeError as exc:
        raise OSError("iphlpapi is unavailable") from exc
    iphlpapi.GetAdaptersAddresses.argtypes = [
        ctypes.c_ulong,
        ctypes.c_ulong,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_ulong),
    ]
    iphlpapi.GetAdaptersAddresses.restype = ctypes.c_ulong

    size = ctypes.c_ulong(16 * 1024)
    buffer = ctypes.create_string_buffer(size.value)
    result = iphlpapi.GetAdaptersAddresses(
        2, 0, None, ctypes.cast(buffer, ctypes.c_void_p), ctypes.byref(size)
    )
    if result == ERROR_BUFFER_OVERFLOW:
        buffer = ctypes.create_string_buffer(size.value)
        result = iphlpapi.GetAdaptersAddresses(
            2, 0, None, ctypes.cast(buffer, ctypes.c_void_p), ctypes.byref(size)
        )
    if result == ERROR_NO_DATA:
        return set()
    if result != 0:
        raise OSError("GetAdaptersAddresses failed with %d" % result)

    found: Set[str] = set()
    adapter = ctypes.cast(buffer, ctypes.POINTER(_IP_ADAPTER_ADDRESSES))
    while adapter:
        item = adapter.contents
        if item.IfType == IF_TYPE_IEEE80211 and item.OperStatus == IF_OPER_STATUS_UP:
            unicast = item.FirstUnicastAddress
            while unicast:
                address = unicast.contents.Address
                if address.lpSockaddr and address.iSockaddrLength >= 8:
                    sockaddr = ctypes.cast(
                        address.lpSockaddr, ctypes.POINTER(_SOCKADDR_IN)
                    ).contents
                    if sockaddr.sin_family == 2:
                        found.add(".".join(str(part) for part in sockaddr.sin_addr))
                unicast = unicast.contents.Next
        adapter = item.Next
    return found


def normalize_mac(value: Optional[str]) -> Optional[str]:
    """Return a colon-separated lower-case MAC, or None when the value is not one."""
    if not value:
        return None
    text = value.strip().replace("-", ":")
    if not _MAC_RE.match(text):
        return None
    return text.lower()


def _decode_console(raw: bytes) -> str:
    candidates: List[str] = ["utf-8"]
    try:
        candidates.append(locale.getpreferredencoding(False))
    except Exception:
        pass
    if os.name == "nt":
        candidates.extend(["mbcs", "gb18030"])
    for encoding in dict.fromkeys(candidates):
        try:
            text = raw.decode(encoding)
        except (LookupError, UnicodeDecodeError):
            continue
        if "\ufffd" not in text:
            return text
    return raw.decode("utf-8", errors="replace")


def _run(command: List[str], timeout: float = 8.0) -> str:
    try:
        completed = subprocess.run(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL,
            timeout=timeout,
            check=False,
            **_hidden_process_options(),
        )
    except subprocess.TimeoutExpired as exc:
        raise CollectionError("读取网络信息超时", "collect_failed") from exc
    return _decode_console(completed.stdout or b"")


def prefix_from_mask(mask: str) -> Optional[int]:
    """Convert a dotted IPv4 mask to a prefix length; None when it is non-contiguous."""
    try:
        packed = int(ipaddress.IPv4Address(mask))
    except ipaddress.AddressValueError:
        return None
    if packed == 0:
        return 0
    inverted = (~packed) & 0xFFFFFFFF
    if inverted & (inverted + 1):
        return None
    return 32 - inverted.bit_length()


def parse_routes(text: str) -> List[Dict[str, Any]]:
    """Read `route print -4` rows without depending on the display language.

    The gateway column is kept as text because on-link rows carry a localized
    word there. Callers that need a gateway require an IPv4 value.
    """
    return [
        {
            "destination": destination,
            "mask": mask,
            "gateway": gateway,
            "interface": interface,
            "metric": int(metric),
        }
        for destination, mask, gateway, interface, metric in _ROUTE_ROW_RE.findall(text)
    ]


def local_ip_for_target(target_ip: str, port: int = DEFAULT_SSH_PORT) -> str:
    """Ask the OS which local address would carry a connection to the Mac.

    A UDP connect sends no packet; it only asks the routing table to pick a
    source address, which is the multi-homed-safe way to choose the interface.
    """
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.connect((target_ip, port))
            return probe.getsockname()[0]
    except OSError as exc:
        raise CollectionError(f"无法确定到 {target_ip} 的本机出口地址: {exc}") from exc


def select_route(rows: Iterable[Dict[str, Any]], local_ip: str) -> Dict[str, Any]:
    """Pick the default gateway and the on-link prefix for one local address."""
    local_address = ipaddress.IPv4Address(local_ip)
    defaults = [
        row
        for row in rows
        if row["destination"] == "0.0.0.0"
        and row["mask"] == "0.0.0.0"
        and row["interface"] == local_ip
        and _is_ipv4(row["gateway"])
    ]
    if not defaults:
        raise CollectionError(f"接口 {local_ip} 没有 IPv4 默认路由")
    default = min(defaults, key=lambda row: row["metric"])

    best_prefix: Optional[int] = None
    for row in rows:
        if row["interface"] != local_ip:
            continue
        prefix = prefix_from_mask(row["mask"])
        if prefix is None or prefix >= 32:
            continue
        network = ipaddress.IPv4Network((row["destination"], prefix), strict=False)
        if local_address not in network:
            continue
        if best_prefix is None or prefix > best_prefix:
            best_prefix = prefix
    if best_prefix is None:
        raise CollectionError(f"接口 {local_ip} 没有可用的子网掩码")

    return {
        "gateway_ip": default["gateway"],
        "local_ip": local_ip,
        "prefix_length": best_prefix,
        "interface": local_ip,
    }


def _is_ipv4(value: str) -> bool:
    try:
        ipaddress.IPv4Address(value)
        return True
    except ipaddress.AddressValueError:
        return False


def parse_arp(text: str) -> Dict[str, str]:
    """Map IPv4 address to normalized MAC from `arp -a`."""
    result: Dict[str, str] = {}
    for address, mac in _ARP_ROW_RE.findall(text):
        normalized = normalize_mac(mac)
        if not normalized:
            continue
        # Broadcast and multicast entries are never a device identity.
        if normalized == "ff:ff:ff:ff:ff:ff" or int(normalized[0:2], 16) & 1:
            continue
        result[address] = normalized
    return result


def parse_wlan(text: str) -> Dict[str, Optional[str]]:
    """Read SSID and BSSID from `netsh wlan show interfaces`."""
    ssid_match = _SSID_LINE_RE.search(text)
    bssid_match = _BSSID_LINE_RE.search(text)
    ssid = ssid_match.group(1).strip() if ssid_match else ""
    bssid = normalize_mac(bssid_match.group(1)) if bssid_match else None
    return {"ssid": ssid or None, "bssid": bssid}


def network_cidr(local_ip: str, prefix_length: int) -> str:
    return str(ipaddress.IPv4Network((local_ip, prefix_length), strict=False))


def _gateway_mac(gateway_ip: str, arp_text: str) -> Optional[str]:
    mac = parse_arp(arp_text).get(gateway_ip)
    if mac:
        return mac
    try:
        subprocess.run(
            ["ping", "-n", "1", "-w", "600", gateway_ip],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL,
            timeout=3,
            check=False,
            **_hidden_process_options(),
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return parse_arp(_run(["arp", "-a"])).get(gateway_ip)


def collect(target_ip: str) -> Dict[str, Any]:
    """Collect one fingerprint for the interface that reaches `target_ip`."""
    if not _is_ipv4(target_ip):
        raise CollectionError(f"目标地址无效: {target_ip!r}", "invalid_target")
    local_ip = local_ip_for_target(target_ip)
    try:
        wifi_addresses = wifi_ipv4_addresses()
    except OSError as exc:
        raise CollectionError("无法确认 Wi-Fi 接口: " + str(exc), "wifi_guard_failed") from exc
    if local_ip not in wifi_addresses:
        raise CollectionError(
            f"出口 {local_ip} 不是 Wi-Fi 接口，不能作为家庭网络",
            "not_wifi",
        )
    route = select_route(parse_routes(_run(["route", "print", "-4"])), local_ip)
    arp_text = _run(["arp", "-a"])
    wlan = parse_wlan(_run(["netsh", "wlan", "show", "interfaces"]))
    gateway_mac = _gateway_mac(route["gateway_ip"], arp_text)
    fingerprint: Dict[str, Any] = {
        "schema": SCHEMA_VERSION,
        "ssid": wlan["ssid"],
        "bssid": wlan["bssid"],
        "gateway_ip": route["gateway_ip"],
        "gateway_mac": gateway_mac,
        "local_ip": route["local_ip"],
        "prefix_length": route["prefix_length"],
        "network": network_cidr(route["local_ip"], route["prefix_length"]),
        "target_ip": target_ip,
        "collected_at": int(time.time()),
    }
    if not fingerprint["ssid"] or not fingerprint["bssid"]:
        raise CollectionError(
            "当前没有已连接的无线网络，无法采集 SSID/BSSID",
            "ssid_unavailable",
        )
    if not gateway_mac:
        raise CollectionError("读不到网关 MAC 地址", "gateway_mac_unavailable")
    return fingerprint


def fingerprint_id(fingerprint: Dict[str, Any]) -> str:
    """Stable identifier for the pinned home network.

    Excludes local_ip, gateway_ip, BSSID and timestamps: DHCP leases, mesh
    roaming and a gateway replacement would churn an ID that only labels the
    baseline.
    """
    material = "|".join(
        [
            str(fingerprint.get("ssid") or "").casefold(),
            str(fingerprint.get("gateway_mac") or ""),
            str(fingerprint.get("network") or ""),
        ]
    )
    return hashlib.sha256(material.encode("utf-8")).hexdigest()[:16]


def make_baseline(fingerprint: Dict[str, Any]) -> Dict[str, Any]:
    """Build the stored baseline; the first confirmed AP joins the known set."""
    return {
        "schema": SCHEMA_VERSION,
        "id": fingerprint_id(fingerprint),
        "ssid": fingerprint["ssid"],
        "gateway_mac": fingerprint["gateway_mac"],
        "network": fingerprint["network"],
        "known_bssids": [fingerprint["bssid"]] if fingerprint.get("bssid") else [],
        "confirmed_at": int(time.time()),
    }


def evaluate(current: Dict[str, Any], baseline: Dict[str, Any]) -> Dict[str, Any]:
    """Compare a current fingerprint with a baseline.

    A match needs SSID, gateway MAC and subnet to agree. A different BSSID is a
    warning, not a failure: mesh and repeater deployments present several
    access-point MACs on one home network. The device key, not this result, is
    what authorizes an unlock.
    """
    reasons: List[str] = []
    if not current.get("ssid") or not current.get("bssid"):
        reasons.append("ssid_unavailable")
    if not current.get("gateway_mac"):
        reasons.append("gateway_mac_unavailable")
    if not (baseline.get("ssid") and baseline.get("gateway_mac") and baseline.get("network")):
        reasons.append("baseline_invalid")

    if current.get("ssid") and baseline.get("ssid"):
        if str(current["ssid"]).casefold() != str(baseline["ssid"]).casefold():
            reasons.append("ssid_changed")
    if current.get("gateway_mac") and baseline.get("gateway_mac"):
        if current["gateway_mac"] != baseline["gateway_mac"]:
            reasons.append("gateway_mac_changed")
    if current.get("network") and baseline.get("network"):
        if current["network"] != baseline["network"]:
            reasons.append("subnet_changed")

    known = {str(item).lower() for item in baseline.get("known_bssids") or []}
    bssid = str(current.get("bssid") or "").lower()
    unknown_ap = bool(bssid) and bool(known) and bssid not in known

    return {
        "match": not reasons,
        "reasons": reasons,
        "unknown_ap": unknown_ap,
        "baseline_id": baseline.get("id"),
    }


def load_json(path: "Path") -> Dict[str, Any]:
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def write_json_atomic(path: "Path", value: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=path.name + ".", dir=str(path.parent))
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(value, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
        os.replace(temporary, path)
    except BaseException:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise


def _use_utf8_stdout() -> None:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, OSError):
        pass


def main(argv: Optional[Iterable[str]] = None) -> int:
    _use_utf8_stdout()
    parser = argparse.ArgumentParser(description="采集并比对 Windows 家庭局域网指纹")
    parser.add_argument("--target", required=True, help="Mac 的局域网 IPv4 地址")
    parser.add_argument("--pin", type=Path, help="把当前网络写入基线文件")
    parser.add_argument("--check", type=Path, help="与已有基线文件比对")
    parser.add_argument("--pretty", action="store_true", help="缩进输出")
    args = parser.parse_args(list(argv) if argv is not None else None)

    try:
        current = collect(args.target)
    except (CollectionError, OSError, subprocess.TimeoutExpired) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 2

    result: Dict[str, Any] = {"ok": True, "current": current}
    if args.pin:
        baseline = make_baseline(current)
        write_json_atomic(args.pin, baseline)
        result["baseline"] = baseline
    if args.check:
        baseline = load_json(args.check)
        result["evaluation"] = evaluate(current, baseline)

    print(json.dumps(result, ensure_ascii=False, indent=2 if args.pretty else None))
    return 0


if __name__ == "__main__":
    sys.exit(main())
