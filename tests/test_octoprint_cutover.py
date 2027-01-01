import importlib.util
import io
import os
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).parents[1]


def configure(tmp_path, config, *, modern=True, transport="usb", auto="false", usb_auto="false"):
    path = tmp_path / "config.yaml"
    path.write_text(yaml.safe_dump(config))
    script = (ROOT / "integrations/octoprint/91-configure-mks-remote").read_text()
    code = script.split("<<'PY'\n", 1)[1].rsplit("\nPY", 1)[0]
    code = code.replace(
        'importlib.util.find_spec("octoprint.plugins.serial_connector") is not None',
        repr(modern),
    )
    env = {
        **os.environ,
        "OCTOPRINT_CONFIG_DIR": str(tmp_path),
        "OCTOPRINT_TRANSPORT": transport,
        "OCTOPRINT_MKS_AUTO_CONNECT": auto,
        "OCTOPRINT_USB_AUTO_CONNECT": usb_auto,
        "OCTOPRINT_MKS_WIFI_HOST": "printer.example",
        "OCTOPRINT_MKS_WIFI_PORT": "8080",
    }
    result = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True)
    return result, yaml.safe_load(path.read_text())


def test_modern_usb_disables_actual_autoconnect_and_legacy_migration(tmp_path):
    result, config = configure(
        tmp_path,
        {
            "printerConnection": {
                "autoconnect": True,
                "preferred": {"parameters": {"port": "old"}},
            },
            "serial": {"autoconnect": True, "port": "old"},
            "plugins": {"serial_connector": {"log": True}},
        },
    )
    assert result.returncode == 0
    assert config["printerConnection"]["autoconnect"] is False
    assert config["printerConnection"]["preferred"]["parameters"] == {
        "port": "/dev/ttyUSB-printer",
        "baudrate": 115200,
    }
    assert config["serial"]["autoconnect"] is False
    assert config["plugins"]["serial_connector"]["log"] is True


def test_legacy_and_explicit_wifi_autoconnect(tmp_path):
    result, config = configure(tmp_path, {}, modern=False, transport="wifi", auto="true")
    assert result.returncode == 0
    assert config["serial"]["autoconnect"] is True
    assert config["serial"]["port"] == "REMOTE:socket://printer.example:8080"


def test_refuses_nonserial_connector_or_usb_auto(tmp_path):
    result, _ = configure(tmp_path, {"printerConnection": {"preferred": {"connector": "other"}}})
    assert result.returncode != 0
    result, _ = configure(tmp_path, {}, auto="true")
    assert result.returncode != 0


def test_usb_preserve_never_enables_autoconnect_for_a_different_port(tmp_path):
    config = {
        "printerConnection": {
            "autoconnect": True,
            "preferred": {"parameters": {"port": "/dev/ttyUSB-printer"}},
        }
    }
    result, saved = configure(tmp_path, config, usb_auto="preserve")
    assert result.returncode == 0
    assert saved["printerConnection"]["autoconnect"] is True
    config["printerConnection"]["preferred"]["parameters"]["port"] = "/dev/other"
    result, saved = configure(tmp_path, config, usb_auto="preserve")
    assert result.returncode == 0
    assert saved["printerConnection"]["autoconnect"] is False
    result, saved = configure(tmp_path, config)
    assert result.returncode == 0
    assert saved["printerConnection"]["autoconnect"] is False


