"""Bounded native AirDrop handoff. No archive paths are extracted to disk."""

import fcntl
import gzip
import hashlib
import http.client
import json
import os
import re
import shutil
import stat
import tempfile
import time
import uuid
import zlib
from pathlib import Path

from .submit import artifact_policy, submit

FORMATS = {".stl", ".step", ".stp", ".3mf"}
MAX_FILE = artifact_policy.MAX_BYTES
MAX_WIRE = MAX_FILE + 65536
MAX_PENDING = 32


def private_dir(path):
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError("Queue directory must be private and owned by the receiver")
    return path


def sync_dir(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def write_json(path, data):
    fd, tmp = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "w") as out:
            json.dump(data, out, sort_keys=True)
            out.flush()
            os.fsync(out.fileno())
        os.replace(tmp, path)
        sync_dir(path.parent)
    finally:
        Path(tmp).unlink(missing_ok=True)


class BoundedReader:
    def __init__(self, stream, limit):
        self.stream = stream
        self.remaining = limit

    def read(self, count):
        data = self.stream.read(min(count, self.remaining + 1))
        self.remaining -= len(data)
        if self.remaining < 0:
            raise ValueError("Expanded cpio exceeds limit")
        return data


def unpack_one(source, target):
    # OpenDrop sends gzip-compressed cpio; also accept uncompressed cpio.
    source.seek(0)
    compressed = source.read(2) == b"\x1f\x8b"
    source.seek(0)
    try:
        if compressed:
            with gzip.GzipFile(fileobj=source) as stream:
                return unpack_cpio(BoundedReader(stream, MAX_WIRE), target)
        return unpack_cpio(BoundedReader(source, MAX_WIRE), target)
    except (EOFError, gzip.BadGzipFile, zlib.error) as error:
        raise ValueError("Invalid compressed cpio") from error


def unpack_cpio(source, target):
    """Read one regular file from odc or newc CPIO; ignore no paths or links."""
    found = None
    while True:
        magic = source.read(6)
        if magic == b"070707":
            rest = source.read(70)
            if len(rest) != 70:
                raise ValueError("Truncated cpio header")
            # POSIX odc header has 76 bytes; parse using fixed field widths.
            raw = rest
            try:
                mode, links = int(raw[12:18], 8), int(raw[30:36], 8)
                namesize, size = int(raw[53:59], 8), int(raw[59:70], 8)
            except ValueError as error:
                raise ValueError("Invalid cpio header") from error
            alignment = 1
        elif magic in (b"070701", b"070702"):
            raw = source.read(104)
            if len(raw) != 104:
                raise ValueError("Truncated cpio header")
            try:
                fields = [int(raw[i : i + 8], 16) for i in range(0, 104, 8)]
                mode, links, size, namesize = fields[1], fields[4], fields[6], fields[11]
            except ValueError as error:
                raise ValueError("Invalid cpio header") from error
            alignment = 4
        else:
            raise ValueError("Unsupported cpio format")
        if not 1 <= namesize <= 256 or not 0 <= size <= MAX_FILE:
            raise ValueError("CPIO entry exceeds limits")
        name = source.read(namesize)
        if len(name) != namesize or not name.endswith(b"\0"):
            raise ValueError("Invalid cpio name")
        padding = (-(76 if alignment == 1 else 110) - namesize) % alignment
        if len(source.read(padding)) != padding:
            raise ValueError("Truncated cpio padding")
        try:
            name = name[:-1].decode("utf-8")
        except UnicodeError as error:
            raise ValueError("Invalid filename encoding") from error
        if name == "TRAILER!!!":
            trailing = source.read(65537)
            if size or not found or len(trailing) > 65536 or any(trailing) or source.read(1):
                raise ValueError("Invalid cpio trailer")
            return found
        if name in (".", "./") and stat.S_ISDIR(mode) and size == 0:
            continue
        if name.startswith("./"):
            name = name[2:]
        if (
            found
            or not stat.S_ISREG(mode)
            or links != 1
            or not size
            or Path(name).name != name
            or "\\" in name
            or Path(name).suffix.lower() not in FORMATS
        ):
            raise ValueError("Expected one supported regular model file")
        artifact_policy.transport_kind(name)
        found = name
        # target is an already-open private file; never use the archive path as a path.
        remaining = size
        while remaining:
            block = source.read(min(65536, remaining))
            if not block:
                raise ValueError("Truncated cpio payload")
            target.write(block)
            remaining -= len(block)
        padding = (-size) % alignment
        if len(source.read(padding)) != padding:
            raise ValueError("Truncated cpio padding")


