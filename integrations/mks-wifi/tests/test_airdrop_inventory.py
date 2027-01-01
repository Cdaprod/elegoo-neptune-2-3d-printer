"""Parse read-only capability evidence without a wireless device."""

import importlib.util
from pathlib import Path

import pytest


def inventory():
    path = Path(__file__).parents[3] / "deploy/raspberry-pi/airdrop/check.py"
    spec = importlib.util.spec_from_file_location("airdrop_inventory", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_capabilities_do_not_infer_transmission_or_software_modes():
    module = inventory()
    info = """
    Supported interface modes:
         * managed
    Band 1:
         * 2437 MHz [6] (20 dBm)
    Band 2:
         * 5220 MHz [44] (20 dBm) (no IR)
         * 5745 MHz [149] (disabled)
    software interface modes (can always be added):
         * monitor
    Supported commands:
         * frame
         * set_channel
    Supported TX frame types:
         * managed
    interface combinations are not supported
    """
    result = module.capabilities(info)
    assert result["monitor_advertised"] is False
    assert result["bands"] == 2
    assert result["channels"] == {"6": "advertised", "44": "restricted", "149": "disabled"}
    assert result["interface_combinations_reported_unsupported"]
    assert result["commands_advertised"] == {
        "frame": True,
        "set_channel": True,
        "remain_on_channel": False,
    }
    assert module.capabilities(None) == {"status": "unavailable"}


def test_interface_names_are_not_commands(tmp_path):
    with pytest.raises(ValueError):
        inventory().inspect_interface("--help", tmp_path)
    assert inventory().inspect_interface("wlan1", tmp_path)["status"] == "absent"