def test_restore_blocks_traversal_and_disables_connection(tmp_path):
    spec = importlib.util.spec_from_file_location(
        "cutover", ROOT / "deploy/raspberry-pi/octoprint/qualify.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    def archive(name, data):
        result = io.BytesIO()
        with tarfile.open(fileobj=result, mode="w:gz") as tar:
            info = tarfile.TarInfo(name)
            info.size, info.uid, info.gid = len(data), os.getuid(), os.getgid()
            tar.addfile(info, io.BytesIO(data))
        result.seek(0)
        return result

    with pytest.raises(ValueError, match="Unsupported"):
        module.restore(tmp_path, archive("../outside", b"x"))
    module.restore(
        tmp_path, archive("octoprint/config.yaml", b"printerConnection:\n  autoconnect: true\n")
    )
    config = yaml.safe_load((tmp_path / "octoprint/config.yaml").read_text())
    assert config["printerConnection"]["autoconnect"] is False


def test_filamentmanager_compat_only_removes_unused_import(tmp_path):
    spec = importlib.util.spec_from_file_location(
        "compat", ROOT / "integrations/octoprint/compat_filamentmanager.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    path = tmp_path / "api.py"
    path.write_text("from octoprint.server import admin_permission\nvalue = 1\n")
    assert module.patch(path) is True
    assert path.read_text() == "value = 1\n"
    assert module.patch(path) is False
    path.write_text("from octoprint.server import admin_permission\nadmin_permission.require()\n")
    with pytest.raises(ValueError, match="uses the removed"):
        module.patch(path)
    assert "admin_permission.require()" in path.read_text()


def test_filamentmanager_wheel_updates_dependency_and_record(tmp_path):
    import base64
    import csv
    import hashlib
    import zipfile

    spec = importlib.util.spec_from_file_location(
        "compat", ROOT / "integrations/octoprint/compat_filamentmanager.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    wheel = tmp_path / "OctoPrint_FilamentManager-1.9.1-py3-none-any.whl"
    meta = "plugin.dist-info/METADATA"
    record = "plugin.dist-info/RECORD"
    with zipfile.ZipFile(wheel, "w") as archive:
        archive.writestr(meta, "Requires-Dist: SQLAlchemy<1.2,>=1.1.15\n")
        archive.writestr(record, f"{meta},sha256=old,42\n{record},,\n")
    module.patch_wheel(tmp_path)
    with zipfile.ZipFile(wheel) as archive:
        data = archive.read(meta)
        rows = list(csv.reader(io.StringIO(archive.read(record).decode())))
    digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()
    assert b"SQLAlchemy>=1.4.54,<2" in data
    assert rows[0] == [meta, "sha256=" + digest, str(len(data))]


def test_cutover_requires_offline_and_removes_usb_mapping(monkeypatch):
    directory = ROOT / "deploy/raspberry-pi/octoprint"
    monkeypatch.syspath_prepend(str(directory))
    spec = importlib.util.spec_from_file_location("cutover", directory / "cutover.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.disconnected({"connection": "Offline", "job": "Offline after error"})
    assert not module.disconnected({"connection": "Operational", "job": "Offline"})
    assert not module.disconnected({"connection": "Offline", "job": "Paused"})
    assert not module.disconnected({})
    candidate = module.overlay("candidate")
    rollback = module.overlay("rollback", "private-volume")
    assert "devices: !reset []" in candidate
    assert 'OCTOPRINT_MKS_AUTO_CONNECT: "false"' in candidate
    assert 'OCTOPRINT_USB_AUTO_CONNECT: "false"' in candidate
    assert 'OCTOPRINT_USB_AUTO_CONNECT: "false"' in rollback
    assert "octoprint-rollback:/octoprint" in rollback
    assert "name: private-volume" in rollback
    probe_spec = importlib.util.spec_from_file_location("qualify", directory / "qualify.py")
    probe = importlib.util.module_from_spec(probe_spec)
    probe_spec.loader.exec_module(probe)
    compile(probe.PROBE, "probe", "exec")
    compile(probe.PROBE_PLUGIN, "probe-plugin", "exec")


def test_restored_volume_requires_matching_rollback_receipt(tmp_path):
    import json

    directory = ROOT / "deploy/raspberry-pi/octoprint"
    spec = importlib.util.spec_from_file_location("prepare", directory / "prepare.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    record = {"revision": "rev", "volume": "original", "candidate_image": "new", "rollback_image": "old"}
    manifest = tmp_path / "manifest.json"
    folder = tmp_path / "deployment-test"
    folder.mkdir()
    receipt = folder / "deployment.json"
    state = {"status": "rolled_back", "revision": "rev", "candidate_image": "new",
             "rollback_image": "old", "rollback_volume": "restored"}
    receipt.write_text(json.dumps(state))
    assert module.rollback_volume_matches(manifest, record, "restored", "old")
    assert not module.rollback_volume_matches(manifest, record, "restored", "other")
    receipt.write_text(json.dumps({**state, "status": "deployment_failed"}))
    assert not module.rollback_volume_matches(manifest, record, "restored", "old")


def test_reconnection_requests_are_scoped_and_compile(monkeypatch):
    directory = ROOT / "deploy/raspberry-pi/octoprint"
    monkeypatch.syspath_prepend(str(directory))
    spec = importlib.util.spec_from_file_location("reconnect", directory / "reconnect.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    for name in ("PRECONNECT", "CONNECT", "ENABLE_AUTO", "TELEMETRY"):
        compile(getattr(module, name), name, "exec")
    assert "'command': 'connect'" in module.CONNECT
    assert "/api/settings" in module.ENABLE_AUTO
    assert "method='POST'" not in module.TELEMETRY
    overlay = module.mapped_overlay("candidate", "volume")
    assert overlay.count("OCTOPRINT_USB_AUTO_CONNECT:") == 1
    assert "OCTOPRINT_USB_AUTO_CONNECT: preserve" in overlay
    assert "devices: !reset" not in overlay
    record = {"candidate_image": "new", "rollback_image": "old"}
    receipt = {"status": "deployed", "revision": "rev", **record}
    assert module.matches_cutover(record, "new", receipt, True, "rev")
    assert not module.matches_cutover(record, "new", receipt, False, "rev")
    assert not module.matches_cutover(record, "new", receipt, True, "other")
    assert not module.matches_cutover(record, "new", {**receipt, "rollback_image": "other"}, True, "rev")
