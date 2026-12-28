#!/usr/bin/env python3
"""Start one supervised quarantine window after interactive sudo authentication."""

import argparse
import hashlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "integrations/native-airdrop"))
from neptune_native_airdrop.receiver import transport_ready  # noqa: E402
from neptune_native_airdrop.service_status import (  # noqa: E402
    failure,
    service_report,
    wait_ready,
)
from neptune_native_airdrop.spool import private_dir  # noqa: E402
from neptune_native_airdrop.window import SECONDS, create  # noqa: E402

OWL_HASH = "af69c6e67aa828de0e3a461c10684f5e93c8aa84204c89ea3b76ba80f528f1fc"
UNIT = "neptune-airdrop-window.service"
TRANSPORT = "neptune-awdl.service"


def run(*args, check=True):
    return subprocess.run(args, check=check)


def active(unit, user=False):
    command = ["systemctl", *(["--user"] if user else []), "is-active", "--quiet", unit]
    return subprocess.run(command, check=False).returncode == 0


def verify_installed(binary):
    directory = Path("/usr/local/libexec/neptune-airdrop")
    pairs = (
        (directory / "owl", binary),
        (
            directory / "radio_guard.py",
            ROOT / "integrations/native-airdrop/neptune_native_airdrop/radio_guard.py",
        ),
        (Path("/etc/systemd/system") / TRANSPORT, ROOT / "deploy/raspberry-pi/airdrop" / TRANSPORT),
    )
    for installed, source in pairs:
        info = installed.lstat()
        if installed.is_symlink() or info.st_uid != 0 or info.st_mode & 0o022:
            raise ValueError("Installed transport files require administrator review")
        if (
            hashlib.sha256(installed.read_bytes()).digest()
            != hashlib.sha256(source.read_bytes()).digest()
        ):
            raise ValueError("Installed transport differs from the reviewed source")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--revision")
    parser.add_argument("--check-imports", action="store_true")
    parser.add_argument("--check-service", action="store_true")
    args = parser.parse_args()
    if args.check_imports:
        module = sys.modules[transport_ready.__module__]
        expected = ROOT / "integrations/native-airdrop/neptune_native_airdrop/receiver.py"
        if Path(module.__file__).resolve() != expected.resolve():
            parser.error("Native receiver resolved outside the reviewed checkout")
        print(json.dumps({"transport_module": transport_ready.__module__, "source": str(expected)}))
        return
    if args.check_service:
        print(json.dumps(service_report(), sort_keys=True))
        return
    if not args.revision:
        parser.error("--revision is required to start a window")
    if os.geteuid() == 0:
        parser.error("Run as the normal operator, not as root")
    head = subprocess.check_output(["git", "-C", str(ROOT), "rev-parse", "HEAD"], text=True).strip()
    dirty = subprocess.check_output(
        ["git", "-C", str(ROOT), "status", "--porcelain", "--untracked-files=no"]
    )
    if head != args.revision or dirty:
        parser.error("Checkout must match the reviewed revision with no tracked edits")
    binary = Path.home() / "src/owl/build/daemon/owl"
    if binary.is_symlink() or hashlib.sha256(binary.read_bytes()).hexdigest() != OWL_HASH:
        parser.error("OWL binary does not match the reviewed checksum")
    config = Path.home() / ".config/neptune-airdrop/window.json"
    state = Path.home() / ".local/state/neptune-airdrop"
    if config.exists() or active(UNIT, user=True) or active(TRANSPORT):
        parser.error("An existing window or transport requires review")
    previous = service_report()
    if previous["code"] == "radio_operation_unsupported":
        parser.error(str(failure(previous)) + "; resolve the hardware limitation before retrying")
    print(
        "Authenticate locally to install the guarded transport if needed "
        "and start ONE five-minute quarantine window.",
        flush=True,
    )
    run("sudo", "-v")
    installed = Path("/etc/systemd/system") / TRANSPORT
    if not installed.exists():
        run(
            "sudo",
            "-n",
            "python3",
            str(ROOT / "deploy/raspberry-pi/airdrop/install.py"),
            "--owl-source",
            str(binary),
            "--owl-sha256",
            OWL_HASH,
            "--install",
        )
        run("sudo", "-n", "systemctl", "daemon-reload")
    verify_installed(binary)
    os.umask(0o077)
    state.mkdir(mode=0o700, parents=True, exist_ok=True)
    private_dir(state)
    create(config)
    transport_started = False
    receiver_started = False
    try:
        transport_started = True
        try:
            run("sudo", "-n", "systemctl", "start", TRANSPORT)
        except subprocess.CalledProcessError as error:
            raise failure(service_report()) from error
        wait_ready(transport_ready)
        run(
            "systemd-run",
            "--user",
            "--collect",
            "--unit=" + UNIT,
            "--property=RuntimeMaxSec=300",
            "--property=NoNewPrivileges=yes",
            "--property=PrivateTmp=yes",
            "--property=ProtectSystem=strict",
            "--property=ProtectHome=read-only",
            "--property=ReadWritePaths=" + str(state),
            "--setenv=PYTHONDONTWRITEBYTECODE=1",
            str(Path.home() / "src/opendrop/.venv/bin/python"),
            str(ROOT / "integrations/native-airdrop/receiver.py"),
            "serve-window",
            "--config",
            str(config),
            "--state",
            str(state),
        )
        receiver_started = True
        print(
            "Window started. Check the iPhone AirDrop picker and send your samples now. "
            "Files stay quarantined.",
            flush=True,
        )
        end = time.monotonic() + SECONDS
        while time.monotonic() < end:
            if not active(UNIT, user=True) or not active(TRANSPORT):
                break
            time.sleep(2)
    finally:
        if receiver_started:
            run("systemctl", "--user", "stop", UNIT, check=False)
        if transport_started:
            run("sudo", "-n", "systemctl", "stop", TRANSPORT, check=False)
        config.unlink(missing_ok=True)
        print("Window closed. Quarantined files were not processed.", flush=True)


if __name__ == "__main__":
    main()
