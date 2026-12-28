#!/usr/bin/env python3
"""Check the dedicated adapter and supervise the explicitly started OWL service."""

import json
import signal
import subprocess
import sys
import time
from pathlib import Path

RADIO = "wlan1"
MANAGEMENT = "wlan0"
USB_ID = "0bda:0811"
MANAGEMENT_IP = "192.168.0.20"


def usb_identity(interface, sys_net=Path("/sys/class/net")):
    device = (sys_net / interface / "device").resolve(strict=True)
    for parent in (device, *device.parents):
        vendor, product = parent / "idVendor", parent / "idProduct"
        if vendor.is_file() and product.is_file():
            return vendor.read_text().strip().lower() + ":" + product.read_text().strip().lower()
    return None


def ip_json(*args):
    result = subprocess.run(
        ["ip", "-j", *args], capture_output=True, text=True, timeout=5, check=True
    )
    return json.loads(result.stdout)


def check(sys_net=Path("/sys/class/net"), query=ip_json):
    if usb_identity(RADIO, sys_net) != USB_ID:
        raise ValueError("Dedicated USB adapter identity does not match")
    radio = query("address", "show", "dev", RADIO)
    management = query("address", "show", "dev", MANAGEMENT)
    if len(radio) != 1 or radio[0].get("addr_info"):
        raise ValueError("Dedicated adapter has an address or is unavailable")
    if len(management) != 1 or not any(
        a.get("family") == "inet" and a.get("local") == MANAGEMENT_IP
        for a in management[0].get("addr_info", [])
    ):
        raise ValueError("Management address is not on the expected interface")
    for family in ("-4", "-6"):
        routes = query(family, "route", "show", "default")
        if any(route.get("dev") == RADIO for route in routes):
            raise ValueError("Dedicated adapter has a default route")
        if family == "-4" and not any(route.get("dev") == MANAGEMENT for route in routes):
            raise ValueError("Management default route is unavailable")
    return {
        "radio": RADIO,
        "usb_id": USB_ID,
        "management": MANAGEMENT,
        "management_address_preserved": True,
    }


def supervise():
    check()
    child = subprocess.Popen(
        ["/usr/local/libexec/neptune-airdrop/owl", "-i", RADIO], start_new_session=True
    )
    stopping = False

    def stop(_signal, _frame):
        nonlocal stopping
        stopping = True

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    try:
        while not stopping and child.poll() is None:
            time.sleep(5)
            if not stopping:
                check()
        if not stopping:
            raise ValueError("AWDL process exited; operator review required")
    finally:
        if child.poll() is None:
            child.terminate()
            try:
                child.wait(timeout=10)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()


if __name__ == "__main__":
    try:
        if sys.argv[1:] == ["--supervise"]:
            supervise()
        elif not sys.argv[1:]:
            print(json.dumps(check()))
        else:
            raise ValueError("Unsupported arguments")
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        raise SystemExit("Radio preflight failed: " + str(error)) from error
