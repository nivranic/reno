"""Tests for the Windows home-LAN fingerprint module.

Fixture values are synthetic: 192.168.50.0/24 and locally administered MACs.
Run: python -m unittest discover -s native/windows-bridge/tests -v
"""

from __future__ import annotations

import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import lan_identity as lan  # noqa: E402


ROUTE_EN = """
===========================================================================
IPv4 Route Table
===========================================================================
Active Routes:
Network Destination        Netmask          Gateway       Interface  Metric
          0.0.0.0          0.0.0.0      192.168.50.1    192.168.50.21     30
          0.0.0.0        248.0.0.0       198.18.0.2       198.18.0.1      0
     192.168.50.0    255.255.255.0         On-link     192.168.50.21    286
    192.168.50.21  255.255.255.255         On-link     192.168.50.21    286
   192.168.50.255  255.255.255.255         On-link     192.168.50.21    286
        224.0.0.0        240.0.0.0         On-link     192.168.50.21    286
  255.255.255.255  255.255.255.255         On-link     192.168.50.21    286
===========================================================================
Persistent Routes:
  None
"""

# Chinese Windows localizes the surrounding words and the On-link token, but
# the five numeric columns keep their positions. The parser only reads those.
ROUTE_ZH = """
===========================================================================
IPv4 路由表
===========================================================================
活动路由:
网络目标        网络掩码          网关       接口   跃点数
          0.0.0.0          0.0.0.0      192.168.50.1    192.168.50.21     30
          0.0.0.0        248.0.0.0       198.18.0.2       198.18.0.1      0
     192.168.50.0    255.255.255.0         在链路上     192.168.50.21    286
    192.168.50.21  255.255.255.255         在链路上     192.168.50.21    286
        224.0.0.0        240.0.0.0         在链路上     192.168.50.21    286
  255.255.255.255  255.255.255.255         在链路上     192.168.50.21    286
===========================================================================
"""

ARP_EN = """
接口: 192.168.50.21 --- 0x4
  Internet Address      Physical Address      Type
  192.168.50.1          02-11-22-33-44-66     dynamic
  192.168.50.46         02-11-22-33-44-77     dynamic
  192.168.50.255        ff-ff-ff-ff-ff-ff     static
"""

WLAN_EN = """
There is 1 interface on the system:

    Name                   : WLAN
    Description            : Intel(R) Wi-Fi 6E AX211 160MHz
    GUID                   : 00000000-0000-0000-0000-000000000000
    Physical address       : 02:00:00:00:00:01
    Interface type         : Primary
    State                  : connected
    SSID                   : HomeNet-5G
    AP BSSID               : 02:11:22:33:44:55
    Band                   : 5 GHz
    Channel                : 36
"""

WLAN_DISCONNECTED = """
There is 1 interface on the system:

    Name                   : WLAN
    State                  : disconnected
"""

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


