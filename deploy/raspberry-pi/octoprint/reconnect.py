#!/usr/bin/env python3
"""Guarded USB mapping and one authorized serial connection. Never starts a print."""

import argparse
import fcntl
import hashlib
import json
import os
import re
import stat
import subprocess
import tempfile
import time
import uuid
from pathlib import Path

import cutover as c
from prepare import digest, verify

CONNECT = """
import json, os, urllib.request
base = os.environ['OCTOPRINT_BASE_URL'].rstrip('/')
headers = {'X-Api-Key': os.environ['OCTOPRINT_API_KEY'], 'Content-Type': 'application/json'}
body = json.dumps({'command': 'connect', 'port': '/dev/ttyUSB-printer',
                   'baudrate': 115200, 'save': False}).encode()
with urllib.request.urlopen(urllib.request.Request(base + '/api/connection', data=body,
                           headers=headers, method='POST'), timeout=20) as r:
    print(r.status)
"""

PRECONNECT = """
import json, os, urllib.request
base = os.environ['OCTOPRINT_BASE_URL'].rstrip('/')
h = {'X-Api-Key': os.environ['OCTOPRINT_API_KEY']}
with urllib.request.urlopen(urllib.request.Request(base + '/api/connection', headers=h),
                            timeout=10) as r:
    data = json.load(r)
options = data.get('options') or {}
print(json.dumps(data['current']['state'] in ('Offline', 'Closed', 'Error')
                 and '/dev/ttyUSB-printer' in (options.get('ports') or [])
                 and 115200 in (options.get('baudrates') or [])))
"""

ENABLE_AUTO = """
import json, os, urllib.request
base = os.environ['OCTOPRINT_BASE_URL'].rstrip('/')
headers = {'X-Api-Key': os.environ['OCTOPRINT_API_KEY'], 'Content-Type': 'application/json'}
body = json.dumps({'printerConnection': {'autoconnect': True}}).encode()
with urllib.request.urlopen(urllib.request.Request(base + '/api/settings', data=body,
                           headers=headers, method='POST'), timeout=20) as r:
    print(r.status)
"""

TELEMETRY = """
import json, math, os, urllib.request
base = os.environ['OCTOPRINT_BASE_URL'].rstrip('/')
key = os.environ['OCTOPRINT_API_KEY']
def get(url, headers):
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=8) as r:
        return json.load(r)
h = {'X-Api-Key': key}
connection = get(base + '/api/connection', h)['current']
job = get(base + '/api/job', h)['state']
if connection['state'] != 'Operational':
    print(json.dumps({'connection': connection['state'], 'job': job, 'qualified': False}))
else:
    p = get(base + '/api/printer', h)
    flags = p.get('state', {}).get('flags', {})
    temps = p.get('temperature', {})
    values = [(temps.get(n) or {}).get('actual') for n in ('tool0', 'bed')]
    valid = all(isinstance(v, (float, int)) and math.isfinite(v) for v in values)
    obs = get('http://127.0.0.1:8000/api/printer/status',
              {'Authorization': 'Bearer ' + os.environ['NEPTUNE_OBSERVATORY_TOKEN']})
    t = obs.get('telemetry') or {}
    ot = [(t.get(n) or {}).get('value') for n in ('nozzle_temperature', 'bed_temperature')]
    synced = (obs.get('connection', {}).get('connected') is True and not obs.get('stale')
              and obs.get('data_age_seconds') is not None and obs['data_age_seconds'] <= 5
              and all(isinstance(v, (float, int)) for v in ot)
              and valid and all(abs(a - b) <= 2 for a, b in zip(values, ot)))
    print(json.dumps({'connection': connection['state'], 'job': job, 'temperatures': values,
                      'observatory_synced': synced, 'observatory_temperatures': ot,
                      'printer_state': p.get('state', {}).get('text'),
                      'qualified': valid and synced and flags.get('operational') is True
                      and flags.get('printing') is False and flags.get('paused') is False
                      and job == 'Operational'
                      and connection.get('port') == '/dev/ttyUSB-printer'}))
"""


