#!/usr/bin/env python3
"""User-level AirDrop intake, slicing and archive worker. No printer control."""

import argparse
import fcntl
import json
import os
import select
import shutil
import sqlite3
import stat
import subprocess
import tempfile
import time
from pathlib import Path

import delivery
import keychain
from slicer import ARCHIVE_ONLY, MESH, slice_file

STATE = Path.home() / "Library/Application Support/Print Bay Gateway"
MAX_BYTES = 50 * 1024**2
EXTENSIONS = MESH | ARCHIVE_ONLY


class SliceFailure(ValueError):
    """The same model and profiles must not be retried automatically."""


def safe_name(name):
    import re

    path = Path(name)
    stem = re.sub(r"[^A-Za-z0-9_ ()-]", "_", path.stem).strip(" _-")[:145] or "model"
    return stem + path.suffix.lower()


def database(root=STATE):
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    db = sqlite3.connect(root / "jobs.sqlite", timeout=30)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA journal_mode=WAL")
    db.executescript("""
        CREATE TABLE IF NOT EXISTS jobs(
          sha TEXT PRIMARY KEY, name TEXT NOT NULL, original_name TEXT NOT NULL,
          origin TEXT NOT NULL, state TEXT NOT NULL, created REAL NOT NULL,
          updated REAL NOT NULL, attempts INTEGER NOT NULL DEFAULT 0,
          next_attempt REAL NOT NULL DEFAULT 0, manifest TEXT, source_receipt TEXT,
          output TEXT, slice_receipt TEXT, error TEXT);
        CREATE TABLE IF NOT EXISTS observations(
          path TEXT PRIMARY KEY, signature TEXT NOT NULL, status TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS slice_history(
          sha TEXT NOT NULL, saved REAL NOT NULL, manifest TEXT, output TEXT,
          source_receipt TEXT, slice_receipt TEXT);
    """)
    # Reconcile older workers that treated a canonical receipt as gallery registration.
    with db:
        for row in db.execute(
            "SELECT sha,source_receipt,slice_receipt FROM jobs WHERE state='ready_to_print'"
        ):
            receipt = json.loads(row["source_receipt"] or "{}")
            sliced = json.loads(row["slice_receipt"] or "{}")
            if (
                receipt.get("gallery") != "models_registered"
                or sliced.get("gateway_link", {}).get("state") != "linked"
            ):
                db.execute(
                    "UPDATE jobs SET state='archived_pending_gallery' WHERE sha=?",
                    (row["sha"],),
                )
    return db


def signature(info):
    return json.dumps([info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns])


def enqueue(db, root, path, origin):
    path = Path(path)
    if path.suffix.lower() not in EXTENSIONS:
        raise ValueError("Unsupported fabrication file")
    if shutil.disk_usage(root).free < 1024**3 + MAX_BYTES:
        raise ValueError("Gateway storage reserve would be violated")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    scratch = None
    try:
        with os.fdopen(fd, "rb") as source:
            before = os.fstat(source.fileno())
            if not stat.S_ISREG(before.st_mode) or not 0 < before.st_size <= MAX_BYTES:
                raise ValueError("Expected a regular file within the 50 MiB limit")
            import hashlib

            sha = hashlib.sha256()
            with tempfile.NamedTemporaryFile(dir=root, delete=False) as copy:
                scratch = Path(copy.name)
                remaining = before.st_size
                while remaining:
                    block = source.read(min(1024 * 1024, remaining))
                    if not block:
                        raise ValueError("Source changed while copying")
                    copy.write(block)
                    sha.update(block)
                    remaining -= len(block)
                copy.flush()
                os.fsync(copy.fileno())
            if signature(before) != signature(os.fstat(source.fileno())):
                raise ValueError("Source changed while copying")
        identity = sha.hexdigest()
        folder = root / "jobs" / identity
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        name = safe_name(path.name)
        # Concurrent submissions of the same digest share one immutable snapshot.
        with db:
            db.execute("BEGIN IMMEDIATE")
            old = db.execute("SELECT sha FROM jobs WHERE sha=?", (identity,)).fetchone()
            if old:
                return identity
            target = folder / name
            os.replace(scratch, target)
            scratch = None
            now = time.time()
            db.execute(
                "INSERT INTO jobs(sha,name,original_name,origin,state,created,updated) "
                "VALUES(?,?,?,?,?,?,?)",
                (identity, name, path.name[:240], origin, "queued", now, now),
            )
        return identity
    finally:
        if scratch:
            scratch.unlink(missing_ok=True)


