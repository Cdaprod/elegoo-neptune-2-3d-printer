"""Explicit local review of quarantined envelopes; never starts a receiver or printer."""

import argparse
import fcntl
import hashlib
import json
import os
import re
import stat
import tempfile
from contextlib import contextmanager
from pathlib import Path

from .spool import MAX_WIRE, enqueue, private_dir, unpack_one, write_json


class HashSink:
    def __init__(self):
        self.digest = hashlib.sha256()
        self.size = 0

    def write(self, data):
        self.digest.update(data)
        self.size += len(data)
        return len(data)


@contextmanager
def envelope(root, identity):
    if not re.fullmatch(r"[a-f0-9]{32}", identity):
        raise ValueError("Invalid quarantine identity")
    private_dir(root)
    item = root / identity
    private_dir(item)
    receipt = json.loads((item / "receipt.json").read_text())
    fd = os.open(item / "transfer.cpio", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as source, tempfile.TemporaryFile(dir=root) as snapshot:
        info = os.fstat(source.fileno())
        if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= MAX_WIRE:
            raise ValueError("Invalid quarantined envelope")
        digest = hashlib.sha256()
        remaining = info.st_size
        while remaining:
            block = source.read(min(65536, remaining))
            if not block:
                raise ValueError("Incomplete quarantined envelope")
            snapshot.write(block)
            digest.update(block)
            remaining -= len(block)
        if digest.hexdigest() != receipt.get("wire_sha256"):
            raise ValueError("Quarantined envelope checksum mismatch")
        snapshot.seek(0)
        yield item, snapshot


def inspect(root, identity):
    with envelope(root, identity) as (_, source):
        sink = HashSink()
        name = unpack_one(source, sink)
        return {
            "id": identity,
            "filename": name,
            "sha256": sink.digest.hexdigest(),
            "size": sink.size,
        }


def approve(root, queue, identity, expected):
    if not re.fullmatch(r"[a-f0-9]{64}", expected):
        raise ValueError("An explicitly reviewed file SHA-256 is required")
    private_dir(root)
    with (root / ".review.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with envelope(root, identity) as (item, source):
            sink = HashSink()
            name = unpack_one(source, sink)
            if sink.digest.hexdigest() != expected:
                raise ValueError("Reviewed file checksum mismatch")
            marker = item / "review.json"
            if marker.exists():
                previous = json.loads(marker.read_text())
                if previous.get("sha256") != expected:
                    raise ValueError("Conflicting prior review")
                return previous
            source.seek(0)
            queued = enqueue(queue, source, identity)
            result = {
                "status": "queued_for_archive",
                "queue_id": queued,
                "filename": name,
                "sha256": expected,
            }
            write_json(marker, result)
            return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("inspect", "approve"))
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--id", required=True)
    parser.add_argument("--sha256")
    args = parser.parse_args()
    root = args.state / "quarantine"
    if args.action == "inspect":
        result = inspect(root, args.id)
    else:
        if not args.sha256:
            parser.error("--sha256 is required for approval")
        result = approve(root, args.state / "queue", args.id, args.sha256)
    print(json.dumps(result))


if __name__ == "__main__":
    main()
