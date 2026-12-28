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


def configure(tmp_path, config, *, modern=True, transport="usb", auto="false"):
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
