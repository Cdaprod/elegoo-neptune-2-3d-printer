import pytest

from mks_wifi_bridge.layer_checkpoints import InspectionPolicy, layer_boundaries


def test_layer_boundaries_ignore_hops_and_normalize_completed_layers():
    lines = [
        b";LAYER_CHANGE\n",
        b"G1 Z0.2\n",
        b"G1 Z1\n",
        b"G1 Z0.2\n",
        b";LAYER_CHANGE\n",
        b"G1 Z0.35\n",
    ]
    result = layer_boundaries(lines)
    assert result["layer_count"] == 2
    assert result["after_layer_offsets"] == [sum(map(len, lines[:4])), sum(map(len, lines))]
    assert layer_boundaries([b";LAYER:0\n", b";LAYER:1\n"])["layer_count"] == 2


def test_policy_defaults_and_unverified_execution_fail_closed():
    policy = InspectionPolicy()
    assert policy.enabled and policy.checkpoints == [1]
    with pytest.raises(ValueError, match="supervised"):
        policy.validate(10, transport="octoprint_host")
    with pytest.raises(ValueError, match="hosted"):
        policy.validate(10, transport="printer_sd")
    policy.validate(10, transport="octoprint_host", parking_commissioned=True)
    with pytest.raises(ValueError):
        layer_boundaries([b"G1 Z0.2\n"])


def test_real_orca_dual_markers_are_not_double_counted():
    result = layer_boundaries(
        [b";LAYER:0\n", b";LAYER_CHANGE\n", b"G1 Z0.2\n", b";LAYER:1\n", b";LAYER_CHANGE\n"]
    )
    assert result["scheme"] == "orca" and result["layer_count"] == 2
    assert result["after_layer_offsets"][0] == len(b";LAYER:0\n;LAYER_CHANGE\nG1 Z0.2\n;LAYER:1\n")
