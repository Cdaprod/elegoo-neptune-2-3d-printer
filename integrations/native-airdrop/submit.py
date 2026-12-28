#!/usr/bin/env python3
"""Archive a completed file from a trusted local native AirDrop spool. No radio control."""

import argparse
import hashlib
import json
import os
import stat
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "integrations/mks-wifi/src/mks_wifi_bridge"))
sys.path.insert(0, str(ROOT / "integrations/lilbitdrop"))
import artifact_policy  # noqa: E402
from ingestion_client import forward  # noqa: E402


def submit(spool, name, token_file, port=8000, expected_sha=None):
    kind = artifact_policy.transport_kind(name)
    token_stat = token_file.lstat()
    if (
        not stat.S_ISREG(token_stat.st_mode)
        or token_stat.st_mode & 0o077
        or token_stat.st_uid != os.getuid()
    ):
        raise ValueError("Ingestion credential must be a private owned regular file")
    token = token_file.read_text().strip()
    if len(token) < 32:
        raise ValueError("Ingestion credential is too short")
    if not 1 <= port <= 65535:
        raise ValueError("Invalid loopback port")
    directory = os.open(spool, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        ds = os.fstat(directory)
        if ds.st_uid != os.getuid() or ds.st_mode & 0o022:
            raise ValueError("Spool must be owned and not writable by other users")
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
        with os.fdopen(fd, "rb") as source, tempfile.NamedTemporaryFile() as copy:
            before = os.fstat(source.fileno())
            if (
                not stat.S_ISREG(before.st_mode)
                or not 0 < before.st_size <= artifact_policy.MAX_BYTES
            ):
                raise ValueError("Expected a bounded regular file")
            digest = hashlib.sha256()
            remaining = before.st_size
            while remaining:
                block = source.read(min(65536, remaining))
                if not block:
                    raise ValueError("Source changed during copy")
                copy.write(block)
                digest.update(block)
                remaining -= len(block)
            after = os.fstat(source.fileno())
            if (before.st_size, before.st_mtime_ns, before.st_ctime_ns) != (
                after.st_size,
                after.st_mtime_ns,
                after.st_ctime_ns,
            ):
                raise ValueError("Source changed during copy")
            copy.flush()
            if expected_sha is not None and digest.hexdigest() != expected_sha:
                raise ValueError("Queued content failed its expected checksum")
            artifact_policy.validate_transport_content(copy.name, name)
            receipt = forward(
                copy.name,
                name,
                kind,
                digest.hexdigest(),
                before.st_size,
                "airdrop",
                token,
                port,
                provider="native_airdrop",
            )
            return {
                key: receipt.get(key)
                for key in (
                    "receipt_id",
                    "sha256",
                    "canonical_archive",
                    "archived",
                    "printing",
                    "staged",
                )
            }
    finally:
        os.close(directory)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--spool", type=Path, required=True)
    parser.add_argument("--name", required=True)
    parser.add_argument("--token-file", type=Path, required=True)
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    print(json.dumps(submit(args.spool, args.name, args.token_file, args.port)))


if __name__ == "__main__":
    main()
