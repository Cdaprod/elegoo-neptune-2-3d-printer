import hashlib
import importlib
import json
from pathlib import Path
from zipfile import ZipFile

import pytest
from fastapi.testclient import TestClient
from test_observatory import make_service

from mks_wifi_bridge.motion_timeline import MotionTimeline
from mks_wifi_bridge.observatory import create_app


def test_new_gateway_jobs_cannot_be_claimed_by_legacy_worker(tmp_path, monkeypatch):
    root = Path(__file__).parents[3] / "integrations/printbay-gateway"
    monkeypatch.syspath_prepend(str(root))
    gateway = importlib.import_module("gateway")
    source = tmp_path / "coupon.stl"
    source.write_bytes(b"solid coupon\nendsolid coupon\n")
    db = gateway.database(tmp_path)
    sha = gateway.enqueue(db, tmp_path, source, "explicit_operator", "precision-labels", "0.08")
    row = db.execute("SELECT * FROM jobs WHERE sha=?", (sha,)).fetchone()
    assert (row["pipeline_version"], row["state"], row["precision_height"]) == (
        3,
        "queued_v3",
        "0.08",
    )
    assert not db.execute(
        "SELECT 1 FROM jobs WHERE state IN ('queued','slicing','delivering','retry')"
    ).fetchone()
    gateway.update(db, sha, state="slicing")
    gateway.update(db, sha, state="retry")
    assert db.execute("SELECT state FROM jobs WHERE sha=?", (sha,)).fetchone()[0] == "retry_v3"
    monkeypatch.setattr(gateway, "process", lambda *args: None)
    assert gateway.work_one(db, tmp_path)
    db.close()


def test_precision_routing_is_opt_in_and_pinned(tmp_path, monkeypatch):
    root = Path(__file__).parents[3] / "integrations/printbay-gateway"
    monkeypatch.syspath_prepend(str(root))
    gateway = importlib.import_module("gateway")
    source = tmp_path / "Components-Plate.stl"
    source.write_bytes(b"solid label\nendsolid label\n")
    sha = hashlib.sha256(source.read_bytes()).hexdigest()
    (tmp_path / "config.json").write_text(
        json.dumps(
            {
                "precision_labels_sha256": [sha],
                "precision_layer_height": "0.08",
            }
        )
    )
    db = gateway.database(tmp_path)
    gateway.enqueue(db, tmp_path, source, "macos_quarantine_sharingd")
    row = db.execute("SELECT family,precision_height FROM jobs WHERE sha=?", (sha,)).fetchone()
    assert tuple(row) == ("precision-labels", "0.08")
    assert gateway.route_family(tmp_path, "0" * 64, source.name) == "standard"
    (tmp_path / "config.json").write_text(
        json.dumps(
            {
                "precision_labels_prefix": "PrecisionLabels-",
            }
        )
    )
    assert gateway.route_family(tmp_path, "0" * 64, "PrecisionLabels-new.stl") == "precision-labels"
    assert gateway.route_family(tmp_path, "0" * 64, "other.stl") == "standard"
    db.close()


def test_precision_candidates_require_applied_settings(tmp_path, monkeypatch):
    root = Path(__file__).parents[3] / "integrations/printbay-gateway"
    monkeypatch.syspath_prepend(str(root))
    slicer = importlib.import_module("slicer")
    output = tmp_path / "part.gcode"
    output.write_text("; layer_height = 0.12\nG1 X1 E1\n")
    monkeypatch.setattr(slicer, "slice_with_profile", lambda *a, **kw: (output, {}))
    results = slicer.slice_alternatives(output, tmp_path, family="precision-labels")
    assert len(results) == 3
    assert all(r["state"] == "failed" and "precision setting" in r["error"] for r in results)


