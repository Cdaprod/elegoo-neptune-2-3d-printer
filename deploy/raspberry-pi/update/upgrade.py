#!/usr/bin/env python3
"""Upgrade the existing user supervisor with a private, reversible file snapshot."""
import argparse
import hashlib
import http.client
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time

from supervisor import env_values, private_write

STATE = Path.home() / ".local/state/neptune-update"
BACKUPS = Path.home() / ".local/state/neptune-update-supervisor-backups"
SOURCE = Path(__file__).resolve().parent
FILES = ("supervisor.py", "index.html", "app.js", "style.css")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def restart():
    subprocess.run(["systemctl", "--user", "restart", "neptune-update.service"], check=True)


def verify():
    plan = json.loads((STATE / "plan.json").read_text())
    token = env_values((Path(plan["root"]) / ".env").read_text())["NEPTUNE_OBSERVATORY_TOKEN"]
    for _ in range(15):
        connection = http.client.HTTPConnection("127.0.0.1", 18766, timeout=3)
        try:
            connection.request("GET", "/api/state",
                               headers={"Host": "localhost:18766",
                                        "Cookie": "neptune_observatory_session=" + token})
            response = connection.getresponse()
            result = json.loads(response.read(65536))
            if response.status == 200 and result.get("candidate") == plan["candidate"]:
                return
        except (OSError, ValueError, http.client.HTTPException):
            pass
        finally:
            connection.close()
        time.sleep(1)
    raise RuntimeError("Authenticated supervisor health check failed")


def restore(snapshot):
    if json.loads((STATE / "plan.json").read_text())["status"] == "deploying":
        raise ValueError("Cannot replace the supervisor during deployment")
    snapshot = snapshot.resolve()
    if snapshot.parent != BACKUPS.resolve():
        raise ValueError("Snapshot outside managed backup directory")
    manifest = json.loads((snapshot / "manifest.json").read_text())
    for name in FILES:
        if digest((snapshot / name).read_bytes()) != manifest[name]["previous"]:
            raise ValueError("Backup integrity mismatch: " + name)
        if digest((STATE / name).read_bytes()) not in (
            manifest[name]["previous"], manifest[name]["candidate"]
        ):
            raise ValueError("Installed file changed independently: " + name)
    for name in FILES:
        private_write(STATE / name, (snapshot / name).read_bytes())
    restart()
    verify()


def upgrade():
    plan = json.loads((STATE / "plan.json").read_text())
    if plan["status"] not in ("deployed", "rejected"):
        raise ValueError("Retire or review the active candidate before upgrading")
    old = {name: (STATE / name).read_bytes() for name in FILES}
    new = {name: (SOURCE / name).read_bytes() for name in FILES}
    if old == new:
        verify()
        print("Supervisor already matches")
        return
    BACKUPS.mkdir(parents=True, exist_ok=True, mode=0o700)
    if BACKUPS.stat().st_mode & 0o077:
        raise ValueError("Backup directory must be private")
    snapshot = Path(tempfile.mkdtemp(prefix="upgrade-", dir=BACKUPS))
    manifest = {}
    for name in FILES:
        private_write(snapshot / name, old[name])
        manifest[name] = {"previous": digest(old[name]), "candidate": digest(new[name])}
    private_write(snapshot / "manifest.json", json.dumps(manifest).encode())
    try:
        for name in FILES:
            private_write(STATE / name, new[name])
        restart()
        verify()
    except Exception:
        restore(snapshot)
        raise
    print("Supervisor upgraded; rollback snapshot:", snapshot)


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--rollback", type=Path)
    args = parser.parse_args()
    if args.apply and args.rollback:
        parser.error("Choose either apply or rollback")
    if args.rollback:
        restore(args.rollback)
    elif args.apply:
        upgrade()
    else:
        print("Matching installed files:", [n for n in FILES if (STATE / n).is_file()
              and (STATE / n).read_bytes() == (SOURCE / n).read_bytes()])


if __name__ == "__main__":
    main()
