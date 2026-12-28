"""Retain opaque AirDrop envelopes for review. Never extract or submit models."""

import hashlib
import os
import shutil
import tempfile
import time
import uuid
from pathlib import Path

from .spool import MAX_WIRE, private_dir, sync_dir, unpack_one, write_json

MAX_ITEMS = 32
MAX_TOTAL = 512 * 1024**2
RESERVE = 1024**3


class Discard:
    def write(self, data):
        return len(data)


def retain(root, wire, content_type="application/x-cpio", source_sha256=None):
    """Inspect only bounded CPIO headers; retain the original wire bytes."""
    root = private_dir(root)
    wire.seek(0, 2)
    size = wire.tell()
    if not 0 < size <= MAX_WIRE:
        raise ValueError("Quarantine transfer exceeds limit")
    entries = list(root.iterdir())
    if (
        len(entries) >= MAX_ITEMS
        or sum(
            (item / "transfer.cpio").stat().st_size
            for item in entries
            if item.is_dir() and (item / "transfer.cpio").is_file()
        )
        + size
        > MAX_TOTAL
    ):
        raise ValueError("Quarantine capacity exceeded")
    if shutil.disk_usage(root).free < RESERVE + size:
        raise ValueError("Quarantine storage reserve would be violated")
    wire.seek(0)
    name = unpack_one(wire, Discard())
    wire.seek(0)
    work = Path(tempfile.mkdtemp(prefix=".incoming-", dir=root))
    try:
        digest = hashlib.sha256()
        with (work / "transfer.cpio").open("xb") as out:
            while block := wire.read(65536):
                out.write(block)
                digest.update(block)
            out.flush()
            os.fsync(out.fileno())
        write_json(
            work / "receipt.json",
            {
                "status": "quarantined",
                "claimed_filename": name,
                "wire_sha256": digest.hexdigest(),
                "wire_size": size,
                "source_content_type": content_type,
                "source_sha256": source_sha256,
                "received_at": time.time(),
                "processed": False,
            },
        )
        sync_dir(work)
        identity = uuid.uuid4().hex
        work.rename(root / identity)
        sync_dir(root)
        return identity
    finally:
        if work.exists():
            shutil.rmtree(work)