def test_precision_rejects_possible_raised_source_before_slicing(tmp_path, monkeypatch):
    root = Path(__file__).parents[3] / "integrations/printbay-gateway"
    monkeypatch.syspath_prepend(str(root))
    slicer = importlib.import_module("slicer")
    monkeypatch.setattr(
        slicer, "front_relief", lambda _: {"status": "forward_relief_candidate", "offset_mm": 0.18}
    )
    monkeypatch.setattr(slicer, "slice_with_profile", lambda *a, **kw: pytest.fail("sliced"))
    results = slicer.slice_alternatives(
        tmp_path / "source.stl", tmp_path, family="precision-labels"
    )
    assert len(results) == 3
    assert all(r["state"] == "failed" and "engraved STL" in r["error"] for r in results)


def test_front_relief_distinguishes_forward_and_recessed_planes(tmp_path, monkeypatch):
    import struct

    root = Path(__file__).parents[3] / "integrations/printbay-gateway"
    monkeypatch.syspath_prepend(str(root))
    geometry = importlib.import_module("precision_geometry")
    source = tmp_path / "face.stl"

    def write_face(main, detail):
        triangles = [
            ((main, 0, 0), (main, 0, 3), (main, 3, 0)),
            ((detail, 1, 1), (detail, 1, 1.5), (detail, 1.5, 1)),
        ]
        with source.open("wb") as out:
            out.write(bytes(80) + struct.pack("<I", len(triangles)))
            for triangle in triangles:
                out.write(struct.pack("<12fH", 0, 0, 0, *sum(triangle, ()), 0))

    write_face(0.18, 0)
    assert geometry.front_relief(source) == {
        "status": "forward_relief_candidate",
        "offset_mm": 0.18,
    }
    write_face(0, 0.415)
    assert geometry.front_relief(source)["status"] == "unclassified"


def test_precision_contact_rejects_uninspectable_sources(tmp_path, monkeypatch):
    root = Path(__file__).parents[3] / "integrations/printbay-gateway"
    monkeypatch.syspath_prepend(str(root))
    geometry = importlib.import_module("precision_geometry")
    source = tmp_path / "part.stl"
    source.write_text("solid part\nendsolid part\n")
    assert geometry.inspect_contacts(source, tmp_path / "part.gcode") == {"status": "unavailable"}


def test_precision_contact_uses_target_faces_and_interface(tmp_path, monkeypatch):
    import struct

    root = Path(__file__).parents[3] / "integrations/printbay-gateway"
    monkeypatch.syspath_prepend(str(root))
    geometry = importlib.import_module("precision_geometry")
    triangles = [
        ((0, 0, 0), (0, 2, 0), (2, 0, 0)),
        ((0, 0, 2), (0, 2, 2), (2, 0, 2)),
    ]
    source = tmp_path / "roof.stl"
    with source.open("wb") as out:
        out.write(bytes(80) + struct.pack("<I", len(triangles)))
        for triangle in triangles:
            out.write(struct.pack("<12fH", 0, 0, -1, *sum(triangle, ()), 0))
    code = tmp_path / "roof.gcode"
    code.write_text(
        ";TYPE:Outer wall\n;WIDTH:0.4\nG90\nM83\n"
        "G1 X0.2 Y0.2 Z0.2\nG1 X1.8 Y0.2 E1\nG1 X0.2 Y1.8 E1\n"
        ";TYPE:Support material interface\nG1 X0.2 Y0.2 Z1.8\n"
        "G1 X1.8 Y0.2 E1\nG1 X0.2 Y1.8 E1\n"
    )
    report = geometry.inspect_contacts(source, code)
    assert report["status"] == "projection_only"
    assert report["target_samples"] == 5000
    assert 0 < report["near_interface"] <= report["near_support"]


