#!/usr/bin/env python3
"""Command entry point for the standalone radio guard."""

import runpy
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

if __name__ == "__main__":
    runpy.run_module("neptune_native_airdrop.radio_guard", run_name="__main__")
