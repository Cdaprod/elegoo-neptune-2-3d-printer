"""Native and HMI execution against an in-memory OctoPrint substitute only."""

import hashlib
from types import SimpleNamespace
from zipfile import ZipFile

import pytest
from fastapi.testclient import TestClient
from test_observatory import make_service
from test_slicer_library import project

import mks_wifi_bridge.observatory as observatory
from mks_wifi_bridge.motion_timeline import MotionTimeline

GCODE = (
    b"; printer_model = ELEGOO Neptune 2\n;LAYER_CHANGE\n"
    b"G90\nM82\nG92 E0\nG1 X10 Y10 Z0.2 F1200\n"
    b"G1 X20 Y10 E1\nG1 X20 Y20 E2\n"
)


@pytest.fixture
def rig(tmp_path, monkeypatch):
    for key, value in {
        "NEPTUNE_INGESTION_TOKEN": "ingest-test",
        "NEPTUNE_ORCA_PRINT_TOKEN": "print-test",
        "NEPTUNE_ORCA_PRINT_ENABLED": "true",
        "NEPTUNE_HMI_IMPORT_ENABLED": "true",
        "NEPTUNE_OCTOPRINT_CONTROLS_ENABLED": "true",
        "NEPTUNE_ARCHIVE_MIN_FREE_BYTES": "0",
    }.items():
        monkeypatch.setenv(key, value)
    state = SimpleNamespace(
        files={},
        payloads={},
        starts=[],
        selects=[],
        job="Operational",
        fail=False,
        stale=False,
        connected=True,
        hash_ok=True,
    )

    async def get(endpoint):
        if endpoint == "/api/connection":
            return {"current": {"state": "Operational", "port": "/dev/ttyUSB0"}}
        if endpoint == "/api/job":
            return {"state": state.job}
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
            return {
                "files": [
                    {"name": name, "hash": digest if state.hash_ok else "0" * 40}
                    for name, digest in state.files.items()
                ]
            }
        return {}

    async def start(name):
        state.starts.append(name)
        if state.fail:
            raise TimeoutError("simulated lost response")
        return {"accepted": True}

    async def select(name):
        state.selects.append(name)
        return {"accepted": True}

    def upload(_base, _key, name, data):
        state.files[name] = hashlib.sha1(data).hexdigest()
        state.payloads[name] = data
        return {"status": "imported", "filename": name}

    async def read_local_file(name):
        return state.payloads[name] if state.hash_ok else b"corrupted download"

    monkeypatch.setattr(observatory, "upload_local_gcode", upload)
    backend = SimpleNamespace(
        get=get,
        read_local_file=read_local_file,
        start_local_file=start,
        select_local_file=select,
        base_url="http://mock",
        api_key="mock",
    )
    service = make_service(backend=backend)
    monkeypatch.setattr(
        service,
        "status_payload",
        lambda: {
            "stale": state.stale,
            "connection": {"connected": state.connected},
            "data_age_seconds": 0.1,
            "telemetry": {"printer_state": {"value": "idle"}},
        },
    )
    with TestClient(
        observatory.create_app(service, timeline=MotionTimeline(tmp_path / "rig.db"))
    ) as client:
        state.client = client
        yield state


def submit(rig, data=GCODE, filename="part.gcode", token="print-test", **fields):
    return rig.client.post(
        "/api/files/local",
        headers={"X-Api-Key": token},
        files={"file": (filename, data)},
        data=fields,
    )


def test_native_upload_select_print_and_duplicate(rig):
    assert submit(rig, token="ingest-test", print="false").status_code == 201
    assert not rig.files and not rig.starts and not rig.selects
    assert submit(rig, token="ingest-test", print="true").status_code == 403
    assert submit(rig, token="ingest-test", select="true").status_code == 403
    selected = submit(rig, select="true")
    assert selected.status_code == 201, selected.text
    assert selected.json()["selected"] and not selected.json()["effectivePrint"]
    assert len(rig.selects) == 1 and not rig.starts
    printed = submit(rig, print="true")
    assert printed.status_code == 201, printed.text
    assert printed.json()["print_start_requested"] and not printed.json()["printing"]
    assert len(rig.starts) == 1
    assert submit(rig, print="true").status_code == 409
    assert len(rig.starts) == 1


