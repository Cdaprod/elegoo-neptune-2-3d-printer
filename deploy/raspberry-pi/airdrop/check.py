#!/usr/bin/env python3
"""Read-only hardware inventory for native AirDrop; never configures an interface."""
import json
from pathlib import Path


def wireless_devices(root=Path("/sys/class/net")):
    result = []
    for net in sorted(root.iterdir()):
        if not (net / "wireless").exists() and not (net / "phy80211").exists():
            continue
        device = (net / "device").resolve()
        usb = any((p / "subsystem").resolve().name == "usb" for p in (device, *device.parents))
        result.append({"interface": net.name, "usb": usb})
    return result


if __name__ == "__main__":
    devices = wireless_devices()
    print(json.dumps({"wireless_devices": devices, "usb_candidate_present": any(
        item["usb"] for item in devices), "native_airdrop_qualified": False,
        "note": "Hardware presence alone does not establish AWDL compatibility"}, indent=2))
