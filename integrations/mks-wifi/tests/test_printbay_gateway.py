import hashlib
import importlib
from pathlib import Path
from zipfile import ZipFile

from fastapi.testclient import TestClient
from test_observatory import make_service

from mks_wifi_bridge.motion_timeline import MotionTimeline
from mks_wifi_bridge.observatory import create_app


def test_gateway_queue_dedup_and_restart(tmp_path, monkeypatch):
    root = Path(__file__).parents[3] / "integrations/printbay-gateway"
    monkeypatch.syspath_prepend(str(root))
    gateway = importlib.import_module("gateway")
    state = tmp_path / "state"
    state.mkdir()
    source = tmp_path / "part.stl"
    source.write_bytes(b"solid part\nendsolid part\n")
    db = gateway.database(state)
    sha = gateway.enqueue(db, state, source, "explicit_operator")
    assert gateway.enqueue(db, state, source, "explicit_operator") == sha
    gateway.update(db, sha, state="slicing")
    db.close()
    db = gateway.database(state)
    assert db.execute("SELECT state FROM jobs WHERE sha=?", (sha,)).fetchone()[0] == "slicing"
    assert db.execute("SELECT count(*) FROM jobs").fetchone()[0] == 1
    assert (state / "jobs" / sha / "part.stl").read_bytes() == source.read_bytes()
    recovered = []
    monkeypatch.setattr(gateway, "process", lambda _db, _root, row: recovered.append(row["sha"]))
    assert gateway.work_one(db, state) and recovered == [sha]
    db.close()


def test_gateway_rejects_ambiguous_or_sliced_3mf(tmp_path, monkeypatch):
    import pytest

    root = Path(__file__).parents[3] / "integrations/printbay-gateway"
    monkeypatch.syspath_prepend(str(root))
    slicer = importlib.import_module("slicer")
    project = tmp_path / "part.3mf"
    for members in (
        ["Metadata/plate_1.json", "Metadata/plate_2.json"],
        ["Metadata/plate_1.gcode"],
        ["../unsafe.model"],
    ):
        with ZipFile(project, "w") as archive:
            for name in members:
                archive.writestr(name, "test")
        with pytest.raises(ValueError):
            slicer.validate_project(project)


def test_gateway_support_strategy_and_permanent_failure(tmp_path, monkeypatch):
    root = Path(__file__).parents[3] / "integrations/printbay-gateway"
    monkeypatch.syspath_prepend(str(root))
    slicer = importlib.import_module("slicer")
    gateway = importlib.import_module("gateway")
    calls = []

    def slice_profile(source, directory, profile, timeout):
        calls.append(profile)
        directory.mkdir()
        output = directory / "part.gcode"
        output.write_text("G1 X1 E1\n")
        return output, {
            "profile_sha256": "a" * 64,
            "warnings": ["floating regions"] if len(calls) == 1 else [],
            "estimates": {},
        }

    monkeypatch.setattr(slicer, "slice_with_profile", slice_profile)
    monkeypatch.setattr(slicer, "resolve", lambda **kw: {})
    monkeypatch.setattr(slicer, "fingerprint", lambda _: "b" * 64)
    _, details = slicer.slice_file(tmp_path / "part.stl", tmp_path)
    assert calls == ["Print Bay Standard", "Print Bay AutoSupport"]
    assert details["support"]["generated"] is False
    assert details["warnings"] and (tmp_path / "standard-review.gcode").exists()

    db = gateway.database(tmp_path / "state")
    source = tmp_path / "part.stl"
    source.write_bytes(b"solid part\nendsolid part\n")
    sha = gateway.enqueue(db, tmp_path / "state", source, "test")

    def fail(*args):
        raise gateway.SliceFailure("deterministic")

    monkeypatch.setattr(gateway, "process", fail)
    assert gateway.work_one(db, tmp_path / "state")
    assert db.execute("SELECT state FROM jobs WHERE sha=?", (sha,)).fetchone()[0] == "failed"