class ParsingTests(unittest.TestCase):
    def test_route_rows_survive_localized_onlink(self):
        for text in (ROUTE_EN, ROUTE_ZH):
            rows = lan.parse_routes(text)
            self.assertGreaterEqual(len(rows), 5)
            self.assertTrue(any(row["interface"] == "192.168.50.21" for row in rows))

    def test_select_route_uses_the_interface_that_reaches_the_mac(self):
        rows = lan.parse_routes(ROUTE_EN)
        route = lan.select_route(rows, "192.168.50.21")
        self.assertEqual(route["gateway_ip"], "192.168.50.1")
        self.assertEqual(route["prefix_length"], 24)

    def test_lowest_metric_default_is_not_the_lan_when_multihomed(self):
        rows = lan.parse_routes(ROUTE_EN)
        # The tunnel adapter owns a metric-0 default over 0.0.0.0/7. Resolving
        # the local address from the Mac target avoids choosing it by metric.
        route = lan.select_route(rows, "192.168.50.21")
        self.assertNotEqual(route["gateway_ip"], "198.18.0.2")

    def test_arp_rows_are_normalized_and_non_mac_rows_ignored(self):
        addresses = lan.parse_arp(ARP_EN)
        self.assertEqual(addresses["192.168.50.1"], "02:11:22:33:44:66")
        self.assertNotIn("192.168.50.255", addresses)

    def test_wlan_reads_ssid_and_bssid(self):
        wlan = lan.parse_wlan(WLAN_EN)
        self.assertEqual(wlan["ssid"], "HomeNet-5G")
        self.assertEqual(wlan["bssid"], "02:11:22:33:44:55")

    def test_wlan_disconnected_yields_no_identity(self):
        wlan = lan.parse_wlan(WLAN_DISCONNECTED)
        self.assertIsNone(wlan["ssid"])
        self.assertIsNone(wlan["bssid"])

    def test_prefix_from_mask(self):
        self.assertEqual(lan.prefix_from_mask("255.255.255.0"), 24)
        self.assertEqual(lan.prefix_from_mask("255.255.255.255"), 32)
        self.assertEqual(lan.prefix_from_mask("0.0.0.0"), 0)
        self.assertIsNone(lan.prefix_from_mask("255.0.255.0"))


class ComparisonTests(unittest.TestCase):
    def setUp(self):
        self.baseline = lan.make_baseline(CURRENT)

    def test_identical_network_matches(self):
        result = lan.evaluate(CURRENT, self.baseline)
        self.assertTrue(result["match"])
        self.assertEqual(result["reasons"], [])
        self.assertFalse(result["unknown_ap"])

    def test_change_of_router_mac_is_a_mismatch(self):
        changed = dict(CURRENT, gateway_mac="02:aa:bb:cc:dd:ee")
        result = lan.evaluate(changed, self.baseline)
        self.assertFalse(result["match"])
        self.assertIn("gateway_mac_changed", result["reasons"])

    def test_other_ssid_is_a_mismatch(self):
        changed = dict(CURRENT, ssid="CafeGuest")
        result = lan.evaluate(changed, self.baseline)
        self.assertFalse(result["match"])
        self.assertIn("ssid_changed", result["reasons"])

    def test_other_subnet_is_a_mismatch(self):
        changed = dict(CURRENT, network="192.168.60.0/24")
        result = lan.evaluate(changed, self.baseline)
        self.assertFalse(result["match"])
        self.assertIn("subnet_changed", result["reasons"])

    def test_mesh_roaming_to_a_known_ap_matches(self):
        baseline = dict(self.baseline, known_bssids=[
            "02:11:22:33:44:55",
            "02:11:22:33:44:aa",
        ])
        roamed = dict(CURRENT, bssid="02:11:22:33:44:aa")
        result = lan.evaluate(roamed, baseline)
        self.assertTrue(result["match"])
        self.assertFalse(result["unknown_ap"])

    def test_unknown_ap_is_advisory_not_a_block(self):
        roamed = dict(CURRENT, bssid="02:99:88:77:66:55")
        result = lan.evaluate(roamed, self.baseline)
        self.assertTrue(result["match"])
        self.assertTrue(result["unknown_ap"])

    def test_dhcp_or_gateway_ip_change_does_not_invalidate(self):
        moved = dict(CURRENT, local_ip="192.168.50.77", gateway_ip="192.168.50.1")
        self.assertTrue(lan.evaluate(moved, self.baseline)["match"])

    def test_fingerprint_id_ignores_addresses_and_bssid(self):
        moved = dict(
            CURRENT,
            local_ip="192.168.50.77",
            gateway_ip="192.168.50.254",
            bssid="02:11:22:33:44:aa",
            collected_at=1,
        )
        self.assertEqual(lan.fingerprint_id(CURRENT), lan.fingerprint_id(moved))

    def test_missing_wifi_identity_cannot_match(self):
        offline = dict(CURRENT, ssid=None, bssid=None)
        result = lan.evaluate(offline, self.baseline)
        self.assertFalse(result["match"])
        self.assertIn("ssid_unavailable", result["reasons"])

    def test_corrupt_baseline_cannot_match(self):
        result = lan.evaluate(CURRENT, {"known_bssids": []})
        self.assertFalse(result["match"])
        self.assertIn("baseline_invalid", result["reasons"])