def device_info(path):
    path = Path(path)
    s = path.stat()
    if not str(path).startswith("/dev/serial/by-id/") or not stat.S_ISCHR(s.st_mode):
        raise ValueError("Expected a stable serial device")
    props = subprocess.check_output(
        ["udevadm", "info", "--query=property", "--name", str(path)], text=True
    )
    props = dict(line.split("=", 1) for line in props.splitlines() if "=" in line)
    if (props.get("ID_VENDOR_ID"), props.get("ID_MODEL_ID"), props.get("ID_USB_DRIVER")) != (
        "1a86",
        "7523",
        "ch341",
    ) or s.st_mode & 0o600 != 0o600:
        raise ValueError("USB identity or permissions do not match the qualified adapter")
    return (os.major(s.st_rdev), os.minor(s.st_rdev), s.st_uid, s.st_gid, stat.S_IMODE(s.st_mode))


def obs_python(code, timeout=30):
    return c.run("docker", "exec", "neptune-observatory", "python3", "-c", code, timeout=timeout)


def mapped_overlay(tag, volume):
    text = c.overlay(tag, volume).replace("    devices: !reset []\n", "")
    disabled = '      OCTOPRINT_USB_AUTO_CONNECT: "false"\n'
    if text.count(disabled) != 1:
        raise ValueError("Unexpected USB auto-connect guard")
    return text.replace(disabled, "      OCTOPRINT_USB_AUTO_CONNECT: preserve\n")


def matches_cutover(record, live_image, receipt, same_snapshot, revision):
    return (
        same_snapshot
        and live_image == record["candidate_image"] == receipt.get("candidate_image")
        and receipt.get("status") == "deployed"
        and receipt.get("revision") == revision
        and receipt.get("rollback_image") == record["rollback_image"]
    )


