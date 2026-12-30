#!/usr/bin/env python3
"""Prepare a private OctoPrint volume snapshot and rollback image. Never restart it."""
import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import tarfile
import tempfile


def digest(path):
    with path.open("rb") as f:
        return stream_digest(f)


def stream_digest(source):
    # OctoPrint's image may use a Python version before file_digest.
    result = hashlib.sha256()
    for block in iter(lambda: source.read(1024 * 1024), b""):
        result.update(block)
    return result.hexdigest()


def stream_snapshot(root, output):
    """Run in an isolated helper with the live volume mounted read-only."""
    manifest = {}
    with tempfile.TemporaryDirectory() as temporary, tarfile.open(
        fileobj=output, mode="w|gz"
    ) as archive:
        for directory, dirs, files in os.walk(root, followlinks=False):
            base = Path(directory)
            dirs[:] = sorted(d for d in dirs if d != "logs")
            if any((base / d).is_symlink() for d in dirs):
                raise ValueError("Snapshot contains a directory symlink")
            for name in sorted(files):
                path = base / name
                relative = path.relative_to(root).as_posix()
                if path.is_symlink() or not path.is_file() or relative == "backup-manifest.json":
                    raise ValueError("Snapshot contains an unsupported file")
                if name.endswith(".log") or (
                    name.endswith(("-wal", "-shm")) and Path(str(path)[:-4]).exists()
                ):
                    continue
                before = path.stat()
                with path.open("rb") as f:
                    sqlite = f.read(16) == b"SQLite format 3\0"
                source = path
                if sqlite:
                    source = Path(temporary) / "snapshot.sqlite"
                    with sqlite3.connect(path.as_uri() + "?mode=ro", uri=True) as original:
                        with sqlite3.connect(source) as copy:
                            original.backup(copy)
                            if copy.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                                raise ValueError("SQLite integrity check failed")
                manifest[relative] = digest(source)
                info = archive.gettarinfo(str(source), arcname=relative)
                info.mode = before.st_mode & 0o777
                info.uid, info.gid = before.st_uid, before.st_gid
                with source.open("rb") as f:
                    archive.addfile(info, f)
                if not sqlite:
                    after = path.stat()
                    if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
                        raise ValueError("Volume file changed during snapshot")
        data = json.dumps(manifest, sort_keys=True).encode()
        info = tarfile.TarInfo("backup-manifest.json")
        info.size, info.mode = len(data), 0o600
        archive.addfile(info, io.BytesIO(data))


def docker(*args):
    return subprocess.run(["docker", *args], capture_output=True, check=True).stdout


def verify(path):
    with tarfile.open(path, "r:gz") as archive:
        manifest = json.load(archive.extractfile("backup-manifest.json"))
        if not manifest:
            raise ValueError("Empty snapshot")
        for name, expected in manifest.items():
            with archive.extractfile(name) as f:
                if stream_digest(f) != expected:
                    raise ValueError("Snapshot checksum mismatch")


def rollback_volume_matches(manifest, record, volume, image_id):
    """Accept a restored volume only with the matching guarded rollback receipt."""
    if record.get("volume") == volume:
        return True
    for receipt in manifest.parent.glob("deployment-*/deployment.json"):
        state = json.loads(receipt.read_text())
        if (
            state.get("status") == "rolled_back"
            and state.get("revision") == record.get("revision")
            and state.get("candidate_image") == record.get("candidate_image")
            and state.get("rollback_image") == image_id == record.get("rollback_image")
            and state.get("rollback_volume") == volume
        ):
            return True
    return False


def snapshot_image(running, tag):
    config = running["Config"]
    if config.get("Entrypoint") != ["/init"] or config.get("Cmd") or config.get("User"):
        raise ValueError("Unrecognized OctoPrint image startup configuration")
    workdir = config.get("WorkingDir") or "/"
    if not re.fullmatch(r"/[A-Za-z0-9_./-]*", workdir):
        raise ValueError("Unrecognized working directory")
    # Container environment can contain credentials. Restore only known image
    # defaults; Compose supplies private runtime settings at deployment.
    allowed = {"PATH", "LANG", "PYTHON_VERSION", "PYTHON_SHA256", "octoprint_ref",
               "PIP_USER", "PYTHONUSERBASE", "CAMERA_DEV"}
    changes = ["--change", 'ENTRYPOINT ["/init"]', "--change", "WORKDIR " + workdir]
    for item in config.get("Env", []):
        key, _, value = item.partition("=")
        if key in allowed:
            if not re.fullmatch(r"[A-Za-z0-9_./,:+@%=-]+", value):
                raise ValueError("Unrecognized image default")
            changes.extend(["--change", "ENV " + key + "=" + value])
    export = subprocess.Popen(["docker", "export", running["Id"]], stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE)
    try:
        result = subprocess.run(["docker", "import", *changes, "-", tag], stdin=export.stdout,
                                capture_output=True, timeout=900)
        export.stdout.close()
        export.stderr.read()
        export.wait()
        if result.returncode or export.returncode:
            raise RuntimeError("Unpaused filesystem export or import failed")
    finally:
        if export.poll() is None:
            export.kill()
            export.wait()


