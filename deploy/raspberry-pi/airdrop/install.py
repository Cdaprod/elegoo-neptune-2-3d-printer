#!/usr/bin/env python3
"""Stage root-owned OWL and its guard. Never enable or start a service."""

import argparse
import hashlib
import os
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
DEST = Path("/usr/local/libexec/neptune-airdrop")
UNIT = Path("/etc/systemd/system/neptune-awdl.service")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--owl-source", type=Path, required=True)
    parser.add_argument("--owl-sha256", required=True)
    parser.add_argument("--install", action="store_true")
    args = parser.parse_args()
    if args.owl_source.is_symlink() or not args.owl_source.is_file():
        parser.error("OWL source must be a regular file")
    with args.owl_source.open("rb") as source:
        binary = source.read(64 * 1024**2 + 1)
    if len(binary) > 64 * 1024**2 or hashlib.sha256(binary).hexdigest() != args.owl_sha256:
        parser.error("OWL source hash does not match the reviewed binary")
    if not args.install:
        print("Dry run: verified OWL hash; no files or services changed")
        return
    if os.geteuid() != 0:
        parser.error("Installation requires root")
    if DEST.exists() or UNIT.exists():
        parser.error("Existing installation must be reviewed and backed up before replacement")
    DEST.mkdir(parents=True, mode=0o755)
    (DEST / "owl").write_bytes(binary)
    (DEST / "owl").chmod(0o755)
    shutil.copyfile(
        ROOT / "integrations/native-airdrop/neptune_native_airdrop/radio_guard.py",
        DEST / "radio_guard.py",
    )
    (DEST / "radio_guard.py").chmod(0o644)
    shutil.copyfile(ROOT / "deploy/raspberry-pi/airdrop/neptune-awdl.service", UNIT)
    UNIT.chmod(0o644)
    print("Installed files only. Service remains disabled and unstarted.")


if __name__ == "__main__":
    main()
