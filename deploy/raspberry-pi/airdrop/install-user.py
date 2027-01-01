#!/usr/bin/env python3
"""Stage user units and a disabled configuration without starting services."""

import argparse
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
UNITS = (
    "neptune-airdrop-receiver.service",
    "neptune-airdrop-drain.service",
    "neptune-airdrop-drain.timer",
)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--install", action="store_true")
    args = parser.parse_args()
    home = Path.home()
    if ROOT != home / "elegoo-neptune-2-3d-printer":
        parser.error("Unit paths require the existing Neptune checkout in the home directory")
    units = home / ".config/systemd/user"
    config = home / ".config/neptune-airdrop/config.json"
    if any((units / name).exists() for name in UNITS):
        parser.error("Existing units must be reviewed and backed up before replacement")
    if not (home / "src/opendrop/.venv/bin/python").is_file():
        parser.error("Existing OpenDrop virtual environment is unavailable")
    if not args.install:
        print("Dry run: user units can be staged; no services changed")
        return
    units.mkdir(parents=True, exist_ok=True)
    config.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not config.exists():
        fd = os.open(config, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as out:
            out.write((ROOT / "deploy/raspberry-pi/airdrop/config.example.json").read_bytes())
    for name in UNITS:
        with (units / name).open("xb") as out:
            out.write((ROOT / "deploy/raspberry-pi/airdrop" / name).read_bytes())
    print("Staged user units and disabled configuration. No service was enabled or started.")


if __name__ == "__main__":
    main()
