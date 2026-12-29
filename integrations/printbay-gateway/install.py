#!/usr/bin/env python3
"""Install the user-scoped LaunchAgent; never changes printer or network services."""

import argparse
import json
import os
import plistlib
import shutil
import subprocess
import time
from pathlib import Path

from gateway import STATE

HERE = Path(__file__).resolve().parent
LABEL = "com.cdaprod.printbay-gateway"
WATCH_LABEL = "com.cdaprod.printbay-intake"
PLIST = Path.home() / "Library/LaunchAgents" / (LABEL + ".plist")
WATCH_PLIST = PLIST.parent / (WATCH_LABEL + ".plist")
FILES = (
    "gateway.py",
    "profiles.py",
    "slicer.py",
    "toolpath.py",
    "precision_geometry.py",
    "delivery.py",
    "keychain.py",
    "support_analysis.py",
)


def worker_source(name):
    if name == "support_analysis.py":
        return HERE.parent / "mks-wifi/src/mks_wifi_bridge/support_analysis.py"
    return HERE / name


def launchctl(*args, check=True):
    return subprocess.run(
        ["/bin/launchctl", *args], capture_output=True, text=True, check=check
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--repair", action="store_true")
    parser.add_argument("--update-worker", action="store_true")
    parser.add_argument("--request-downloads", action="store_true")
    parser.add_argument("--install-process-profiles", action="store_true")
    args = parser.parse_args()
    if args.install_process_profiles:
        from profiles import install_process_profiles

        install_process_profiles()
        print("Print Bay process presets installed without changing existing presets")
        return
    os.umask(0o077)
    domain = "gui/" + str(os.getuid())
    if args.update_worker:
        if not PLIST.exists() or not (STATE / "config.json").exists():
            raise SystemExit("No managed gateway installation to update")
        prior = plistlib.loads(PLIST.read_bytes())
        if prior.get("Label") != LABEL or str(
            STATE / "app/gateway.py"
        ) not in prior.get("ProgramArguments", []):
            raise SystemExit("Existing LaunchAgent is not the managed gateway")
        launchctl("bootout", domain + "/" + LABEL, check=False)
        app = STATE / "app"
        previous = {
            name: (app / name).read_bytes() if (app / name).exists() else None
            for name in FILES
        }
        try:
            for name in FILES:
                temp = app / (name + ".new")
                temp.write_bytes(worker_source(name).read_bytes())
                temp.replace(app / name)
            launchctl("bootstrap", domain, str(PLIST))
        except Exception:
            for name, data in previous.items():
                if data is None:
                    (app / name).unlink(missing_ok=True)
                else:
                    (app / name).write_bytes(data)
            launchctl("bootstrap", domain, str(PLIST), check=False)
            raise
        print("Updated managed worker; intake helper and job data preserved")
        return
    if args.repair:
        if not PLIST.exists() or not (STATE / "config.json").exists():
            raise SystemExit("No managed gateway installation to repair")
        prior = plistlib.loads(PLIST.read_bytes())
        if prior.get("Label") != LABEL or str(
            STATE / "app/gateway.py"
        ) not in prior.get("ProgramArguments", []):
            raise SystemExit("Existing LaunchAgent is not the managed gateway")
        for label in (LABEL, WATCH_LABEL):
            launchctl("bootout", domain + "/" + label, check=False)
    elif PLIST.exists() or WATCH_PLIST.exists() or STATE.exists():
        raise SystemExit(
            "Gateway state already exists; preserve and review it before installation"
        )
    STATE.mkdir(mode=0o700, parents=True, exist_ok=True)
    app = STATE / "app"
    app.mkdir(mode=0o700, exist_ok=True)
    for name in FILES:
        shutil.copyfile(worker_source(name), app / name)
    shared = HERE.parent / "lilbitdrop/ingestion_client.py"
    shutil.copyfile(shared, app / "ingestion_client.py")
    if not (STATE / "config.json").exists():
        (STATE / "config.json").write_text(
            json.dumps({"downloads_airdrop_only": True, "intake_since": time.time()})
        )
    bundle = STATE / "Print Bay Intake.app"
    if bundle.exists():
        raise SystemExit("Intake application already exists; review before replacing")
    contents = bundle / "Contents"
    executable = contents / "MacOS/PrintBayIntake"
    executable.parent.mkdir(parents=True)
    (contents / "Info.plist").write_bytes(
        plistlib.dumps(
            {
                "CFBundleIdentifier": WATCH_LABEL,
                "CFBundleName": "Print Bay Intake",
                "CFBundleDisplayName": "Print Bay Intake",
                "CFBundleExecutable": executable.name,
                "CFBundlePackageType": "APPL",
                "CFBundleVersion": "1",
                "NSDownloadsFolderUsageDescription": "Detect AirDrop files for Print Bay.",
            }
        )
    )
    subprocess.run(
        ["/usr/bin/swiftc", "-O", str(HERE / "watcher.swift"), "-o", str(executable)],
        check=True,
    )
    subprocess.run(
        [
            "/usr/bin/codesign",
            "--force",
            "--sign",
            "-",
            "--identifier",
            WATCH_LABEL,
            str(bundle),
        ],
        check=True,
        capture_output=True,
    )
    PLIST.parent.mkdir(parents=True, exist_ok=True)
    config = {
        "Label": LABEL,
        "ProgramArguments": [
            "/usr/bin/python3",
            "-B",
            str(app / "gateway.py"),
            "--state",
            str(STATE),
            "run",
        ],
        "RunAtLoad": True,
        "KeepAlive": True,
        "ThrottleInterval": 30,
        "StandardOutPath": str(STATE / "worker.log"),
        "StandardErrorPath": str(STATE / "worker.log"),
    }
    watch_config = {
        "Label": WATCH_LABEL,
        "ProgramArguments": [str(executable), "--watch"],
        "RunAtLoad": True,
        "KeepAlive": True,
        "ThrottleInterval": 30,
        "StandardOutPath": str(STATE / "intake.log"),
        "StandardErrorPath": str(STATE / "intake.log"),
    }
    for path, value in ((PLIST, config), (WATCH_PLIST, watch_config)):
        if path.exists():
            if (
                not args.repair
                or plistlib.loads(path.read_bytes()).get("Label") != value["Label"]
            ):
                raise SystemExit("Unexpected LaunchAgent at " + str(path))
            path.write_bytes(plistlib.dumps(value))
        else:
            with path.open("xb") as out:
                plistlib.dump(value, out)
    try:
        launchctl("bootstrap", domain, str(PLIST))
        launchctl("bootstrap", domain, str(WATCH_PLIST))
    except subprocess.CalledProcessError as error:
        raise SystemExit(
            "LaunchAgent failed to bootstrap; state retained for inspection"
        ) from error
    print("Installed user LaunchAgent " + LABEL)
    if args.request_downloads:
        subprocess.run(["/usr/bin/open", "-n", str(bundle)], check=True)


if __name__ == "__main__":
    main()