def prepare(revision, reuse_rollback_image=None, reuse_rollback_tag=None):
    if not re.fullmatch(r"[0-9a-f]{40}", revision):
        raise ValueError("Full candidate revision required")
    if reuse_rollback_tag and (
        not reuse_rollback_image
        or not re.fullmatch(r"neptune-octoprint:rollback-[0-9a-f]{12}", reuse_rollback_tag)
    ):
        raise ValueError("A valid rollback tag and image ID are required together")
    candidate = "neptune-octoprint:candidate-" + revision[:7]
    image = json.loads(docker("image", "inspect", candidate))[0]
    if (image["Config"].get("Labels") or {}).get("org.opencontainers.image.revision") != revision:
        raise ValueError("Candidate revision mismatch")
    running = json.loads(docker("inspect", "neptune-octoprint"))[0]
    mounts = [m for m in running["Mounts"] if m["Destination"] == "/octoprint"]
    if len(mounts) != 1 or mounts[0]["Type"] != "volume":
        raise ValueError("Expected one named OctoPrint data volume")
    volume = mounts[0]["Name"]
    rollback = reuse_rollback_tag or "neptune-octoprint:rollback-" + revision[:12]
    tagged = subprocess.run(["docker", "image", "inspect", rollback],
                            capture_output=True).returncode == 0
    if tagged and not reuse_rollback_image:
        raise ValueError("Rollback tag already exists; supply its verified image ID to reuse it")
    present = subprocess.run(["docker", "image", "inspect", running["Image"]],
                             capture_output=True).returncode == 0
    if reuse_rollback_image:
        if not re.fullmatch(r"sha256:[0-9a-f]{64}", reuse_rollback_image):
            raise ValueError("Full rollback image ID required")
        if json.loads(docker("image", "inspect", rollback))[0]["Id"] != reuse_rollback_image:
            raise ValueError("Rollback image does not match the approved snapshot")
        if reuse_rollback_tag:
            backups = Path.home() / ".local/state/neptune-octoprint/backups"
            for manifest in backups.glob("*/manifest.json"):
                prior = json.loads(manifest.read_text())
                if (
                    prior.get("rollback_tag") == rollback
                    and prior.get("rollback_image") == reuse_rollback_image
                    and prior.get("original_image") == running["Image"]
                    and rollback_volume_matches(manifest, prior, volume, running["Image"])
                ):
                    archive = manifest.parent / "octoprint.tar.gz"
                    if digest(archive) != prior["backup_sha256"]:
                        raise ValueError("Original rollback snapshot checksum mismatch")
                    verify(archive)
                    break
            else:
                raise ValueError("No matching verified rollback provenance")
        rollback_source = "verified existing rollback snapshot"
    elif present:
        docker("image", "tag", running["Image"], rollback)
        rollback_source = "original image"
    else:
        # Export excludes mounted volumes and does not pause the controller.
        snapshot_image(running, rollback)
        rollback_source = "unpaused filesystem export with sanitized image defaults"
    base = Path.home() / ".local/state/neptune-octoprint/backups"
    base.mkdir(parents=True, exist_ok=True, mode=0o700)
    if base.stat().st_mode & 0o077:
        raise ValueError("Backup directory must be private")
    folder = Path(tempfile.mkdtemp(prefix=revision[:12] + "-", dir=base))
    backup = folder / "octoprint.tar.gz"
    with backup.open("xb") as out:
        subprocess.run(
            ["docker", "run", "--rm", "-i", "--network", "none", "--read-only",
             "--tmpfs", "/tmp:rw,size=512m", "-v", volume + ":/source:ro",
             "--entrypoint", "python", image["Id"], "-", "--stream", "/source"],
            input=Path(__file__).read_bytes(), stdout=out, stderr=subprocess.PIPE, check=True
        )
    verify(backup)
    record = {"revision": revision, "candidate_image": image["Id"],
              "rollback_image": json.loads(docker("image", "inspect", rollback))[0]["Id"],
              "original_image": running["Image"], "rollback_source": rollback_source,
              "rollback_tag": rollback,
              "volume": volume, "backup_sha256": digest(backup)}
    (folder / "manifest.json").write_text(json.dumps(record, indent=2))
    print("OctoPrint backup verified; no activation performed:", folder)


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stream", type=Path)
    parser.add_argument("--prepare")
    parser.add_argument("--reuse-rollback-image")
    parser.add_argument("--reuse-rollback-tag")
    args = parser.parse_args()
    if args.stream:
        stream_snapshot(args.stream.resolve(), sys.stdout.buffer)
    elif args.prepare:
        prepare(args.prepare, args.reuse_rollback_image, args.reuse_rollback_tag)
    else:
        parser.error("Specify --prepare with the candidate revision")