def test_archive_existing_sweep_requires_matching_source(tmp_path, monkeypatch):
    import pytest

    root = Path(__file__).parents[3] / "integrations/printbay-gateway"
    monkeypatch.syspath_prepend(str(root))
    archive = importlib.import_module("archive_sweep")
    source = tmp_path / "part.stl"
    source.write_bytes(b"source geometry")
    rows = []
    for key, label, _, _ in archive.VARIANTS:
        folder = tmp_path / key
        (folder / "output").mkdir(parents=True)
        (folder / "orca.log").write_text("log")
        (folder / "output" / "part.gcode").write_text(
            f"; generated by OrcaSlicer 2.5.0\nG1 X1 E1\n; {label}\n"
        )
        for kind in ("machine", "process", "filament"):
            (folder / (kind + ".json")).write_text(json.dumps({"name": kind}))
        rows.append(
            {
                "name": key,
                "state": "review_required",
                "slice_seconds": 1,
                "profile_sha256": "a" * 64,
                "warnings": ["floating regions"],
                "estimates": {"print_time": "1m"},
                "support_mm3": 0,
                "metrics": {"moves": {"wall": 1}},
            }
        )
    report = {"source_sha256": hashlib.sha256(source.read_bytes()).hexdigest(), "candidates": rows}
    (tmp_path / "report.json").write_text(json.dumps(report))
    work = tmp_path / "work"
    work.mkdir()
    items = archive.prepare(source, tmp_path, work)
    assert [p.name for p, _, _ in items] == [
        "part.standard.gcode",
        "part.tree.gcode",
        "part.snug.gcode",
    ]
    assert all(m["source_sha256"] == report["source_sha256"] for _, m, _ in items)
    assert all(m["gcode_sha256"] == archive.digest(p) for p, m, _ in items)
    source.write_bytes(b"different")
    with pytest.raises(ValueError, match="Source differs"):
        archive.prepare(source, tmp_path, work)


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
    assert db.execute("SELECT state FROM jobs WHERE sha=?", (sha,)).fetchone()[0] == "slicing_v3"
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
        assert jobs[0]["source"]["model_id"] == models[0]["id"]
        assert jobs[0]["source"]["revision_id"]
        assert jobs[0]["gcode"]["filename"] == "part.gcode"
        assert jobs[0]["profiles"]["machine"] == "Neptune Observatory"
        assert "printbay-gateway:" not in str(jobs)
        assert not client.get("/api/printbay/jobs?q=missing").json()["items"]
        stage = client.post(f"/api/fabrication/artifacts/{code_sha}/stage")
        assert stage.status_code == 200
        staged = client.get("/api/fabrication/staging/queue").json()["items"][0]
        assert staged["gateway_sources"] == [
            {
                "sha256": source_sha,
                "filename": "part.stl",
                "process": "Balanced",
                "profile_sha256": "a" * 64,
            }
        ]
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


def test_support_projection_distinguishes_model_origin_and_interface(tmp_path):
    from mks_wifi_bridge.support_analysis import inspect_support

    code = tmp_path / "part.gcode"
    code.write_text(
        "; filament_diameter = 1.75\n; support_top_z_distance = 0.2\n"
        "; support_bottom_z_distance = 0.2\nG90\nM83\n"
        ";TYPE:Outer wall\nG1 Z0.2\nG1 X2 E1\n"
        ";TYPE:Support interface\n;HEIGHT:0.2\nG1 Z0.6\nG1 X0 E1\n"
        ";TYPE:Bridge\nG1 Z1.0\nG1 X2 E1\n"
    )
    report = inspect_support(code)
    assert report["layer_count"] == report["interface_layer_count"] == 1
    layer = report["layers"][0]
    assert layer["origin"] == "model_surface_candidate"
    assert layer["model_below_projection_mm2"] > 0
    assert layer["model_above_projection_mm2"] > 0
    assert 2.4 < layer["volume_mm3"] < 2.41


