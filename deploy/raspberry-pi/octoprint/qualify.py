#!/usr/bin/env python3
"""Qualify a cutover in a disposable, offline clone. Never recreate the live service."""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import uuid
from pathlib import Path, PurePosixPath


def run(*args, **kwargs):
    # Compose and container output can contain private configuration.
    return subprocess.run(args, capture_output=True, check=True, **kwargs).stdout


PROBE_PLUGIN = """
import json
from pathlib import Path
from octoprint.plugin import StartupPlugin
__plugin_pythoncompat__ = ">=3.8,<4"

class CutoverProbe(StartupPlugin):
    def on_after_startup(self):
        enabled = self._plugin_manager.enabled_plugins
        names = ('neptune_terminal', 'neptune_sd_read', 'neptune_layer_inspection',
                 'filamentmanager', 'serial_connector', 'remote_connection')
        Path('/tmp/neptune-cutover-probe.json').write_text(
            json.dumps(all(name in enabled for name in names)))

__plugin_implementation__ = CutoverProbe()
"""


def restore(root, source, *, probe=True):
    """Restore only regular files into a disposable volume; inhibit connection."""
    import yaml  # Provided by the candidate image.

    root = Path(root)
    with tarfile.open(fileobj=source, mode="r|gz") as archive:
        for member in archive:
            name = PurePosixPath(member.name)
            if not member.isfile() or name.is_absolute() or ".." in name.parts:
                raise ValueError("Unsupported snapshot member")
            if member.name == "backup-manifest.json":
                continue
            target = root.joinpath(*name.parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            with archive.extractfile(member) as src, target.open("xb") as dst:
                shutil.copyfileobj(src, dst)
            os.chmod(target, member.mode & 0o777)
            os.chown(target, member.uid, member.gid)
    config = root / "octoprint/config.yaml"
    data = yaml.safe_load(config.read_text())
    if not isinstance(data, dict):
        raise ValueError("Invalid OctoPrint configuration")
    for section in ("printerConnection", "serial"):
        if section == "serial" and section not in data:
            continue
        value = data.setdefault(section, {})
        if not isinstance(value, dict):
            raise ValueError("Invalid connection configuration")
        value["autoconnect"] = False
    config.write_text(yaml.safe_dump(data, sort_keys=False))
    if probe:
        plugins = config.parent / "plugins"
        plugins.mkdir(exist_ok=True)
        # This diagnostic plugin exists only in the disposable clone.
        with (plugins / "neptune_cutover_probe.py").open("x") as stream:
            stream.write(PROBE_PLUGIN)


PROBE = """
import json, pathlib, urllib.request, yaml
base = pathlib.Path('/octoprint/octoprint')
c = yaml.safe_load((base / 'config.yaml').read_text())
probe = pathlib.Path('/tmp/neptune-cutover-probe.json')
with urllib.request.urlopen('http://127.0.0.1/', timeout=3) as response:
    healthy = response.status == 200
print(json.dumps({
    'http': healthy,
    'autoconnect_disabled': c.get('printerConnection', {}).get('autoconnect') is False,
    'usb_selected': ((c.get('printerConnection') or {}).get('preferred') or {})
                      .get('parameters', {}).get('port') == '/dev/ttyUSB-printer',
    'serial_logging': c.get('plugins', {}).get('serial_connector', {}).get('log') is True,
    'probe_ready': probe.exists(),
    'plugin_discovery': probe.exists() and json.loads(probe.read_text()) is True,
    'plugins': all((base / 'plugins' / (n + '.py')).is_file() for n in
                   ('neptune_terminal', 'neptune_sd_read', 'neptune_layer_inspection'))
}))
"""


def qualify(snapshot, revision):
    from prepare import digest, verify

    if not re.fullmatch(r"[0-9a-f]{40}", revision):
        raise ValueError("Full candidate revision required")
    snapshot = snapshot.resolve()
    record = json.loads((snapshot / "manifest.json").read_text())
    backup = snapshot / "octoprint.tar.gz"
    if digest(backup) != record["backup_sha256"]:
        raise ValueError("Snapshot checksum mismatch")
    verify(backup)

    def inspect(*args):
        return json.loads(run("docker", *args))[0]

    live = inspect("inspect", "neptune-octoprint")
    if live["Image"] != record["original_image"] or not live["State"]["Running"]:
        raise ValueError("Live container changed since snapshot")
    if not any(
        m.get("Name") == record["volume"] and m["Destination"] == "/octoprint"
        for m in live["Mounts"]
    ):
        raise ValueError("Live volume changed since snapshot")
    rollback = inspect("image", "inspect", record["rollback_tag"])
    if rollback["Id"] != record["rollback_image"]:
        raise ValueError("Rollback image changed")
    tag = "neptune-octoprint:candidate-" + revision[:7]
    image = inspect("image", "inspect", tag)
    if (image["Config"].get("Labels") or {}).get("org.opencontainers.image.revision") != revision:
        raise ValueError("Candidate revision mismatch")

    labels = live["Config"]["Labels"]
    project = labels["com.docker.compose.project"]
    root = Path(labels["com.docker.compose.project.working_dir"])
    files = labels["com.docker.compose.project.config_files"].split(",")
    if labels["com.docker.compose.service"] != "octoprint" or not all(
        Path(f).is_file() for f in files
    ):
        raise ValueError("Unexpected Compose project")
    # Private overlay is a review artifact only. No compose up is ever called.
    folder = Path(tempfile.mkdtemp(prefix="cutover-", dir=snapshot))
    overlay = folder / "compose.candidate.yaml"
    overlay.write_text(
        "services:\n  octoprint:\n    image: "
        + tag
        + "\n    pull_policy: never\n    environment:\n"
        '      OCTOPRINT_MKS_AUTO_CONNECT: "false"\n'
        '      OCTOPRINT_USB_AUTO_CONNECT: "false"\n'
        '      OCTOPRINT_SERIAL_LOG_ENABLED: "true"\n'
    )
    os.chmod(overlay, 0o600)
    command = ["docker", "compose", "--project-name", project, "--project-directory", str(root)]
    if (root / ".env").is_file():
        command += ["--env-file", str(root / ".env")]
    for f in [*files, str(overlay)]:
        command += ["-f", f]
    rendered = json.loads(run(*command, "config", "--format", "json"))
    service = rendered["services"]["octoprint"]
    if service["image"] != tag or service["environment"].get("OCTOPRINT_TRANSPORT") != "usb":
        raise ValueError("Rendered candidate is not the existing USB service")
    if len(service.get("devices", [])) != len(live["HostConfig"].get("Devices") or []):
        raise ValueError("Unexpected printer device mapping")

    name = "neptune-cutover-" + uuid.uuid4().hex
    volume = name + "-data"
    created = False
    try:
        run("docker", "volume", "create", volume)
        created = True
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
                volume + ":/stage",
                "-v",
                str(Path(__file__).resolve()) + ":/tool.py:ro",
                "--entrypoint",
                "python3",
                image["Id"],
                "/tool.py",
                "--restore",
                stdin=stream,
            )
        run(
            "docker",
            "run",
            "-d",
            "--name",
            name,
            "--network",
            "none",
            "-v",
            volume + ":/octoprint",
            "-e",
            "OCTOPRINT_TRANSPORT=usb",
            "-e",
            "S6_KEEP_ENV=1",
            "-e",
            "OCTOPRINT_USB_AUTO_CONNECT=false",
            "-e",
            "OCTOPRINT_MKS_AUTO_CONNECT=false",
            "-e",
            "OCTOPRINT_SERIAL_LOG_ENABLED=true",
            image["Id"],
        )
        checks = None
        for _ in range(60):
            try:
                checks = json.loads(run("docker", "exec", name, "python3", "-c", PROBE))
                if all(checks.values()):
                    break
                if checks.get("probe_ready") and not checks.get("plugin_discovery"):
                    break
            except (subprocess.CalledProcessError, ValueError):
                pass
            time.sleep(2)
        if not checks or not all(checks.values()):
            raise ValueError("Isolated candidate failed startup checks: " + str(checks))
        logs = subprocess.run(["docker", "logs", name], capture_output=True, check=True)
        if b"Remote Connection: usb transport; selected=True; autoconnect=False" not in (
            logs.stdout + logs.stderr
        ):
            raise ValueError("Connection initializer did not complete")
    finally:
        if created:
            subprocess.run(["docker", "rm", "-f", name], capture_output=True)
            subprocess.run(["docker", "volume", "rm", volume], capture_output=True)
    report = {
        "revision": revision,
        "candidate_image": image["Id"],
        "rollback_image": rollback["Id"],
        "backup_sha256": record["backup_sha256"],
        "checks": checks,
        "live_service_recreated": False,
        "cutover_requires": "Authorized maintenance with printer disconnected",
    }
    (folder / "preflight.json").write_text(json.dumps(report, indent=2))
    os.chmod(folder / "preflight.json", 0o600)
    print("Offline cutover qualification passed:", folder)


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--restore", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--restore-rollback", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--snapshot", type=Path)
    parser.add_argument("--revision")
    args = parser.parse_args()
    if args.restore:
        restore("/stage", sys.stdin.buffer)
    elif args.restore_rollback:
        restore("/stage", sys.stdin.buffer, probe=False)
    elif args.snapshot and args.revision:
        qualify(args.snapshot, args.revision)
    else:
        parser.error("--snapshot and --revision are required")