def enqueue(root, source, identity=None):
    if identity is not None and not re.fullmatch(r"[a-f0-9]{32}", identity):
        raise ValueError("Invalid queue identity")
    root = private_dir(root)
    pending = private_dir(root / "pending")
    private_dir(root / "completed")
    private_dir(root / "failed")
    if len(list(pending.iterdir())) >= MAX_PENDING:
        raise ValueError("Pending queue is full")
    if shutil.disk_usage(root).free < 1024**3 + MAX_FILE:
        raise ValueError("Queue storage reserve would be violated")
    work = Path(tempfile.mkdtemp(prefix=".incoming-", dir=root))
    try:
        payload = work / "payload"
        with payload.open("xb") as out:
            name = unpack_one(source, out)
            out.flush()
            os.fsync(out.fileno())
        named = work / name
        payload.rename(named)
        artifact_policy.validate_transport_content(named, name)
        if named.suffix.lower() == ".3mf":
            from zipfile import ZipFile

            with ZipFile(named) as package:
                if any(
                    n.lower().endswith((".gcode", ".gco", ".gc", ".g")) for n in package.namelist()
                ):
                    raise ValueError("Only unsliced 3MF files are accepted")
        with named.open("rb") as data:
            digest = hashlib.file_digest(data, "sha256").hexdigest()
        write_json(
            work / "record.json",
            {"filename": name, "sha256": digest, "attempts": 0, "next_attempt": 0},
        )
        sync_dir(work)
        identity = identity or uuid.uuid4().hex
        # A review can be interrupted after publication but before its marker
        # is written. Reuse the same queue identity only for the same bytes.
        for directory in (pending, root / "completed", root / "failed"):
            existing = directory / identity
            if existing.exists():
                record = json.loads((existing / "record.json").read_text())
                if record.get("sha256") != digest:
                    raise ValueError("Conflicting queue identity")
                return identity
        work.rename(pending / identity)
        sync_dir(pending)
        sync_dir(root)
        return identity
    finally:
        if work.exists():
            shutil.rmtree(work)


def drain(root, token_file, port=8000, clock=time.time):
    root = private_dir(root)
    pending = private_dir(root / "pending")
    completed = private_dir(root / "completed")
    failed = private_dir(root / "failed")
    outcomes = []
    with (root / ".worker.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        for item in sorted(pending.iterdir())[:MAX_PENDING]:
            if item.is_symlink() or not item.is_dir():
                continue
            record = {}
            try:
                record = json.loads((item / "record.json").read_text())
                if not isinstance(record, dict):
                    record = {}
                    raise ValueError("Invalid queue record")
                name = record["filename"]
                artifact_policy.transport_kind(name)
                if Path(name).suffix.lower() not in FORMATS or not re.fullmatch(
                    r"[a-f0-9]{64}", record["sha256"]
                ):
                    raise ValueError("Invalid queued model")
                if clock() < record["next_attempt"]:
                    continue
                receipt = submit(item, name, token_file, port, expected_sha=record["sha256"])
                if receipt["sha256"] != record["sha256"]:
                    raise ValueError("Queued content changed")
                write_json(item / "receipt.json", receipt)
                destination = completed / item.name
                item.rename(destination)
                sync_dir(pending)
                sync_dir(completed)
                # Canonical custody is verified; retain the receipt, not a second payload.
                try:
                    (destination / name).unlink(missing_ok=True)
                    sync_dir(destination)
                except OSError:
                    pass  # Canonical receipt remains authoritative; cleanup can be inspected.
                outcomes.append("archived")
            except (OSError, ValueError, KeyError, TypeError, http.client.HTTPException) as error:
                if not item.exists() and (completed / item.name / "receipt.json").is_file():
                    outcomes.append("archived")
                    continue
                # Preserve bytes for operator recovery; never retry physical actions.
                previous = record.get("attempts", 0)
                attempts = (previous if isinstance(previous, int) and 0 <= previous < 5 else 4) + 1
                record.update(
                    attempts=attempts,
                    last_error=type(error).__name__,
                    next_attempt=clock() + min(3600, 30 * 2 ** min(attempts, 7)),
                )
                write_json(item / "record.json", record)
                if attempts >= 5:
                    item.rename(failed / item.name)
                    sync_dir(pending)
                    sync_dir(failed)
                outcomes.append("failed" if attempts >= 5 else "retry_pending")
    return outcomes


def retry(root, identity):
    if not re.fullmatch(r"[a-f0-9]{32}", identity):
        raise ValueError("Invalid queue identity")
    root = private_dir(root)
    pending = private_dir(root / "pending")
    failed = private_dir(root / "failed")
    with (root / ".worker.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        item = failed / identity
        if item.is_symlink() or not item.is_dir() or len(list(pending.iterdir())) >= MAX_PENDING:
            raise ValueError("Failed item unavailable or pending queue full")
        record = json.loads((item / "record.json").read_text())
        artifact_policy.transport_kind(record["filename"])
        record.update(attempts=0, next_attempt=0)
        write_json(item / "record.json", record)
        item.rename(pending / identity)
        sync_dir(failed)
        sync_dir(pending)