def test_gateway_qualification_roundtrip(monkeypatch):
    from mks_wifi_bridge.gateway_provenance import decode

    root = Path(__file__).parents[3] / "integrations/printbay-gateway"
    monkeypatch.syspath_prepend(str(root))
    delivery = importlib.import_module("delivery")
    qualification = {
        "version": "2",
        "candidate": "tree",
        "settings": {"enable_support": "1", "support_on_build_plate_only": "0"},
        "layers": 3,
        "interface_layers": 1,
        "min_z": 0.2,
        "max_z": 0.6,
        "volume_mm3": 1.2,
        "coverage": "projected_review_required",
        "model_origin_candidates": 0,
        "underside_candidates": 1,
        "alternatives": [
            {"name": "standard", "state": "failed", "error": "empty layers"},
            {"name": "tree", "state": "sliced"},
            {"name": "snug", "state": "sliced"},
        ],
    }
    manifest = {
        "original_filename": "part.stl",
        "source_sha256": "a" * 64,
        "gcode_filename": "part.tree.gcode",
        "gcode_sha256": "b" * 64,
        "profiles": {"machine": "Neptune", "process": "Print Bay Tree", "filament": "PLA"},
        "profile_sha256": "c" * 64,
        "orca_version": "OrcaSlicer-2.5",
        "slice_seconds": 2,
        "estimates": {},
        "warnings": ["Inspect supports"],
        "qualification": qualification,
    }
    uri = delivery.slice_uri(manifest)
    assert len(uri) < 2048
    assert decode(uri, "b" * 64) == manifest
    qualification["precision"] = {
        "family": "precision-labels",
        "version": "3",
        "lettering": "review_required",
        "contact": {
            "status": "projection_only",
            "samples": 5000,
            "target_samples": 20,
            "near_support": 3,
            "near_interface": 2,
        },
        "surface": {"status": "forward_relief_candidate", "offset_mm": 0.18},
    }
    assert decode(delivery.slice_uri(manifest), "b" * 64) == manifest
    qualification["precision"]["version"] = "4"
    assert decode(delivery.slice_uri(manifest), "b" * 64) == manifest
    qualification["precision"]["contact"]["near_interface"] = 4
    with pytest.raises(ValueError, match="qualification"):
        decode(delivery.slice_uri(manifest), "b" * 64)
    del qualification["precision"]
    qualification["layers"] = -1
    with pytest.raises(ValueError, match="qualification"):
        decode(delivery.slice_uri(manifest), "b" * 64)


def test_independent_candidates_recover_empty_layer_failure(tmp_path, monkeypatch):
    root = Path(__file__).parents[3] / "integrations/printbay-gateway"
    monkeypatch.syspath_prepend(str(root))
    gateway = importlib.import_module("gateway")
    db = gateway.database(tmp_path / "state")
    source = tmp_path / "part.stl"
    source.write_bytes(b"solid part\nendsolid part\n")
    sha = gateway.enqueue(db, tmp_path / "state", source, "macos_quarantine_sharingd")
    with db:
        db.execute(
            "UPDATE jobs SET pipeline_version=1,state='failed',error=? WHERE sha=?",
            ("SliceFailure: The object has empty layers between 5.2 and 5.8", sha),
        )
    gateway.recover_pipeline(db)
    gateway.recover_pipeline(db)
    assert db.execute("SELECT state,pipeline_version FROM jobs").fetchone()[:] == ("queued_v3", 3)
    assert db.execute("SELECT count(*) FROM job_events").fetchone()[0] == 1

    calls, sent = [], []

    def slice_one(_source, run, names):
        label = next(iter(names))
        calls.append(label)
        if label != "tree":
            return [{"name": label, "state": "failed", "error": "empty layers"}]
        folder = run / label
        folder.mkdir()
        (folder / "support-report.json").write_text("{}")
        code = folder / "part.gcode"
        code.write_text("G1 X1 E1\n")
        return [
            {
                "name": label,
                "state": "sliced",
                "path": code,
                "details": {
                    "profiles": {
                        k: {"name": v}
                        for k, v in {
                            "machine": "Neptune",
                            "process": "Print Bay Tree",
                            "filament": "PLA",
                        }.items()
                    },
                    "qualification": {"candidate": "tree"},
                    "warnings": ["review"],
                },
            }
        ]

    def send(path, uri):
        sent.append(uri)
        return {"gallery": "models_registered", "gateway_link": {"state": "linked"}}

    monkeypatch.setattr(gateway, "slice_alternatives", slice_one)
    monkeypatch.setattr(gateway.delivery, "send", send)
    monkeypatch.setattr(gateway.delivery, "slice_uri", lambda _: "candidate")
    assert gateway.work_one(db, tmp_path / "state")
    assert calls == ["standard", "tree", "snug"]
    assert len(sent) == 2
    assert db.execute("SELECT state FROM jobs").fetchone()[0] == "archived_review_required"
    assert db.execute("SELECT count(*) FROM job_candidates").fetchone()[0] == 3
    assert not gateway.work_one(db, tmp_path / "state")
    db.close()