class CollectionGuardTests(unittest.TestCase):
    @mock.patch("lan_identity._gateway_mac", return_value="02:11:22:33:44:66")
    @mock.patch("lan_identity._run", side_effect=[ROUTE_EN, ARP_EN, WLAN_EN])
    @mock.patch("lan_identity.wifi_ipv4_addresses", return_value={"192.168.50.21"})
    @mock.patch("lan_identity.local_ip_for_target", return_value="192.168.50.21")
    def test_collect_uses_the_wifi_egress(
        self, _local_ip, _wifi, _run, _gateway_mac
    ):
        fingerprint = lan.collect("192.168.50.46")
        self.assertEqual(fingerprint["ssid"], "HomeNet-5G")
        self.assertEqual(fingerprint["bssid"], "02:11:22:33:44:55")
        self.assertEqual(fingerprint["network"], "192.168.50.0/24")
        self.assertEqual(fingerprint["target_ip"], "192.168.50.46")

    @mock.patch("lan_identity.wifi_ipv4_addresses", return_value=set())
    @mock.patch("lan_identity.local_ip_for_target", return_value="192.168.50.21")
    def test_collect_rejects_non_wifi_egress(self, _local_ip, _wifi):
        with self.assertRaises(lan.CollectionError) as caught:
            lan.collect("192.168.50.46")
        self.assertEqual(caught.exception.reason, "not_wifi")

    @mock.patch(
        "lan_identity.wifi_ipv4_addresses",
        side_effect=OSError("GetAdaptersAddresses failed"),
    )
    @mock.patch("lan_identity.local_ip_for_target", return_value="192.168.50.21")
    def test_collect_fails_closed_when_the_guard_fails(self, _local_ip, _wifi):
        with self.assertRaises(lan.CollectionError) as caught:
            lan.collect("192.168.50.46")
        self.assertEqual(caught.exception.reason, "wifi_guard_failed")

    @mock.patch("lan_identity._gateway_mac", return_value="02:11:22:33:44:66")
    @mock.patch("lan_identity._run", side_effect=[ROUTE_EN, ARP_EN, WLAN_DISCONNECTED])
    @mock.patch("lan_identity.wifi_ipv4_addresses", return_value={"192.168.50.21"})
    @mock.patch("lan_identity.local_ip_for_target", return_value="192.168.50.21")
    def test_disconnected_wifi_is_a_structured_failure(
        self, _local_ip, _wifi, _run, _gateway_mac
    ):
        with self.assertRaises(lan.CollectionError) as caught:
            lan.collect("192.168.50.46")
        self.assertEqual(caught.exception.reason, "ssid_unavailable")

    @mock.patch(
        "lan_identity.subprocess.run",
        side_effect=subprocess.TimeoutExpired("netsh", 8),
    )
    def test_command_timeout_is_a_structured_failure(self, _run):
        with self.assertRaises(lan.CollectionError) as caught:
            lan._run(["netsh", "wlan", "show", "interfaces"])
        self.assertEqual(caught.exception.reason, "collect_failed")

    @unittest.skipUnless(os.name == "nt", "Windows console flags")
    def test_console_helpers_are_hidden(self):
        with mock.patch("lan_identity.subprocess.run") as run:
            run.return_value.stdout = b""
            lan._run(["route", "print", "-4"])
        kwargs = run.call_args.kwargs
        self.assertEqual(kwargs["creationflags"], subprocess.CREATE_NO_WINDOW)
        self.assertTrue(kwargs["startupinfo"].dwFlags & subprocess.STARTF_USESHOWWINDOW)


if __name__ == "__main__":
    unittest.main()
