#!/usr/bin/env python3
"""Read-only hardware inventory for native AirDrop; never configures an interface."""

import argparse
import json
import platform
import re
import shutil
import subprocess
import time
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


def read_command(tool, *args):
    # Noninteractive SSH often omits /usr/sbin from PATH.
    executable = shutil.which(tool) or (
        str(Path("/usr/sbin") / tool) if (Path("/usr/sbin") / tool).is_file() else None
    )
    if not executable:
        return None
    try:
        result = subprocess.run([executable, *args], capture_output=True, text=True, timeout=10)
        return result.stdout if result.returncode == 0 else None
    except (OSError, subprocess.TimeoutExpired):
        return None


def capabilities(text):
    if text is None:
        return {"status": "unavailable"}
    modes = re.search(
        r"Supported interface modes:(.*?)(?=\n\s*Band \d+:|\n\s*Supported commands:|\Z)",
        text,
        re.S,
    )
    commands = re.search(
        r"Supported commands:(.*?)(?=\n\s*(?:software interface modes|Supported TX frame types|"
        r"Supported RX frame types|Supported extended features|HT Capability overrides)|\Z)",
        text,
        re.S,
    )
    advertised = (
        set(re.findall(r"^\s*\*\s+([a-zA-Z0-9_]+)\s*$", commands[1], re.M)) if commands else None
    )
    channels = {}
    for channel in (6, 44, 149):
        line = next(
            (
                s
                for s in text.splitlines()
                if "MHz" in s and re.search(r"\[" + str(channel) + r"\]", s)
            ),
            None,
        )
        channels[str(channel)] = (
            "not_reported"
            if line is None
            else "disabled"
            if "disabled" in line.lower()
            else "restricted"
            if any(flag in line.lower() for flag in ("no ir", "radar detection"))
            else "advertised"
        )
    return {
        "status": "available",
        "monitor_advertised": None
        if modes is None
        else bool(re.search(r"\*\s+monitor\b", modes[1])),
        "bands": len(re.findall(r"\bBand \d+:", text)),
        "channels": channels,
        "commands_advertised": None
        if advertised is None
        else {
            command: command in advertised
            for command in ("frame", "set_channel", "remain_on_channel")
        },
        "interface_combinations_reported_unsupported": "interface combinations are not supported"
        in text,
    }


def inspect_interface(name, root=Path("/sys/class/net")):
    if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,14}", name):
        raise ValueError("Invalid interface name")
    net = root / name
    if not net.exists():
        return {"interface": name, "status": "absent"}
    device = (net / "device").resolve()
    usb = next(
        (
            p
            for p in (device, *device.parents)
            if (p / "idVendor").is_file() and (p / "idProduct").is_file()
        ),
        None,
    )
    phy = (net / "phy80211").resolve().name if (net / "phy80211").exists() else None
    phy_info = (
        read_command("iw", "phy", phy, "info") if phy and re.fullmatch(r"phy\d+", phy) else None
    )
    address_data = read_command("ip", "-j", "address", "show", "dev", name)
    route_data = read_command("ip", "-j", "route", "show", "default")
    route6_data = read_command("ip", "-j", "-6", "route", "show", "default")
    try:
        addresses = (
            None
            if address_data is None
            else sum(len(item.get("addr_info", [])) for item in json.loads(address_data))
        )
        routes = [json.loads(data) for data in (route_data, route6_data) if data is not None]
        default_route = (
            True
            if any(item.get("dev") == name for family in routes for item in family)
            else False
            if len(routes) == 2
            else None
        )
    except (ValueError, TypeError):
        addresses = default_route = None
    return {
        "interface": name,
        "status": "present",
        "driver": (device / "driver").resolve().name if (device / "driver").exists() else None,
        "usb_id": (
            (usb / "idVendor").read_text().strip() + ":" + (usb / "idProduct").read_text().strip()
        )
        if usb
        else None,
        "phy": phy,
        "operstate": (net / "operstate").read_text().strip(),
        "address_count": addresses,
        "default_route": default_route,
        "capabilities": capabilities(phy_info),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--interface", help="Inspect one existing interface without changing it")
    parser.add_argument("--samples", type=int, choices=range(1, 4), default=1)
    parser.add_argument("--interval", type=int, choices=range(0, 11), default=10)
    args = parser.parse_args()
    if not args.interface:
        devices = wireless_devices()
        print(
            json.dumps(
                {
                    "wireless_devices": devices,
                    "usb_candidate_present": any(item["usb"] for item in devices),
                    "native_airdrop_qualified": False,
                    "note": "Hardware presence alone does not establish AWDL compatibility",
                },
                indent=2,
            )
        )
        return
    samples = []
    for index in range(args.samples):
        try:
            samples.append(inspect_interface(args.interface))
        except OSError:
            samples.append({"interface": args.interface, "status": "unavailable"})
        if index + 1 < args.samples:
            time.sleep(args.interval)
    print(
        json.dumps(
            {
                "kernel": platform.release(),
                "samples": samples,
                "observations_unchanged": len(samples) > 1
                and samples[0].get("status") == "present"
                and all(s == samples[0] for s in samples),
                "frame_transmission": "not_tested",
                "iphone_interoperability": "unverified",
                "native_airdrop_qualified": False,
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