def test_precision_reconciliation_preserves_history_and_runs_once(tmp_path, monkeypatch):
    root = Path(__file__).parents[3] / "integrations/printbay-gateway"
    monkeypatch.syspath_prepend(str(root))
    gateway = importlib.import_module("gateway")
    source = tmp_path / "coupon.stl"
    source.write_bytes(b"solid coupon\nendsolid coupon\n")
    state = tmp_path / "state"
    db = gateway.database(state)
    sha = gateway.enqueue(db, state, source, "explicit_operator", "precision-labels", "0.08")
    output = state / "jobs" / sha / "old.gcode"
    output.write_text("; layer_height = 0.2\n; wall_generator = classic\nG1 X1 E1\n")
    manifest = json.dumps({"gcode_sha256": hashlib.sha256(output.read_bytes()).hexdigest()})
    with db:
        db.execute("UPDATE jobs SET state='archived_review_required' WHERE sha=?", (sha,))
        db.execute(
            "INSERT INTO job_candidates(sha,name,state,filename,manifest) VALUES(?,?,?,?,?)",
            (sha, "standard", "sliced", output.name, manifest),
        )
    assert gateway.reconcile_precision(db, state)
    assert output.exists()
    assert db.execute("SELECT state FROM jobs WHERE sha=?", (sha,)).fetchone()[0] == "queued_v3"
    assert db.execute("SELECT count(*) FROM slice_history WHERE sha=?", (sha,)).fetchone()[0] == 1
    with db:
        db.execute("UPDATE jobs SET state='archived_review_required' WHERE sha=?", (sha,))
        db.execute(
            "INSERT INTO job_candidates(sha,name,state,filename,manifest) VALUES(?,?,?,?,?)",
            (sha, "standard", "sliced", output.name, manifest),
        )
    assert not gateway.reconcile_precision(db, state)
    db.close()


@pytest.mark.parametrize(
    "status,permanent", [(422, True), (401, True), (408, False), (429, False), (503, False)]
)
def test_delivery_rejection_classification(tmp_path, monkeypatch, status, permanent):
    root = Path(__file__).parents[3] / "integrations/printbay-gateway"
    monkeypatch.syspath_prepend(str(root))
    delivery = importlib.import_module("delivery")
    path = tmp_path / "test.gcode"
    path.write_text("G1 X1 E1\n")
    monkeypatch.setattr(delivery.keychain, "get", lambda: "test")

    def reject(*args, **kwargs):
        raise ValueError(f"Canonical ingestion rejected transfer (HTTP {status})")

    monkeypatch.setattr(delivery, "forward", reject)
    with pytest.raises(ValueError) as error:
        delivery.send(path, "test")
    assert isinstance(error.value, delivery.PermanentDeliveryError) == permanent


def test_historical_slice_audit_uses_embedded_settings(tmp_path, monkeypatch):
    root = Path(__file__).parents[3]
    monkeypatch.syspath_prepend(str(root / "scripts"))
    audit = importlib.import_module("audit_printbay_slices")
    code = tmp_path / "part.gcode"
    code.write_text("; layer_height = 0.2\n; wall_generator = classic\nG1 X1 E1\n")
    assert audit.assess(code, "0.08", "arachne")["status"] == "incorrectly_classified"
    code.write_text("; layer_height = 0.08\n; wall_generator = arachne\n")
    assert audit.assess(code, "0.08", "arachne")["status"] == "matches_requested"
    code.write_text("G1 X1 E1\n")
    assert audit.assess(code, "0.08", "arachne")["status"] == "unverified"
