import pytest

from mks_wifi_bridge.layer_checkpoints import (
    InspectionPolicy,
    host_execution_copy,
    layer_boundaries,
)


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
    with pytest.raises(ValueError, match="precede"):
        policy.validate(1, transport="octoprint_host", parking_commissioned=True)
    with pytest.raises(ValueError, match="precede"):
        InspectionPolicy(checkpoints=[10]).validate(
            10, transport="octoprint_host", parking_commissioned=True
        )
    with pytest.raises(ValueError):
        layer_boundaries([b"G1 Z0.2\n"])


def test_real_orca_dual_markers_are_not_double_counted():
    result = layer_boundaries(
        [b";LAYER:0\n", b";LAYER_CHANGE\n", b"G1 Z0.2\n", b";LAYER:1\n", b";LAYER_CHANGE\n"]
    )
    assert result["scheme"] == "orca" and result["layer_count"] == 2
    assert result["after_layer_offsets"][0] == len(b";LAYER:0\n;LAYER_CHANGE\nG1 Z0.2\n;LAYER:1\n")


def test_host_copy_keeps_every_original_byte_and_only_marks_following_layers():
    stage = "a" * 32
    original = b";LAYER_CHANGE\nG1 X1 E1\n;LAYER_CHANGE\nG1 X2 E2\n"
    copied, metadata = host_execution_copy(original, stage)
    marker = f"@neptune_checkpoint {stage} 1\n".encode()
    assert copied == original.replace(b";LAYER_CHANGE\nG1 X2", marker + b";LAYER_CHANGE\nG1 X2")
    assert metadata["layer_count"] == 2
    assert copied.replace(marker, b"") == original
    with pytest.raises(ValueError, match="safely interceptable"):
        host_execution_copy(b";LAYER_CHANGE\nG1 X1 E1\n", stage)