def update(db, sha, **values):
    values["updated"] = time.time()
    with db:
        db.execute(
            "UPDATE jobs SET " + ",".join(k + "=?" for k in values) + " WHERE sha=?",
            (*values.values(), sha),
        )


def process(db, root, row):
    sha = row["sha"]
    folder = root / "jobs" / sha
    source = folder / row["name"]
    if delivery.digest(source) != sha:
        raise ValueError("Stored source checksum mismatch")
    manifest = json.loads(row["manifest"]) if row["manifest"] else None
    if source.suffix.lower() in MESH and not manifest:
        update(db, sha, state="slicing", error=None)
        run = Path(tempfile.mkdtemp(prefix="slice-", dir=folder))
        try:
            try:
                output, details = slice_file(source, run)
            except (ValueError, OSError, subprocess.TimeoutExpired) as error:
                raise SliceFailure(str(error)[:300]) from error
            if output.stat().st_size > MAX_BYTES:
                raise ValueError("Generated G-code exceeds Observatory's 50 MiB limit")
            stem = Path(row["name"]).stem
            suffix = (
                ".autosupport" if details["support"]["selected"] == "Print Bay AutoSupport" else ""
            )
            gcode = folder / (stem + suffix + ".gcode")
            if gcode.exists():
                gcode = folder / (stem + suffix + "-" + delivery.digest(output)[:12] + ".gcode")
            shutil.copyfile(output, gcode)
            comparison = run / "standard-review.gcode"
            if comparison.exists():
                baseline = folder / (
                    stem + ".standard-review-" + delivery.digest(comparison)[:12] + ".gcode"
                )
                if not baseline.exists():
                    shutil.copyfile(comparison, baseline)
            manifest = {
                **details,
                "original_filename": row["original_name"],
                "source_sha256": sha,
                "gcode_filename": gcode.name,
                "gcode_sha256": delivery.digest(gcode),
            }
            update(db, sha, manifest=json.dumps(manifest), output=gcode.name)
        finally:
            # Only the worker's fresh temporary slice directory is removed.
            shutil.rmtree(run)
    row = db.execute("SELECT * FROM jobs WHERE sha=?", (sha,)).fetchone()
    update(db, sha, state="delivering", error=None)
    if not row["source_receipt"]:
        receipt = delivery.send(source, "printbay-gateway:source:" + sha)
        update(db, sha, source_receipt=json.dumps(receipt))
    if manifest:
        output = folder / row["output"]
        if delivery.digest(output) != manifest["gcode_sha256"]:
            raise ValueError("Stored G-code checksum mismatch")
        if not row["slice_receipt"]:
            summary = {
                **manifest,
                "profiles": {k: v["name"] for k, v in manifest["profiles"].items()},
            }
            receipt = delivery.send(output, delivery.slice_uri(summary))
            update(db, sha, slice_receipt=json.dumps(receipt))
        source_receipt = json.loads(
            db.execute("SELECT source_receipt FROM jobs WHERE sha=?", (sha,)).fetchone()[0]
        )
        slice_receipt = json.loads(
            db.execute("SELECT slice_receipt FROM jobs WHERE sha=?", (sha,)).fetchone()[0]
        )
        linked = slice_receipt.get("gateway_link", {}).get("state") == "linked"
        state = (
            ("archived_review_required" if manifest.get("warnings") else "ready_to_print")
            if source_receipt.get("gallery") == "models_registered" and linked
            else "archived_pending_gallery"
        )
        update(db, sha, state=state, error=None, next_attempt=0)
    else:
        update(db, sha, state="archived", error=None, next_attempt=0)


def work_one(db, root):
    row = db.execute(
        "SELECT * FROM jobs WHERE state IN ('queued','slicing','delivering','retry') "
        "AND next_attempt<=? ORDER BY created LIMIT 1",
        (time.time(),),
    ).fetchone()
    if not row:
        return False
    try:
        process(db, root, row)
    except Exception as error:  # noqa: BLE001 - persist failures so launchd can continue
        attempts = row["attempts"] + 1
        permanent = isinstance(error, SliceFailure)
        update(
            db,
            row["sha"],
            state="failed" if permanent or attempts >= 5 else "retry",
            attempts=attempts,
            next_attempt=time.time() + min(300, 5 * 2**attempts),
            error=type(error).__name__ + ": " + str(error)[:300],
        )
    return True