def test_gateway_archive_and_candidate_link(tmp_path, monkeypatch):
    root = Path(__file__).parents[3] / "integrations/printbay-gateway"
    monkeypatch.syspath_prepend(str(root))
    delivery = importlib.import_module("delivery")
    token = "gateway-test-" + "x" * 32
    monkeypatch.setenv("NEPTUNE_INGESTION_TOKEN", token)
    app = create_app(make_service(), timeline=MotionTimeline(tmp_path / "ledger.sqlite"))
    source = (
        b"solid part\nfacet normal 0 0 1\nouter loop\nvertex 0 0 0\n"
        b"vertex 1 0 0\nvertex 0 1 0\nendloop\nendfacet\nendsolid part\n"
    )
    code = b"G90\nG1 X10 E1\n"
    source_sha, code_sha = (hashlib.sha256(data).hexdigest() for data in (source, code))
    manifest = {
        "original_filename": "part.stl",
        "source_sha256": source_sha,
        "gcode_filename": "part.gcode",
        "gcode_sha256": code_sha,
        "profiles": {"machine": "Neptune Observatory", "process": "Balanced", "filament": "PLA"},
        "profile_sha256": "a" * 64,
        "orca_version": "test",
        "slice_seconds": 1,
        "estimates": {"print_time": "1m"},
    }

    def headers(sha, uri):
        return {
            "X-Api-Key": token,
            "Content-Type": "application/octet-stream",
            "X-Content-SHA256": sha,
            "X-Artifact-Provider": "filesystem_watcher",
            "X-Artifact-Source": uri,
        }

    with TestClient(app) as client:
        endpoint = "/api/fabrication/ingest?filename="
        first = client.post(
            endpoint + "part.stl",
            content=source,
            headers=headers(source_sha, "printbay-gateway:source:" + source_sha),
        )
        assert first.status_code == 200 and first.json()["gallery"] == "models_registered"
        uri = delivery.slice_uri(manifest)
        result = client.post(endpoint + "part.gcode", content=code, headers=headers(code_sha, uri))
        assert result.status_code == 200, result.text
        receipt = result.json()
        assert receipt["gateway_link"]["state"] == "linked"
        assert not any(
            receipt[k] for k in ("printing", "selected", "staged", "printer_command_sent")
        )
        repeat = client.post(endpoint + "part.gcode", content=code, headers=headers(code_sha, uri))
        assert repeat.json()["receipt_id"] == receipt["receipt_id"]
        looked = client.get(
            "/api/fabrication/ingestion/receipts/" + receipt["receipt_id"],
            headers={"X-Api-Key": token},
        ).json()
        assert looked["gateway_link"]["source_sha256"] == source_sha
        models = client.get("/api/model-registry/models").json()["items"]
        assert any(
            item["gateway_slices"] and item["gateway_slices"][0]["sha256"] == code_sha
            for item in models
        )
        jobs = client.get("/api/printbay/jobs?q=part").json()["items"]
        assert len(jobs) == 1
        assert jobs[0]["source"]["filename"] == "part.stl"
        assert jobs[0]["gcode"]["filename"] == "part.gcode"
        assert jobs[0]["profiles"]["machine"] == "Neptune Observatory"
        assert "printbay-gateway:" not in str(jobs)
        assert not client.get("/api/printbay/jobs?q=missing").json()["items"]
        warning_manifest = dict(manifest, warnings=["Floating regions require review"])
        warning = client.post(
            endpoint + "part.gcode",
            content=code,
            headers=headers(code_sha, delivery.slice_uri(warning_manifest)),
        )
        assert warning.status_code == 200
        assert any(
            j["state"] == "archived_review_required"
            for j in client.get("/api/printbay/jobs").json()["items"]
        )
        bad = dict(manifest, gcode_sha256="0" * 64)
        assert (
            client.post(
                endpoint + "part.gcode",
                content=code,
                headers=headers(code_sha, delivery.slice_uri(bad)),
            ).status_code
            == 422
        )


def test_toolpath_inspection_requires_extrusion_not_just_annotations(tmp_path, monkeypatch):
    root = Path(__file__).parents[3] / "integrations/printbay-gateway"
    monkeypatch.syspath_prepend(str(root))
    toolpath = importlib.import_module("toolpath")
    code = tmp_path / "part.gcode"
    code.write_text(
        "G90\nM82\nG92 E0\n;TYPE:Outer wall\nG1 X10 E1\n"
        ";TYPE:Support\nG1 X20 F1000\nM83\nG1 X25 E0.5\n"
        ";TYPE:Support interface\nG1 X30 E0.5\n"
        ";TYPE:Internal solid infill\nG1 Z0.2\nG1 X35 E0.5\n"
    )
    result = toolpath.inspect(code, continuity=True)
    assert result["extrusion_moves"] == {
        "walls": 1,
        "support": 1,
        "support_interface": 1,
        "solid": 1,
    }
    assert len(result["layers"]) == 2
    assert "coarse" in result["note"]


def test_gateway_rejects_inconsistent_support_evidence(monkeypatch):
    import pytest

    from mks_wifi_bridge.gateway_provenance import decode, warnings_for_metadata

    root = Path(__file__).parents[3] / "integrations/printbay-gateway"
    monkeypatch.syspath_prepend(str(root))
    delivery = importlib.import_module("delivery")
    manifest = {
        "original_filename": "part.stl",
        "source_sha256": "a" * 64,
        "gcode_filename": "part.gcode",
        "gcode_sha256": "b" * 64,
        "profiles": {"machine": "Neptune", "process": "Print Bay AutoSupport", "filament": "PLA"},
        "profile_sha256": "c" * 64,
        "orca_version": "2.5",
        "slice_seconds": 1,
        "estimates": {},
        "warnings": ["Review support coverage"],
        "support": {
            "version": "1",
            "selected": "Print Bay AutoSupport",
            "generated": True,
            "standard_hash": "d" * 64,
            "autosupport_hash": "c" * 64,
            "original_warnings": [],
            "standard_estimates": {},
            "path_counts": {"support": 2, "support_interface": 1},
            "orca_support_mm3": 1.2,
            "verification": "support_paths_review_required",
        },
    }
    assert decode(delivery.slice_uri(manifest), "b" * 64)["support"]["generated"]
    assert warnings_for_metadata({"gateway_slice_claims": [dict(manifest, warnings=[])]})
    manifest["support"]["path_counts"] = {"walls": 3}
    with pytest.raises(ValueError, match="Inconsistent"):
        decode(delivery.slice_uri(manifest), "b" * 64)


def test_support_experiment_is_bounded_and_uses_geometric_proxies(monkeypatch, tmp_path):
    root = Path(__file__).parents[3] / "integrations/printbay-gateway"
    monkeypatch.syspath_prepend(str(root))
    experiment = importlib.import_module("optimize_support")
    qualify = importlib.import_module("qualify_support")
    candidates = list(experiment.candidates())
    assert len(candidates) == 34
    assert len({name for name, _, _ in candidates}) == 34
    control = tmp_path / "control.stl"
    qualify.control_stl(control)
    triangles = experiment.mesh_triangles(control)
    section = experiment.section(triangles, 1.1, include_centers=True)
    assert section["closed_contours"] == 1
    assert section["open_chains"] == 0
    square = [(0, 0), (1, 0), (1, 1), (0, 1), (0, 0)]
    assert len(experiment.polygon_samples(square)) == 400
    assert experiment.deposit_distance(0.5, 0.1, [(0, 0, 1, 0, 0.4, 0.2)]) == 0
