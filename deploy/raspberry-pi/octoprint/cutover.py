#!/usr/bin/env python3
"""Guarded OctoPrint-only cutover while USB is absent. Requires explicit --apply."""

import argparse
import fcntl
import hashlib
import json
import os
import subprocess
import tempfile
import time
import uuid
from pathlib import Path

from prepare import digest, verify

# Proposed brush commissioning candidate. Applying still requires separate
# authorization, matching offline qualification, and the disconnected USB guard.
REVISION = "69305eede4a8f051c5494afb36193697ac03fdb0"
CONTAINER = "neptune-octoprint"
REQUIRED = {
    "neptune_terminal",
    "neptune_sd_read",
    "neptune_layer_inspection",
    "filamentmanager",
    "serial_connector",
    "remote_connection",
}

# Runs inside Observatory. Only GET requests; never return credentials or job details.
OBSERVATORY_CHECK = """
import json, os, urllib.request
base = os.environ['OCTOPRINT_BASE_URL'].rstrip('/')
headers = {'X-Api-Key': os.environ['OCTOPRINT_API_KEY']}
def get(url, key):
    with urllib.request.urlopen(urllib.request.Request(url, headers={'X-Api-Key': key}),
                                timeout=12) as r:
        return json.load(r)
connection = get(base + '/api/connection', headers['X-Api-Key'])['current']['state']
job = get(base + '/api/job', headers['X-Api-Key'])['state']
plugins = get(base + '/plugin/pluginmanager/plugins', headers['X-Api-Key'])['plugins']
enabled = sorted(p['key'] for p in plugins if p.get('enabled') and not p.get('incompatible'))
url = 'http://127.0.0.1:8000/api/version'
upload = get(url, os.environ['NEPTUNE_INGESTION_TOKEN'])['capabilities']
direct = get(url, os.environ['NEPTUNE_ORCA_PRINT_TOKEN'])['capabilities']
print(json.dumps({'connection': connection, 'job': job, 'enabled': enabled,
                  'orca_upload_only': upload.get('upload') is True and not upload.get('print'),
                  'orca_direct': direct.get('print') == 'authorized_execution'}))
"""

CONFIG_CHECK = """
import json, yaml
with open('/octoprint/octoprint/config.yaml') as f:
    c = yaml.safe_load(f)
pc = c.get('printerConnection') or {}
print(json.dumps({'autoconnect_off': pc.get('autoconnect') is False,
 'usb_selected': ((pc.get('preferred') or {}).get('parameters') or {}).get('port')
                 == '/dev/ttyUSB-printer',
 'serial_log': ((c.get('plugins') or {}).get('serial_connector') or {}).get('log') is True}))
"""


def run(*args, timeout=60, **kwargs):
    # Docker/Compose output may contain secrets. Never include it in errors or receipts.
    result = subprocess.run(args, capture_output=True, timeout=timeout, **kwargs)
    if result.returncode:
        raise RuntimeError("Command failed: " + " ".join(args[:3]))
    return result.stdout


def inspect(name):
    return json.loads(run("docker", "inspect", name))[0]


def image(name):
    return json.loads(run("docker", "image", "inspect", name))[0]


def read_observatory():
    return json.loads(
        run("docker", "exec", "neptune-observatory", "python3", "-c", OBSERVATORY_CHECK, timeout=45)
    )


def disconnected(status):
    # Fail closed for unknown, printing, paused, or still-connected states.
    offline = {"offline", "offline after error", "closed", "error", "disconnected"}
    return all(str(status.get(k, "")).strip().lower() in offline for k in ("connection", "job"))


def overlay(tag, rollback_volume=None):
    text = (
        "services:\n  octoprint:\n    image: "
        + tag
        + "\n    pull_policy: never\n    devices: !reset []\n"
        "    environment:\n      OCTOPRINT_TRANSPORT: usb\n"
        '      S6_KEEP_ENV: "1"\n'
        '      OCTOPRINT_MKS_AUTO_CONNECT: "false"\n'
        '      OCTOPRINT_USB_AUTO_CONNECT: "false"\n'
        '      OCTOPRINT_SERIAL_LOG_ENABLED: "true"\n'
    )
    if rollback_volume:
        text += (
            "    volumes:\n      - octoprint-rollback:/octoprint\n"
            "volumes:\n  octoprint-rollback:\n    external: true\n"
            "    name: " + rollback_volume + "\n"
        )
    return text