def reconnect(snapshot, revision):
    if not re.fullmatch(r"[0-9a-f]{40}", revision):
        raise ValueError("Full candidate revision required")
    snapshot = snapshot.resolve()
    record = json.loads((snapshot / "manifest.json").read_text())
    backup = snapshot / "octoprint.tar.gz"
    if record["revision"] != revision or digest(backup) != record["backup_sha256"]:
        raise ValueError("Snapshot mismatch")
    verify(backup)
    if not any(
        (p := json.loads(f.read_text())).get("revision") == revision
        and p.get("candidate_image") == record["candidate_image"]
        and p.get("rollback_image") == record["rollback_image"]
        and p.get("backup_sha256") == record["backup_sha256"]
        and p.get("checks")
        and all(p["checks"].values())
        for f in snapshot.glob("cutover-*/preflight.json")
    ):
        raise ValueError("Matching offline qualification required")
    live = c.inspect(c.CONTAINER)
    if (
        live["Image"] not in (record["original_image"], record["candidate_image"])
        or live["HostConfig"].get("Devices")
        or not c.disconnected(c.read_observatory())
    ):
        raise ValueError("Expected disconnected, unmapped production service")
    if not any(
        m.get("Name") == record["volume"] and m["Destination"] == "/octoprint"
        for m in live["Mounts"]
    ):
        raise ValueError("Live volume changed")
    cfg = json.loads(c.run("docker", "exec", c.CONTAINER, "python3", "-c", c.CONFIG_CHECK))
    if not cfg.get("autoconnect_off") or not cfg.get("usb_selected"):
        raise ValueError("Auto-connect must be off with USB preferred")
    tag = "neptune-octoprint:candidate-" + revision[:7]
    candidate = c.image(tag)
    if (
        candidate["Id"] != record["candidate_image"]
        or candidate["Config"]["Labels"].get("org.opencontainers.image.revision") != revision
        or c.image(record["rollback_tag"])["Id"] != record["rollback_image"]
    ):
        raise ValueError("Image identity changed")
    labels = live["Config"]["Labels"]
    project = labels["com.docker.compose.project"]
    root = Path(labels["com.docker.compose.project.working_dir"]).resolve()
    files = labels["com.docker.compose.project.config_files"].split(",")
    previous = Path(files[-1]).resolve()
    base = (Path.home() / ".local/state/neptune-octoprint/backups").resolve()
    if previous.name != "candidate.yaml" or not previous.is_relative_to(base):
        raise ValueError("Unexpected deployed overlay")
    prior = json.loads((previous.parent / "deployment.json").read_text())
    if prior.get("status") != "deployed" or prior.get("candidate_image") != live["Image"]:
        raise ValueError("Prior deployment receipt mismatch")
    if live["Image"] != record["original_image"] and not matches_cutover(
        record, live["Image"], prior, previous.parent.parent == snapshot, revision
    ):
        raise ValueError("Live candidate does not match this snapshot's guarded cutover")
    if not (previous.parent / "usb-ready.yaml").is_file():
        raise ValueError("USB staging receipt missing")
    files = files[:-1]
    baseconfig = json.loads(
        c.run(*c.compose_args(project, root, files), "config", "--format", "json")
    )
    devices = baseconfig["services"]["octoprint"].get("devices") or []
    if len(devices) != 1 or devices[0]["target"] != "/dev/ttyUSB-printer":
        raise ValueError("Unexpected Compose USB mapping")
    source = devices[0]["source"]
    identity = device_info(source)
    env_hash = hashlib.sha256((root / ".env").read_bytes()).digest()
    hashes = [digest(Path(f)) for f in files]
    folder = Path(tempfile.mkdtemp(prefix="reconnect-", dir=snapshot))
    mapped, rollback = folder / "mapped.yaml", folder / "rollback.yaml"
    # Retain the existing volume; the original Compose files supply the USB mapping.
    mapped_text = mapped_overlay(tag, record["volume"])
    c.private_write(mapped, mapped_text)
    rollback_volume = "neptune-octoprint-rollback-" + uuid.uuid4().hex
    c.private_write(rollback, c.overlay(record["rollback_tag"], rollback_volume))
    args = c.compose_args(project, root, files, mapped)
    back = c.compose_args(project, root, files, rollback)
    rendered = json.loads(c.run(*args, "config", "--format", "json"))
    service = rendered["services"]["octoprint"]
    mounts = [v for v in service["volumes"] if v["target"] == "/octoprint"]
    if (
        service["image"] != tag
        or service.get("devices") != devices
        or len(mounts) != 1
        or rendered["volumes"][mounts[0]["source"]]["name"] != record["volume"]
        or service["environment"].get("OCTOPRINT_USB_AUTO_CONNECT") != "preserve"
        or service["environment"].get("OCTOPRINT_MKS_AUTO_CONNECT") != "false"
    ):
        raise ValueError("Mapped Compose configuration failed validation")
    c.run("docker", "volume", "create", rollback_volume)
    with backup.open("rb") as stream:
        c.run(
            "docker",
            "run",
            "--rm",
            "-i",
            "--network",
            "none",
            "--read-only",
            "--tmpfs",
            "/tmp",
            "-v",
            rollback_volume + ":/stage",
            "-v",
            str(Path(__file__).with_name("qualify.py").resolve()) + ":/tool.py:ro",
            "--entrypoint",
            "python3",
            candidate["Id"],
            "/tool.py",
            "--restore-rollback",
            stdin=stream,
            timeout=600,
        )
    c.rendered_service(back, record["rollback_tag"], rollback_volume)
    state = {
        "revision": revision,
        "image": candidate["Id"],
        "rollback_volume": rollback_volume,
        "usb": {
            "vendor": "1a86",
            "product": "7523",
            "driver": "ch341",
            "major": identity[0],
            "minor": identity[1],
            "mode": oct(identity[4]),
        },
    }

    def save(status, **fields):
        state.update(status=status, **fields)
        c.private_write(folder / "deployment.json", json.dumps(state, indent=2))

    save("prepared")
    current_cfg = json.loads(c.run("docker", "exec", c.CONTAINER, "python3", "-c", c.CONFIG_CHECK))
    if (
        c.inspect(c.CONTAINER)["Id"] != live["Id"]
        or device_info(source) != identity
        or not all(current_cfg.values())
        or not c.disconnected(c.read_observatory())
        or hashlib.sha256((root / ".env").read_bytes()).digest() != env_hash
        or [digest(Path(f)) for f in files] != hashes
        or c.image(tag)["Id"] != candidate["Id"]
    ):
        raise ValueError("Preflight changed")
    save("mapping")
    try:
        c.run(
            *args,
            "up",
            "-d",
            "--no-deps",
            "--no-build",
            "--pull",
            "never",
            "--force-recreate",
            "octoprint",
            timeout=300,
        )
        for _ in range(60):
            try:
                current = c.inspect(c.CONTAINER)
                dev = current["HostConfig"].get("Devices") or []
                cfg = json.loads(
                    c.run("docker", "exec", c.CONTAINER, "python3", "-c", c.CONFIG_CHECK)
                )
                status = c.read_observatory()
                node = json.loads(
                    c.run(
                        "docker",
                        "exec",
                        c.CONTAINER,
                        "python3",
                        "-c",
                        "import os,stat,json; s=os.stat('/dev/ttyUSB-printer'); "
                        "print(json.dumps([os.major(s.st_rdev),os.minor(s.st_rdev),"
                        "stat.S_ISCHR(s.st_mode),os.access('/dev/ttyUSB-printer',os.R_OK|os.W_OK)]))",
                    )
                )
                if (
                    current["Image"] == candidate["Id"]
                    and current["State"]["Running"]
                    and len(dev) == 1
                    and dev[0]["PathInContainer"] == "/dev/ttyUSB-printer"
                    and os.path.realpath(dev[0]["PathOnHost"]) == os.path.realpath(source)
                    and all(cfg.values())
                    and c.disconnected(status)
                    and c.REQUIRED <= set(status["enabled"])
                    and status["orca_upload_only"]
                    and status["orca_direct"]
                    and node == [identity[0], identity[1], True, True]
                    and c.inspect("neptune-observatory")["State"].get("Health", {}).get("Status")
                    == "healthy"
                ):
                    break
            except (RuntimeError, ValueError, KeyError):
                pass
            time.sleep(2)
        else:
            raise RuntimeError("Mapped service did not qualify")
        if device_info(source) != identity:
            raise ValueError("USB device changed")
        save("mapped_autoconnect_disabled")
    except Exception:
        save("mapping_failed")
        current = subprocess.run(["docker", "inspect", c.CONTAINER], capture_output=True)
        if current.returncode == 0:
            current = json.loads(current.stdout)[0]
            if current["Id"] == live["Id"]:
                save("original_retained")
                raise RuntimeError("Mapping failed; original retained") from None
            if current["Image"] != candidate["Id"]:
                save("rollback_requires_review")
                raise RuntimeError("Unexpected running image") from None
        try:
            c.run(
                *back,
                "up",
                "-d",
                "--no-deps",
                "--no-build",
                "--pull",
                "never",
                "--force-recreate",
                "octoprint",
                timeout=300,
            )
            c.wait_runtime(record["rollback_image"], False)
            save("rolled_back")
        except Exception:
            save("rollback_requires_review")
        raise RuntimeError("Mapping failed; inspect rollback receipt") from None

    # Exactly one connection request. A timeout is ambiguous: poll only, never retry.
    if json.loads(obs_python(PRECONNECT)) is not True:
        save("connection_preconditions_failed")
        raise RuntimeError("OctoPrint did not advertise the configured USB port")
    save("connection_requested")
    try:
        obs_python(CONNECT, timeout=30)
    except (RuntimeError, subprocess.TimeoutExpired):
        pass
    for _ in range(45):
        try:
            telemetry = json.loads(obs_python(TELEMETRY))
            if telemetry.get("qualified"):
                break
        except (RuntimeError, ValueError, subprocess.TimeoutExpired):
            pass
        time.sleep(2)
    else:
        save("connection_unconfirmed")
        raise RuntimeError("Connection unconfirmed; no automatic retry")
    save("connection_qualified", telemetry=telemetry)
    # Settings only; this does not issue a printer command.
    try:
        obs_python(ENABLE_AUTO, timeout=30)
    except (RuntimeError, subprocess.TimeoutExpired):
        save("autoconnect_setting_unconfirmed")
        raise RuntimeError("Auto-connect setting unconfirmed; inspect before retry") from None
    auto = c.run(
        "docker",
        "exec",
        c.CONTAINER,
        "python3",
        "-c",
        "import yaml; c=yaml.safe_load(open('/octoprint/octoprint/config.yaml')); "
        "print((c.get('printerConnection') or {}).get('autoconnect') is True)",
    )
    if auto.strip() != b"True":
        save("autoconnect_setting_unconfirmed")
        raise RuntimeError("Auto-connect persistence not verified")
    scopes = c.read_observatory()
    if not scopes["orca_upload_only"] or not scopes["orca_direct"]:
        save("integration_requires_review")
        raise RuntimeError("Orca scopes changed")
    save(
        "qualified",
        telemetry=telemetry,
        autoconnect_enabled=True,
        orca_scopes_verified=True,
        required_plugins_verified=c.REQUIRED <= set(scopes["enabled"]),
    )
    print("Serial connection and auto-connect preference verified; receipt:", folder)


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", type=Path, required=True)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--apply", action="store_true", required=True)
    parser.add_argument("--connect", action="store_true", required=True)
    parser.add_argument("--restore-auto", action="store_true", required=True)
    args = parser.parse_args()
    with (Path.home() / ".local/state/neptune-octoprint/cutover.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        reconnect(args.snapshot, args.revision)