def run(root):
    db = database(root)
    with (root / "worker.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        config = json.loads((root / "config.json").read_text())
        if not config.get("downloads_airdrop_only"):
            raise ValueError("Downloads intake must be explicitly enabled")
        # Directory events wake the worker; periodic rescans recover missed events.
        intake = root / "intake"
        intake.mkdir(mode=0o700, exist_ok=True)
        fd = os.open(intake, os.O_RDONLY)
        try:
            kq = select.kqueue()
            event = select.kevent(
                fd,
                filter=select.KQ_FILTER_VNODE,
                flags=select.KQ_EV_ADD | select.KQ_EV_CLEAR,
                fflags=select.KQ_NOTE_WRITE | select.KQ_NOTE_RENAME | select.KQ_NOTE_DELETE,
            )
            kq.control([event], 0, 0)
            while True:
                for packet in intake.iterdir():
                    if packet.name.startswith(".") or not packet.is_dir() or packet.is_symlink():
                        continue
                    files = list(packet.iterdir())
                    if len(files) == 1 and files[0].is_file() and not files[0].is_symlink():
                        try:
                            enqueue(db, root, files[0], "macos_quarantine_sharingd")
                        except (OSError, ValueError) as error:
                            rejected = root / "rejected"
                            rejected.mkdir(mode=0o700, exist_ok=True)
                            (packet / "error.txt").write_text(str(error)[:300])
                            packet.rename(rejected / packet.name)
                        else:
                            shutil.rmtree(packet)
                if work_one(db, root):
                    continue
                kq.control(None, 1, 2)
        finally:
            os.close(fd)


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state", type=Path, default=STATE)
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("run")
    sub.add_parser("status")
    sub.add_parser("check")
    sub.add_parser("work-once")
    sub.add_parser("provision")
    submit = sub.add_parser("submit")
    submit.add_argument("path", type=Path)
    retry = sub.add_parser("retry")
    retry.add_argument("sha")
    reslice = sub.add_parser("reslice")
    reslice.add_argument("sha")
    args = parser.parse_args()
    if args.action == "provision":
        keychain.provision()
        print("Scoped credential available in Keychain")
    elif args.action == "check":
        print(json.dumps(delivery.capabilities(), indent=2))
    elif args.action == "run":
        run(args.state)
    else:
        db = database(args.state)
        if args.action == "work-once":
            print(json.dumps({"worked": work_one(db, args.state)}))
        elif args.action == "submit":
            print(json.dumps({"sha256": enqueue(db, args.state, args.path, "explicit_operator")}))
        elif args.action == "reslice":
            with db:
                row = db.execute("SELECT * FROM jobs WHERE sha=?", (args.sha,)).fetchone()
                if (
                    not row
                    or Path(row["name"]).suffix.lower() not in MESH
                    or row["state"]
                    not in (
                        "failed",
                        "archived_pending_gallery",
                        "archived_review_required",
                        "ready_to_print",
                    )
                ):
                    raise SystemExit("No completed or failed mesh job with that SHA")
                db.execute(
                    "INSERT INTO slice_history VALUES(?,?,?,?,?,?)",
                    (
                        args.sha,
                        time.time(),
                        row["manifest"],
                        row["output"],
                        row["source_receipt"],
                        row["slice_receipt"],
                    ),
                )
                db.execute(
                    "UPDATE jobs SET state='queued',attempts=0,next_attempt=0,error=NULL,"
                    "manifest=NULL,output=NULL,source_receipt=NULL,slice_receipt=NULL WHERE sha=?",
                    (args.sha,),
                )
        elif args.action == "retry":
            with db:
                changed = db.execute(
                    "UPDATE jobs SET state='queued',attempts=0,next_attempt=0,error=NULL,"
                    "source_receipt=CASE WHEN state='archived_pending_gallery' THEN NULL "
                    "ELSE source_receipt END, "
                    "slice_receipt=CASE WHEN state='archived_pending_gallery' THEN NULL "
                    "ELSE slice_receipt END WHERE sha=? AND state IN "
                    "('failed','archived_pending_gallery')",
                    (args.sha,),
                ).rowcount
            if not changed:
                raise SystemExit("No failed job with that SHA")
        else:
            jobs = [
                dict(row)
                for row in db.execute(
                    "SELECT sha,original_name,state,updated,error,manifest,"
                    "source_receipt,slice_receipt "
                    "FROM jobs ORDER BY created DESC LIMIT 50"
                )
            ]
            held = db.execute("SELECT count(*) FROM observations WHERE status='held'").fetchone()[0]
            print(json.dumps({"jobs": jobs, "held_downloads": held}, indent=2))


if __name__ == "__main__":
    main()
