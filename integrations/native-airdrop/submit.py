#!/usr/bin/env python3
"""Command entry point for explicit native archive submission."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from neptune_native_airdrop.submit import main, submit  # noqa: E402, F401

if __name__ == "__main__":
    main()
