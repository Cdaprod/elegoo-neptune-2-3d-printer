#!/usr/bin/env python3
"""Command entry point for the native AirDrop receiver."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from neptune_native_airdrop.receiver import main  # noqa: E402

if __name__ == "__main__":
    main()
