"""iOS 的局域网权限和 ATS 配置必须随源码一起可核对。

两份 Info.plist 分别是 Debug/Release 的构建输入；这里只做静态配置检查，
不启动模拟器，也不证明真机权限弹窗或 ATS 行为。
"""
from pathlib import Path
import plistlib

import pytest

IOS_ROOT = Path(__file__).resolve().parents[1] / "native" / "ios" / "Reno"
PLISTS = ("Info.plist", "Info-Debug.plist")


def load(name):
    with (IOS_ROOT / name).open("rb") as stream:
        return plistlib.load(stream)


@pytest.mark.parametrize("name", PLISTS)
def test_ios_plists_declare_local_network_and_camera_usage(name):
    value = load(name)
    assert isinstance(value.get("NSLocalNetworkUsageDescription"), str)
    assert value["NSLocalNetworkUsageDescription"].strip()
    assert isinstance(value.get("NSCameraUsageDescription"), str)
    assert value["NSCameraUsageDescription"].strip()
    assert value["NSAppTransportSecurity"]["NSAllowsLocalNetworking"] is True


def test_release_does_not_enable_arbitrary_loads():
    release = load("Info.plist")["NSAppTransportSecurity"]
    assert "NSAllowsArbitraryLoads" not in release


def test_debug_keeps_arbitrary_loads_for_local_stub_only():
    debug = load("Info-Debug.plist")["NSAppTransportSecurity"]
    assert debug["NSAllowsArbitraryLoads"] is True