def private_write(path, text):
    fd, tmp = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "w") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def compose_args(project, root, files, extra=None):
    args = [
        "docker",
        "compose",
        "--project-name",
        project,
        "--project-directory",
        str(root),
        "--env-file",
        str(root / ".env"),
    ]
    for f in [*files, *([str(extra)] if extra else [])]:
        args.extend(["-f", f])
    return args


def base_files(files, live, volume):
    """Remove only a verified overlay from our previous rollback."""
    result = []
    for f in files:
        path = Path(f).resolve()
        if path.name == "rollback.yaml" and path.parent.name.startswith("deployment-"):
            base = (Path.home() / ".local/state/neptune-octoprint/backups").resolve()
            if not path.is_relative_to(base):
                raise ValueError("Unexpected rollback overlay location")
            receipt = json.loads((path.parent / "deployment.json").read_text())
            if (
                receipt.get("status") != "rolled_back"
                or receipt.get("rollback_image") != live["Image"]
                or receipt.get("rollback_volume") != volume
            ):
                raise ValueError("Previous rollback provenance does not match")
        else:
            result.append(f)
    return result


def usb_absent(project, root, files):
    config = json.loads(run(*compose_args(project, root, files), "config", "--format", "json"))
    devices = config["services"]["octoprint"].get("devices") or []
    return (
        len(devices) == 1
        and devices[0]["target"] == "/dev/ttyUSB-printer"
        and not Path(devices[0]["source"]).exists()
    )


def rendered_service(args, expected_image, volume):
    config = json.loads(run(*args, "config", "--format", "json"))
    service = config["services"]["octoprint"]
    mounts = [v for v in service["volumes"] if v["target"] == "/octoprint"]
    if (
        service["image"] != expected_image
        or service.get("devices")
        or len(mounts) != 1
        or config["volumes"][mounts[0]["source"]]["name"] != volume
        or service["environment"].get("OCTOPRINT_TRANSPORT") != "usb"
        or service["environment"].get("S6_KEEP_ENV") != "1"
        or service["environment"].get("OCTOPRINT_MKS_AUTO_CONNECT") != "false"
        or service["environment"].get("OCTOPRINT_USB_AUTO_CONNECT") != "false"
        or service["environment"].get("OCTOPRINT_SERIAL_LOG_ENABLED") != "true"
    ):
        raise ValueError("Rendered Compose service does not match the guarded plan")


def wait_runtime(expected_image, candidate):
    for _ in range(45):
        try:
            c = inspect(CONTAINER)
            obs = inspect("neptune-observatory")
            if (
                c["Image"] == expected_image
                and c["State"]["Running"]
                and not c["HostConfig"].get("Devices")
                and obs["State"].get("Health", {}).get("Status") == "healthy"
            ):
                status = read_observatory()
                config = json.loads(run("docker", "exec", CONTAINER, "python3", "-c", CONFIG_CHECK))
                good_config = config.get("autoconnect_off") and config.get("serial_log")
                if (
                    disconnected(status)
                    and good_config
                    and status["orca_upload_only"]
                    and status["orca_direct"]
                    and (
                        not candidate
                        or (config.get("usb_selected") and REQUIRED <= set(status["enabled"]))
                    )
                ):
                    return {
                        "offline": True,
                        "observatory_healthy": True,
                        "serial_log": True,
                        "autoconnect_disabled": True,
                        "orca_scopes_verified": True,
                        "required_plugins_verified": candidate,
                    }
        except (RuntimeError, ValueError, KeyError, subprocess.TimeoutExpired):
            pass
        time.sleep(2)
    raise RuntimeError("Runtime qualification timed out")


