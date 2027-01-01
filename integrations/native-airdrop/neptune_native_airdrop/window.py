"""Validate the private, boot scoped acceptance window and its hard deadline."""

import json
import os
import stat
import subprocess
import time
from pathlib import Path

from .backends import backend

SECONDS = 300
BOOT_ID = Path("/proc/sys/kernel/random/boot_id")


def selection(path):
    return backend(json.loads(path.read_text()).get("backend", "owl"))


def create(path, selected="owl"):
    backend(selected)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    data = {
        "mode": "quarantine",
        "allow_unverified_peers": True,
        "boot_id": BOOT_ID.read_text().strip(),
        "expires_monotonic": time.monotonic() + SECONDS,
    }
    if selected != "owl":
        data["backend"] = selected
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w") as out:
        json.dump(data, out)
        out.flush()
        os.fsync(out.fileno())


def deadline(path):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError("Window configuration must be private and owned")
    data = json.loads(path.read_text())
    now = time.monotonic()
    expires = data.get("expires_monotonic", 0)
    selected = backend(data.get("backend", "owl"))
    keys = {"mode", "allow_unverified_peers", "boot_id", "expires_monotonic"}
    if "backend" in data:
        keys.add("backend")
    if (
        set(data) != keys
        or data["mode"] != "quarantine"
        or data["allow_unverified_peers"] is not True
        or data["boot_id"] != BOOT_ID.read_text().strip()
        or type(expires) not in (float, int)
        or not now < expires <= now + SECONDS
    ):
        raise ValueError("A current explicit quarantine window is required")
    result = subprocess.run(
        [
            "systemctl",
            "show",
            selected.unit,
            "--property=ActiveEnterTimestampMonotonic",
            "--value",
        ],
        capture_output=True,
        text=True,
        timeout=5,
        check=True,
    )
    started = int(result.stdout.strip()) / 1_000_000
    if not 0 < started <= now:
        raise ValueError("Guarded transport has no active start timestamp")
    limit = min(expires, started + SECONDS)
    if limit <= now:
        raise ValueError("Acceptance window has expired")
    return limit