@pytest.mark.parametrize("failure", ["stale", "disconnected", "busy", "hash"])
def test_runtime_blockers_never_start(rig, failure):
    if failure == "stale":
        rig.stale = True
    elif failure == "disconnected":
        rig.connected = False
    elif failure == "busy":
        rig.job = "Printing"
    else:
        rig.hash_ok = False
    result = submit(rig, print="true")
    assert result.status_code == 409, result.text
    assert not rig.starts


def test_unknown_dispatch_is_never_retried(rig):
    rig.fail = True
    result = submit(rig, print="true")
    assert result.status_code == 409 and "unknown" in result.text
    assert submit(rig, print="true").status_code == 409
    assert submit(rig, data=GCODE + b";another\n", print="true").status_code == 409
    assert len(rig.starts) == 1


def test_multi_plate_requires_exact_identity(rig, tmp_path):
    path = tmp_path / "parts.gcode.3mf"
    project(path)
    with ZipFile(path, "a") as package:
        package.writestr("[Content_Types].xml", "<Types/>")
        package.writestr("Metadata/plate_1.gcode", GCODE)
        package.writestr("Metadata/plate_2.gcode", GCODE + b";second\n")
    data = path.read_bytes()
    result = submit(rig, data, path.name, print="true")
    assert result.status_code == 422 and not rig.starts
    result = submit(rig, data, path.name, print="true", plateindex="2")
    assert result.status_code == 201, result.text
    assert result.json()["execution"]["sha256"] == hashlib.sha256(GCODE + b";second\n").hexdigest()
    assert len(rig.starts) == 1


def test_owner_opt_in_and_profile_required(rig, monkeypatch):
    monkeypatch.setenv("NEPTUNE_ORCA_PRINT_ENABLED", "false")
    assert submit(rig, print="true").status_code == 401
    monkeypatch.setenv("NEPTUNE_ORCA_PRINT_ENABLED", "true")
    assert submit(rig, GCODE.replace(b"Neptune 2", b"Other"), print="true").status_code == 409
    assert not rig.starts


def test_hmi_stage_delivery_start_and_reconciliation(rig):
    upload = submit(rig, token="ingest-test", print="false")
    assert upload.status_code == 201
    sha = upload.json()["sha256"]
    stage = rig.client.post(f"/api/fabrication/artifacts/{sha}/stage").json()
    repeat = rig.client.post(f"/api/fabrication/artifacts/{sha}/stage").json()
    assert stage["id"] == repeat["id"]
    sid = stage["id"]
    assert not rig.starts and not rig.files
    delivered = rig.client.post(
        f"/api/fabrication/staging/{sid}/deliver",
        json={"confirmation": "DELIVER " + sid, "compatibility_acknowledged": True},
    )
    assert delivered.status_code == 200, delivered.text
    assert not rig.starts
    rig.fail = True
    started = rig.client.post(
        f"/api/fabrication/staging/{sid}/start", json={"confirmation": "START " + sid}
    )
    assert started.status_code == 409 and len(rig.starts) == 1
    reconcile = f"/api/fabrication/staging/{sid}/reconcile"
    assert rig.client.post(reconcile, json={}).status_code == 422
    rig.stale = True
    confirmation = {"confirmation": "RECONCILE " + sid, "inspected": True}
    assert rig.client.post(reconcile, json=confirmation).status_code == 409
    rig.stale = False
    assert rig.client.post(reconcile, json=confirmation).status_code == 200
    assert rig.client.post(reconcile, json=confirmation).status_code == 409
    assert (
        rig.client.post(
            f"/api/fabrication/staging/{sid}/start", json={"confirmation": "START " + sid}
        ).status_code
        == 409
    )
    assert len(rig.starts) == 1
