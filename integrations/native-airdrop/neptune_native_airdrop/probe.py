"""Read-only capability report for the dedicated USB radio; never starts a link."""

import ipaddress
import json
import shutil
import subprocess
from pathlib import Path

from .backends import BACKENDS
from .radio_guard import RADIO, check, usb_identity


def neighbor_summary(net, run):
    """A read-only link-local neighbor signal, not proof of file delivery."""
    if not (net / "awdl0").exists():
        return {"available": False}
    try:
        result = run(
            ["ip", "-j", "-6", "neigh", "show", "dev", "awdl0"],
            capture_output=True,
            text=True,
            timeout=5,
            check=True,
        )
        count = 0
        for entry in json.loads(result.stdout):
            try:
                if ipaddress.IPv6Address(entry["dst"]).is_link_local and not (
                    {"FAILED", "INCOMPLETE"} & set(entry.get("state", []))
                ):
                    count += 1
            except (KeyError, ValueError):
                continue
        return {"available": True, "link_local_neighbors": count}
    except (OSError, ValueError, subprocess.SubprocessError):
        return {"available": False}


def report(net=Path("/sys/class/net"), run=subprocess.run):
    result = {
        "interface": RADIO,
        "backends": {},
        "data_transfer_verified": False,
        "awdl_neighbor_signal": neighbor_summary(net, run),
    }
    try:
        identity = usb_identity(RADIO, net)
    except OSError:
        identity = None
    result["usb_id"] = identity
    for key, spec in BACKENDS.items():
        result["backends"][key] = {"adapter_present": identity == spec.usb_id}
    if identity is None:
        return result
    try:
        result["driver"] = (net / RADIO / "device/driver").resolve(strict=True).name
        phy = (net / RADIO / "phy80211").resolve(strict=True).name
        iw = shutil.which("iw") or "/usr/sbin/iw"
        output = run(
            [iw, "phy", phy, "info"], capture_output=True, text=True, timeout=5, check=True
        ).stdout
        result["monitor_advertised"] = "* monitor" in output
        result["active_monitor_advertised"] = "Device supports active monitor" in output
    except (OSError, subprocess.SubprocessError):
        result["capability_probe"] = "unavailable"
    if identity in {spec.usb_id for spec in BACKENDS.values()}:
        try:
            check(sys_net=net, expected_usb=identity)
            result["management_guard"] = "passed"
        except (OSError, ValueError, subprocess.SubprocessError):
            result["management_guard"] = "blocked"
    return result


if __name__ == "__main__":
    print(json.dumps(report(), sort_keys=True))