def test_host_checkpoint_state_is_exact_file_scoped_and_consumed_once(monkeypatch):
    import importlib.util
    import sys
    import types
    from pathlib import Path

    plugin_api = types.ModuleType("octoprint.plugin")
    plugin_api.SimpleApiPlugin = type("SimpleApiPlugin", (), {})
    plugin_api.EventHandlerPlugin = type("EventHandlerPlugin", (), {})
    plugin_api.SettingsPlugin = type("SettingsPlugin", (), {})
    octoprint = types.ModuleType("octoprint")
    octoprint.plugin = plugin_api
    permissions = types.ModuleType("octoprint.access.permissions")
    permissions.Permissions = types.SimpleNamespace(
        STATUS=types.SimpleNamespace(can=lambda: True),
        ADMIN=types.SimpleNamespace(can=lambda: True),
    )
    events = types.ModuleType("octoprint.events")
    events.Events = types.SimpleNamespace(
        PRINT_STARTED="PrintStarted",
        PRINT_DONE="PrintDone",
        PRINT_FAILED="PrintFailed",
        PRINT_CANCELLED="PrintCancelled",
        PRINT_PAUSED="PrintPaused",
        PRINT_RESUMED="PrintResumed",
    )
    flask = types.ModuleType("flask")
    flask.jsonify = lambda value: value
    flask.abort = lambda status, **kwargs: (_ for _ in ()).throw(ValueError(status))
    for name, module in {
        "octoprint": octoprint,
        "octoprint.plugin": plugin_api,
        "octoprint.access": types.ModuleType("octoprint.access"),
        "octoprint.access.permissions": permissions,
        "octoprint.events": events,
        "flask": flask,
    }.items():
        monkeypatch.setitem(sys.modules, name, module)
    path = Path(__file__).parents[2] / "octoprint/neptune_layer_inspection.py"
    spec = importlib.util.spec_from_file_location("_neptune_inspection_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.__plugin_load__()
    plugin = module.__plugin_implementation__
    # OctoPrint 2 exposes STATUS, not MONITOR. The live read endpoint must
    # enforce that permission even when parking remains uncommissioned.
    assert plugin.on_api_get(None)["host_adapter"] is True
    permissions.Permissions.STATUS.can = lambda: False
    import pytest

    with pytest.raises(ValueError, match="403"):
        plugin.on_api_get(None)
    permissions.Permissions.STATUS.can = lambda: True
    plugin._printer = types.SimpleNamespace(is_printing=lambda: False, is_paused=lambda: False)
    stage = "b" * 32
    filename = stage + "-" + "c" * 16 + ".gcode"
    plugin.on_api_command(
        "arm", dict(stage_id=stage, filename=filename, layer_count=4, checkpoints=[1])
    )
    plugin.on_event(events.Events.PRINT_STARTED, {"origin": "local", "name": filename})
    commands = []
    comm = types.SimpleNamespace(
        setPause=lambda *args, **kwargs: commands.append(("pause", args[0])),
    )

    def marker(layer):
        plugin.checkpoint(
            comm, "queuing", "neptune_checkpoint", f"{stage} {layer}", tags={"source:file"}
        )

    marker(1)
    marker(1)
    assert commands == [("pause", True)]
    plugin.on_api_command("schedule", {"stage_id": stage, "after_layer": 3})
    marker(2)
    assert len(commands) == 1
    marker(3)
    assert len(commands) == 2
    plugin.on_event(events.Events.PRINT_DONE, {})
    marker(3)
    assert len(commands) == 2
    settings = {
        "parking_commissioned": True,
        "off_bed_verified": True,
        "native_resume_guard_verified": True,
        "park_x": 200.0,
        "park_y": 200.0,
        "z_lift": 5.0,
        "retract_mm": 2.0,
        "standby_c": 150.0,
    }
    plugin._settings = types.SimpleNamespace(
        get_boolean=lambda key: settings[key[0]],
        get=lambda key: settings[key[0]],
    )
    plugin._printer_profile_manager = types.SimpleNamespace(
        get_current=lambda: {
            "extruder": {"count": 1},
            "volume": {
                "origin": "lowerleft",
                "formFactor": "rectangular",
                "width": 220,
                "depth": 220,
                "height": 250,
            },
        }
    )
    plugin._printer = types.SimpleNamespace(
        is_printing=lambda: False,
        is_paused=lambda: False,
        get_current_connection=lambda: ("Operational", "/dev/ttyUSB-printer", 115200, {}),
        _comm=types.SimpleNamespace(_log_position_on_pause=True),
    )
    # Exercise candidate script generation without enabling physical motion.
    assert plugin.parking_config() is None
    monkeypatch.setattr(module, "NATIVE_RESUME_INTERLOCK_IMPLEMENTED", True)
    plugin.state.arm(stage, filename, 4, [1])
    plugin.on_event(events.Events.PRINT_STARTED, {"origin": "local", "name": filename})
    plugin.track_modes(None, "queuing", "G91", None, "G91", tags={"source:file"})
    plugin.track_modes(None, "queuing", "M83", None, "M83", tags={"source:file"})
    from jinja2 import Template

    position = {"x": 20, "y": 30, "z": 0.2, "e": 5, "f": 1200}
    context = {"pause_position": position, "pause_temperature": {0: {"target": 205}}}
    _, after = plugin.parking_script(None, "gcode", "afterPrintPaused")
    parked = Template(after).render(**context)
    assert "G1 X200.0 Y200.0" in parked
    assert "M104 S150.0" in parked
    assert plugin.service_status(plugin.parking_config())["resume_blocked"]
    plugin.park_marker(None, "sending", "neptune_park_ready", str(plugin.park_generation))
    before, _ = plugin.parking_script(None, "gcode", "beforePrintResumed")
    restored = Template(before).render(**context)
    assert "M109 S205" in restored and "G92 E5" in restored
    assert "G91\nM83" in restored
    plugin.track_modes(None, "queuing", "G90", None, "G90", tags={"source:file"})
    plugin.track_modes(None, "queuing", "M82", None, "M82", tags={"source:file"})
    plugin.parking_script(None, "gcode", "afterPrintPaused")
    plugin.park_marker(None, "sending", "neptune_park_ready", str(plugin.park_generation))
    absolute, _ = plugin.parking_script(None, "gcode", "beforePrintResumed")
    assert "G90\nM82" in Template(absolute).render(**context)
    plugin.on_event(events.Events.PRINT_RESUMED, {})
    assert plugin.state.snapshot()["pause_reason"] is None
    unsafe = {**context, "pause_position": {**position, "z": 249}}
    blocked = Template(after).render(**unsafe).strip()
    assert blocked.startswith("@neptune_park_blocked") and "G1" not in blocked
    # Ordinary local prints also use the native pause lifecycle.
    plugin.on_event(events.Events.PRINT_STARTED, {"origin": "local", "name": "ordinary.gcode"})
    assert not plugin.state.snapshot()["active"]
    assert plugin.service_config("cleaning") is None
    settings.update(
        cleaning_commissioned=True, purge_mm=3.0, wipe_z=2.0, wipe_end_x=205.0, wipe_end_y=200.0
    )
    settings.update(maintenance_commissioned=True, maintenance_z=70.0)
    assert plugin.service_config("cleaning") and plugin.service_config("maintenance")
    plugin.pause_mode = "cleaning"
    _, script = plugin.parking_script(None, "gcode", "afterPrintPaused")
    rendered = Template(script).render(**context)
    assert "G1 X205.0 Y200.0" in rendered and "G1 E5.0" in rendered
    assert "G1 E-2.0" in rendered
    plugin.park_marker(None, "sending", "neptune_park_ready", str(plugin.park_generation))
    plugin.track_modes(None, "queuing", "G28", None, "G28", tags={"source:api"})
    assert plugin.service_status(plugin.parking_config())["resume_blocked"]
    assert plugin.parking_script(None, "gcode", "beforePrintResumed") is None
    plugin.on_event(events.Events.PRINT_CANCELLED, {})
    plugin.on_event(events.Events.PRINT_STARTED, {"origin": "local", "name": "ordinary.gcode"})
    plugin.pause_mode = "maintenance"
    _, script = plugin.parking_script(None, "gcode", "afterPrintPaused")
    assert "G1 Z70.0" in Template(script).render(**context)
    settings["wipe_end_x"] = 300
    assert plugin.service_config("cleaning") is None


def test_execution_copy_and_policy_bind_to_exact_source_and_observed_session(tmp_path):
    import json

    from mks_wifi_bridge.fabrication_archive import FabricationArchive
    from mks_wifi_bridge.motion_timeline import MotionTimeline

    archive = FabricationArchive(MotionTimeline(tmp_path / "timeline.sqlite"))
    source = tmp_path / "original.gcode"
    original = b";LAYER_CHANGE\nG1 X1 E1\n;LAYER_CHANGE\nG1 X2 E2\n"
    source.write_bytes(original)
    source_sha = archive.ingest(source)
    stage = archive.stage_artifact(source_sha)
    with archive.db() as db:
        db.execute(
            "UPDATE artifact_stages SET status='delivered_octoprint_local' WHERE id=?",
            (stage["id"],),
        )
    copy, _ = host_execution_copy(original, stage["id"])
    policy = {"enabled": True, "checkpoints": [1], "resume_policy": "operator_only"}
    prepared = archive.register_inspection_copy(stage["id"], source_sha, original, copy, policy)
    assert source.read_bytes() == original
    assert archive.verified(prepared["sha256"]).read_bytes() == copy
    with archive.db() as db:
        relationship = db.execute(
            "SELECT 1 FROM artifact_relationships WHERE parent_sha256=? "
            "AND child_sha256=? AND relationship='derived_from'",
            (prepared["sha256"], source_sha),
        ).fetchone()
        assert relationship
        db.execute(
            "INSERT INTO print_sessions VALUES(?,?,?,?,?,?,?,?)",
            ("observed-1", prepared["filename"], "", None, "printing", None, None, "test"),
        )
    archive.link_execution(
        "observed-1", prepared["sha256"], "octoprint_verified_bytes", "octoprint_usb"
    )
    with archive.db() as db:
        event = db.execute(
            "SELECT payload FROM execution_events WHERE execution_id=? "
            "AND event_type='inspection_policy'",
            ("observed-1",),
        ).fetchone()
    assert json.loads(event["payload"])["source_sha256"] == source_sha


def test_inspection_start_arms_verified_host_copy_without_touching_source(tmp_path, monkeypatch):
    import hashlib
    from types import SimpleNamespace

    from fastapi.testclient import TestClient
    from test_observatory import make_service

    import mks_wifi_bridge.observatory as module
    from mks_wifi_bridge.fabrication_archive import FabricationArchive
    from mks_wifi_bridge.motion_timeline import MotionTimeline

    monkeypatch.setenv("NEPTUNE_HMI_IMPORT_ENABLED", "true")
    monkeypatch.setenv("NEPTUNE_OCTOPRINT_CONTROLS_ENABLED", "true")
    timeline = MotionTimeline(tmp_path / "positive-start.sqlite")
    archive = FabricationArchive(timeline)
    source = tmp_path / "original.gcode"
    original = b";LAYER_CHANGE\nG1 X1 E1\n;LAYER_CHANGE\nG1 X2 E2\n"
    source.write_bytes(original)
    sha = archive.ingest(source)
    original_name = "a" * 32 + ".gcode"
    files = {original_name: hashlib.sha1(original).hexdigest()}
    starts = []
    host = {
        "host_adapter": True,
        "native_resume_interlock_implemented": True,
        "automatic_parking": True,
        "parking_commissioned": True,
        "motherboard_sd": False,
    }

    async def get(endpoint):
        if endpoint == "/api/connection":
            return {"current": {"state": "Operational", "port": "/dev/ttyUSB-printer"}}
        if endpoint == "/api/job":
            return {"state": "Operational"}
        if endpoint == "/api/printerprofiles":
            return {
                "profiles": {
                    "neptune": {
                        "current": True,
                        "volume": {
                            "origin": "lowerleft",
                            "formFactor": "rectangular",
                            "width": 220,
                            "depth": 220,
                            "height": 250,
                        },
                    }
                }
            }
        if endpoint == "/api/files/local":
            return {"files": [{"name": name, "hash": digest} for name, digest in files.items()]}
        return {}

    async def inspection_command(command, **fields):
        assert command == "arm"
        host.update(
            {
                "stage_id": fields["stage_id"],
                "filename": fields["filename"],
                "scheduled_after_layers": fields["checkpoints"],
                "active": False,
            }
        )
        return dict(host)

    def upload(_base, _key, filename, data):
        files[filename] = hashlib.sha1(data).hexdigest()
        return {"status": "imported", "filename": filename}

    monkeypatch.setattr(module, "upload_local_gcode", upload)
    backend = SimpleNamespace(
        get=get,
        read_local_file=lambda name: async_result(original if name == original_name else b""),
        inspection_status=lambda: async_result(host),
        inspection_command=inspection_command,
        start_local_file=lambda name: async_result(starts.append(name) or {"accepted": True}),
        base_url="http://octoprint",
        api_key="test-only",
    )
    service = make_service(backend=backend)
    monkeypatch.setattr(
        service,
        "status_payload",
        lambda: {
            "stale": False,
            "connection": {"connected": True},
            "data_age_seconds": 0.1,
            "telemetry": {"printer_state": {"value": "idle"}},
        },
    )
    with TestClient(module.create_app(service, timeline=timeline)) as client:
        stage = client.post(f"/api/fabrication/artifacts/{sha}/stage").json()
        with archive.db() as db:
            db.execute(
                "UPDATE artifact_stages SET status='delivered_octoprint_local',"
                "delivered_filename=? WHERE id=?",
                (original_name, stage["id"]),
            )
        response = client.post(
            f"/api/fabrication/staging/{stage['id']}/start",
            json={
                "confirmation": "START " + stage["id"],
                "inspection": {"enabled": True, "after_layer": 1},
            },
        )
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["sha256"] == sha and result["execution_sha256"] != sha
    assert starts == [host["filename"]]
    assert source.read_bytes() == original
    assert (
        archive.verified(result["execution_sha256"]).read_bytes().count(b"@neptune_checkpoint") == 1
    )


async def async_result(value):
    return value


def test_inspection_capability_requires_explicit_native_interlock():
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from mks_wifi_bridge.layer_checkpoints import install

    host = {
        "host_adapter": True,
        "automatic_parking": True,
        "parking_commissioned": True,
        "motherboard_sd": False,
    }

    class Backend:
        async def get(self, _endpoint):
            return host

    app = FastAPI()
    install(app, lambda: None, None, Backend())
    with TestClient(app) as client:
        path = "/api/fabrication/inspection/capabilities"
        assert client.get(path).json()["scheduled_pause"] is False
        host["native_resume_interlock_implemented"] = False
        assert client.get(path).json()["scheduled_pause"] is False
        host["native_resume_interlock_implemented"] = True
        assert client.get(path).json()["scheduled_pause"] is True