def stage_usb(snapshot, revision):
    """Render a future USB mapping without recreating or connecting OctoPrint."""
    if revision != REVISION:
        raise ValueError("Unexpected candidate revision")
    live = inspect(CONTAINER)
    labels = live["Config"]["Labels"]
    files = labels["com.docker.compose.project.config_files"].split(",")
    overlay_file = Path(files[-1]).resolve()
    snapshot = snapshot.resolve()
    if (
        overlay_file.name != "candidate.yaml"
        or overlay_file.parent.parent != snapshot
        or not overlay_file.parent.name.startswith("deployment-")
    ):
        raise ValueError("Running service is not the expected deployment")
    receipt = json.loads((overlay_file.parent / "deployment.json").read_text())
    if (
        receipt.get("status") != "deployed"
        or receipt.get("revision") != revision
        or receipt.get("candidate_image") != live["Image"]
        or live["HostConfig"].get("Devices")
        or not disconnected(read_observatory())
    ):
        raise ValueError("Running deployment is not safely disconnected")
    project = labels["com.docker.compose.project"]
    root = Path(labels["com.docker.compose.project.working_dir"]).resolve()
    base = json.loads(run(*compose_args(project, root, files[:-1]), "config", "--format", "json"))
    devices = base["services"]["octoprint"].get("devices") or []
    if len(devices) != 1 or devices[0]["target"] != "/dev/ttyUSB-printer":
        raise ValueError("Unexpected configured USB mapping")
    source = devices[0]["source"]
    if not source.startswith("/dev/") or any(c in source for c in (":", "$", "\n")):
        raise ValueError("Unexpected USB device path")
    staged = overlay_file.parent / "usb-ready.yaml"
    private_write(
        staged,
        "services:\n  octoprint:\n    devices:\n      - "
        + json.dumps(source + ":/dev/ttyUSB-printer")
        + "\n",
    )
    rendered = json.loads(
        run(*compose_args(project, root, files, staged), "config", "--format", "json")
    )["services"]["octoprint"]
    mapped = rendered.get("devices") or []
    if (
        len(mapped) != 1
        or mapped[0]["source"] != source
        or mapped[0]["target"] != "/dev/ttyUSB-printer"
        or image(rendered["image"])["Id"] != live["Image"]
        or rendered["environment"].get("OCTOPRINT_MKS_AUTO_CONNECT") != "false"
        or rendered["environment"].get("S6_KEEP_ENV") != "1"
    ):
        raise ValueError("Staged USB mapping failed validation")
    print("USB mapping staged and rendered; no service recreated or connected")


