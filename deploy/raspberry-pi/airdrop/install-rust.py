#!/usr/bin/env python3
"""Stage a reviewed Rust link backend without starting or enabling services."""

import argparse
import hashlib
import os
import shutil
import stat
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
DEST = Path("/usr/local/libexec/neptune-airdrop-rust")
UNIT = Path("/etc/systemd/system/neptune-awdl-rust@.service")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--filin", type=Path, required=True)
    parser.add_argument("--sha256", required=True)
    parser.add_argument("--install", action="store_true")
    args = parser.parse_args()
    info = args.filin.lstat()
    if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= 64 * 1024**2:
        parser.error("Expected a bounded regular binary")
    binary = args.filin.read_bytes()
    if hashlib.sha256(binary).hexdigest() != args.sha256:
        parser.error("Binary checksum mismatch")
    if not args.install:
        print("Verified binary only; nothing installed")
        return
    if os.geteuid() != 0:
        parser.error("Installation requires administrator authorization")
    if DEST.exists() or UNIT.exists():
        parser.error("Existing Rust installation requires separate review")
    DEST.mkdir(mode=0o755)
    DEST.chmod(0o755)
    unit_created = False
    try:
        (DEST / "filin").write_bytes(binary)
        (DEST / "filin").chmod(0o755)
        (DEST / "filin.sha256").write_text(args.sha256 + "\n")
        (DEST / "filin.sha256").chmod(0o644)
        shutil.copyfile(
            ROOT / "integrations/native-airdrop/neptune_native_airdrop/radio_guard.py",
            DEST / "radio_guard.py",
        )
        (DEST / "radio_guard.py").chmod(0o644)
        with UNIT.open("xb") as unit:
            unit_created = True
            unit.write((Path(__file__).parent / UNIT.name).read_bytes())
        UNIT.chmod(0o644)
    except BaseException:
        # Only remove files created in this fresh directory; never replace an installation.
        shutil.rmtree(DEST)
        if unit_created:
            UNIT.unlink()
        raise
    print("Staged only. No service started or enabled; reload requires separate approval.")


if __name__ == "__main__":
    main()
