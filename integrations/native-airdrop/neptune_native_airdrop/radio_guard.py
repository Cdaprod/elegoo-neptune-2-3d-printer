#!/usr/bin/env python3
"""Check the dedicated adapter and supervise the explicitly started OWL service."""

import hashlib
import json
import signal
import stat
import subprocess
import sys
import time
from pathlib import Path

RADIO = "wlan1"
MANAGEMENT = "wlan0"
USB_ID = "0bda:0811"
MANAGEMENT_IP = "192.168.0.20"
ADAPTER_IDS = {"alfa": USB_ID, "tplink": "2357:0120"}
RUST_ROOT = Path("/usr/local/libexec/neptune-airdrop-rust")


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


def check(sys_net=Path("/sys/class/net"), query=ip_json, expected_usb=USB_ID):
    if expected_usb not in ADAPTER_IDS.values() or usb_identity(RADIO, sys_net) != expected_usb:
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
        "usb_id": expected_usb,
        "management": MANAGEMENT,
        "management_address_preserved": True,
    }


def rust_binary():
    """Only execute a root-owned, pinned installation, never a user build tree."""
    for path in (RUST_ROOT, RUST_ROOT / "filin", RUST_ROOT / "filin.sha256"):
        info = path.lstat()
        if stat.S_ISLNK(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
            raise ValueError("Rust transport installation requires administrator review")
    binary = RUST_ROOT / "filin"
    expected = (RUST_ROOT / "filin.sha256").read_text().strip()
    with binary.open("rb") as stream:
        actual = hashlib.file_digest(stream, "sha256").hexdigest()
    if actual != expected:
        raise ValueError("Rust transport checksum mismatch")
    return binary


def supervise(adapter=None):
    if adapter is None:
        check()
        command = ["/usr/local/libexec/neptune-airdrop/owl", "-i", RADIO]
    else:
        if adapter not in ADAPTER_IDS:
            raise ValueError("Unknown dedicated adapter")
        check(expected_usb=ADAPTER_IDS[adapter])
        command = [str(rust_binary()), "-i", RADIO, "-h", "awdl0", "--no-http"]
    child = subprocess.Popen(
        command, start_new_session=True, env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin"}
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
                if adapter is None:
                    check()
                else:
                    check(expected_usb=ADAPTER_IDS[adapter])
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
        elif len(sys.argv) == 3 and sys.argv[1] == "--supervise-rust":
            supervise(sys.argv[2])
        elif not sys.argv[1:]:
            print(json.dumps(check()))
        else:
            raise ValueError("Unsupported arguments")
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        raise SystemExit("Radio preflight failed: " + str(error)) from error