def cutover(snapshot, revision):
    if revision != REVISION:
        raise ValueError("This maintenance authorization is bound to the qualified revision")
    snapshot = snapshot.resolve()
    record = json.loads((snapshot / "manifest.json").read_text())
    backup = snapshot / "octoprint.tar.gz"
    if record["revision"] != revision or digest(backup) != record["backup_sha256"]:
        raise ValueError("Snapshot identity or checksum mismatch")
    verify(backup)
    reports = list(snapshot.glob("cutover-*/preflight.json"))
    if not any(
        (p := json.loads(f.read_text())).get("revision") == revision
        and p.get("candidate_image") == record["candidate_image"]
        and p.get("rollback_image") == record["rollback_image"]
        and p.get("backup_sha256") == record["backup_sha256"]
        and all(p.get("checks", {}).values())
        and p.get("checks")
        for f in reports
    ):
        raise ValueError("Matching offline qualification is required")
    live = inspect(CONTAINER)
    devices = live["HostConfig"].get("Devices") or []
    if (
        live["Image"] != record["original_image"]
        or not live["State"]["Running"]
        or len(devices) > 1
        or any(Path(d["PathOnHost"]).exists() for d in devices)
        or not disconnected(read_observatory())
    ):
        raise ValueError("Printer must be offline and its host USB device absent")
    if not any(
        m.get("Name") == record["volume"] and m["Destination"] == "/octoprint"
        for m in live["Mounts"]
    ):
        raise ValueError("Live volume changed")
    tag = "neptune-octoprint:candidate-" + revision[:7]
    candidate = image(tag)
    rollback_tag = record["rollback_tag"]
    if (
        candidate["Id"] != record["candidate_image"]
        or (candidate["Config"].get("Labels") or {}).get("org.opencontainers.image.revision")
        != revision
        or image(rollback_tag)["Id"] != record["rollback_image"]
    ):
        raise ValueError("Candidate or rollback image changed")
    labels = live["Config"]["Labels"]
    if labels["com.docker.compose.service"] != "octoprint":
        raise ValueError("Unexpected Compose service")
    project = labels["com.docker.compose.project"]
    root = Path(labels["com.docker.compose.project.working_dir"]).resolve()
    files = labels["com.docker.compose.project.config_files"].split(",")
    if not (root / ".env").is_file() or not all(Path(f).is_file() for f in files):
        raise ValueError("Compose configuration missing")
    files = base_files(files, live, record["volume"])
    if not usb_absent(project, root, files):
        raise ValueError("Configured USB device is present or mapping is unexpected")
    env_hash = hashlib.sha256((root / ".env").read_bytes()).digest()
    file_hashes = [digest(Path(f)) for f in files]
    folder = Path(tempfile.mkdtemp(prefix="deployment-", dir=snapshot))
    rollback_volume = "neptune-octoprint-rollback-" + uuid.uuid4().hex
    candidate_file = folder / "candidate.yaml"
    rollback_file = folder / "rollback.yaml"
    private_write(candidate_file, overlay(tag, record["volume"]))
    private_write(rollback_file, overlay(rollback_tag, rollback_volume))
    candidate_args = compose_args(project, root, files, candidate_file)
    rollback_args = compose_args(project, root, files, rollback_file)
    rendered_service(candidate_args, tag, record["volume"])
    run("docker", "volume", "create", rollback_volume)
    # Restore into a new volume, preserving the original and any failed candidate data.
    with backup.open("rb") as stream:
        run(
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
    rendered_service(rollback_args, rollback_tag, rollback_volume)
    state = {
        "revision": revision,
        "candidate_image": candidate["Id"],
        "rollback_image": record["rollback_image"],
        "rollback_volume": rollback_volume,
        "status": "prepared",
    }
    receipt = folder / "deployment.json"

    def save(status, **fields):
        state.update(status=status, **fields)
        private_write(receipt, json.dumps(state, indent=2))

    save("prepared")
    # Recheck immediately before the only production mutation.
    current = inspect(CONTAINER)
    if (
        current["Id"] != live["Id"]
        or any(Path(d["PathOnHost"]).exists() for d in devices)
        or not usb_absent(project, root, files)
        or not disconnected(read_observatory())
        or hashlib.sha256((root / ".env").read_bytes()).digest() != env_hash
        or [digest(Path(f)) for f in files] != file_hashes
        or image(tag)["Id"] != candidate["Id"]
        or image(rollback_tag)["Id"] != record["rollback_image"]
    ):
        raise ValueError("Preflight changed before cutover")
    save("deploying")
    try:
        run(
            *candidate_args,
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
        checks = wait_runtime(candidate["Id"], True)
        save("deployed", checks=checks)
    except Exception:
        save("deployment_failed")
        try:
            existing = subprocess.run(["docker", "inspect", CONTAINER], capture_output=True)
            if existing.returncode == 0:
                existing = json.loads(existing.stdout)[0]
                if existing["Id"] == live["Id"]:
                    save("original_retained")
                    raise RuntimeError("Original container retained")
                if existing["Image"] != candidate["Id"]:
                    raise RuntimeError("Unexpected container image")
            if image(rollback_tag)["Id"] != record["rollback_image"]:
                raise RuntimeError("Rollback image changed")
            run(
                *rollback_args,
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
            checks = wait_runtime(record["rollback_image"], False)
            save("rolled_back", checks=checks)
        except Exception:
            if state["status"] != "original_retained":
                save("rollback_requires_review")
        raise RuntimeError("Cutover failed; inspect deployment receipt") from None
    print("OctoPrint cutover verified; receipt:", receipt)


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", type=Path, required=True)
    parser.add_argument("--revision", required=True)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--apply", action="store_true")
    mode.add_argument("--stage-usb", action="store_true")
    args = parser.parse_args()
    lock = Path.home() / ".local/state/neptune-octoprint/cutover.lock"
    with lock.open("a") as f:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if args.stage_usb:
            stage_usb(args.snapshot, args.revision)
        else:
            cutover(args.snapshot, args.revision)
