#!/usr/bin/env python3
"""Manage only the two user-scoped LilBitDrop units; never edit Caddy or secrets."""
import argparse
import hashlib
import http.client
import json
import os
from pathlib import Path
import shutil
import subprocess
import time

HERE = Path(__file__).resolve().parent
HOME = Path.home()
UNITS = ("lilbitdrop-receiver.service", "lilbitdrop-ios-share.service")
UNIT_DIR = HOME / ".config/systemd/user"
BACKUPS = HOME / ".local/state/neptune-lilbitdrop/backups"


def systemctl(*args, check=True):
    return subprocess.run(["systemctl", "--user", *args], capture_output=True,
                          text=True, check=check)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def render(repo):
    # These values are systemd syntax, not shell syntax. Reject ambiguous paths.
    if any(c in str(p) for p in (repo, HOME) for c in '\n\r\t %\\"'):
        raise ValueError("Repository and home paths must not contain systemd special characters")
    return {name: (HERE / (name + ".in")).read_text().replace("@REPO@", str(repo))
            .replace("@HOME@", str(HOME)).encode() for name in UNITS}


def private_token(path):
    st = path.lstat()
    if not path.is_file() or path.is_symlink() or st.st_uid != os.getuid() or st.st_mode & 0o077:
        raise ValueError("Credential must be a private, owned regular file: " + path.name)
    value = path.read_text().strip()
    if len(value) < 32:
        raise ValueError("Credential is too short: " + path.name)
    return value


def preflight(repo):
    for file in ("receiver.py", "ios_share.py", "ingestion_client.py"):
        if not (repo / "integrations/lilbitdrop" / file).is_file():
            raise ValueError("Missing integration file: " + file)
    config = HOME / ".config/lilbitdrop"
    receiver = private_token(config / "receiver-token")
    ingestion = private_token(config / "ingestion-token")
    if receiver == ingestion:
        raise ValueError("Receiver and ingestion credentials must differ")
    if not (HOME / ".local/share/neptune/incoming").is_dir():
        raise ValueError("Existing incoming directory is required")


def write_unit(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    with temp.open("xb") as f:
        f.write(content)
    temp.chmod(0o644)
    temp.replace(path)


def health():
    token = private_token(HOME / ".config/lilbitdrop/receiver-token")
    c = http.client.HTTPConnection("127.0.0.1", 8091, timeout=3)
    try:
        c.request("GET", "/health", headers={"Authorization": "Bearer " + token})
        r = c.getresponse()
        data = json.loads(r.read(8192))
        if r.status != 200 or data.get("handoff") != "api" or data.get("printing") is not False:
            raise ValueError("Receiver is not in archive-only API mode")
    finally:
        c.close()
    # An unauthenticated request must be rejected before reading any body.
    c = http.client.HTTPConnection("127.0.0.1", 8092, timeout=3)
    try:
        c.request("POST", "/share", body=b"", headers={"Content-Length": "0"})
        r = c.getresponse()
        r.read(8192)
        if r.status != 401:
            raise ValueError("Share bridge did not reject unauthenticated access")
    finally:
        c.close()


def restore(snapshot):
    snapshot = snapshot.resolve()
    if snapshot.parent != BACKUPS.resolve():
        raise ValueError("Snapshot must be inside the managed backup directory")
    manifest = json.loads((snapshot / "manifest.json").read_text())
    for name in UNITS:
        record = manifest[name]
        current = UNIT_DIR / name
        current_sha = sha(current.read_bytes()) if current.exists() else None
        if current_sha not in (record["installed_sha"], record["previous_sha"]):
            raise ValueError("Unit changed after installation; inspect before rollback: " + name)
        if record["existed"] and sha((snapshot / name).read_bytes()) != record["previous_sha"]:
            raise ValueError("Backup integrity check failed")
    for name in reversed(UNITS):
        systemctl("stop", name, check=False)
    for name in UNITS:
        record = manifest[name]
        target = UNIT_DIR / name
        if record["existed"]:
            write_unit(target, (snapshot / name).read_bytes())
        else:
            target.unlink(missing_ok=True)
        systemctl("disable", name, check=False)
    systemctl("daemon-reload")
    for name in UNITS:
        record = manifest[name]
        if record["enabled"]:
            systemctl("enable", name)
        if record["active"]:
            systemctl("start", name)


def install(repo, units):
    preflight(repo)
    if all((UNIT_DIR / n).is_file() and (UNIT_DIR / n).read_bytes() == units[n] for n in UNITS):
        health()
        print("Units already match; archive-only health verified")
        return
    BACKUPS.mkdir(parents=True, exist_ok=True, mode=0o700)
    if BACKUPS.stat().st_mode & 0o077:
        raise ValueError("Backup directory must be private")
    snapshot = BACKUPS / time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    snapshot.mkdir(mode=0o700)
    manifest = {}
    for name in UNITS:
        path = UNIT_DIR / name
        if path.is_symlink():
            raise ValueError("Refusing to replace a symlink unit")
        old = path.read_bytes() if path.exists() else None
        if old is not None:
            (snapshot / name).write_bytes(old)
        manifest[name] = {"existed": old is not None, "previous_sha": sha(old) if old is not None else None,
                          "installed_sha": sha(units[name]),
                          "active": systemctl("is-active", "--quiet", name, check=False).returncode == 0,
                          "enabled": systemctl("is-enabled", "--quiet", name, check=False).returncode == 0}
    (snapshot / "manifest.json").write_text(json.dumps(manifest, indent=2))
    try:
        for name in UNITS:
            write_unit(UNIT_DIR / name, units[name])
        systemctl("daemon-reload")
        systemctl("enable", *UNITS)
        systemctl("restart", *UNITS)
        for _ in range(15):
            try:
                health()
                print("Archive-only services verified; rollback snapshot:", snapshot)
                return
            except (OSError, ValueError, http.client.HTTPException):
                time.sleep(1)
        raise RuntimeError("Service health verification failed")
    except Exception:
        restore(snapshot)
        raise


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=HOME / "elegoo-neptune-2-3d-printer")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--check", action="store_true")
    group.add_argument("--apply", action="store_true")
    group.add_argument("--rollback", type=Path)
    args = parser.parse_args()
    repo = args.repo.resolve()
    if args.rollback:
        restore(args.rollback)
        return
    units = render(repo)
    preflight(repo)
    if args.apply:
        install(repo, units)
    else:
        health()
        for name in UNITS:
            target = UNIT_DIR / name
            print(name, "matches" if target.is_file() and target.read_bytes() == units[name]
                  else "differs or absent")
        print("Archive-only loopback health verified")


if __name__ == "__main__":
    main()
