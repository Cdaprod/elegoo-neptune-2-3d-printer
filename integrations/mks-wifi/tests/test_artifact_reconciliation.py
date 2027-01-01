import sqlite3
from unittest.mock import patch

from mks_wifi_bridge.artifact_reconciliation import Reconciler, applicable, observe_settings


class Archive:
    def __init__(self, root):
        self.root = root
        (root / "derivatives").mkdir()
        self.path = root / "test.sqlite"
        with self.db() as db:
            db.executescript("""
                CREATE TABLE fabrication_artifacts(
                    sha256 TEXT,filename TEXT,metadata TEXT DEFAULT '{}');
                CREATE TABLE artifact_custody(sha256 TEXT,archived INTEGER,artifact_kind TEXT);
                CREATE TABLE model_representations(sha256 TEXT,active INTEGER);
                CREATE TABLE artifact_provenance(sha256 TEXT,provider TEXT);
                CREATE TABLE slicer_projects(sha256 TEXT,processor TEXT,manifest TEXT);
            """)
            for i, name in enumerate(("a.stl", "b.3mf", "c.step", "d.gcode"), 1):
                sha = str(i) * 64
                db.execute(
                    "INSERT INTO fabrication_artifacts(sha256,filename) VALUES(?,?)", (sha, name)
                )
                db.execute("INSERT INTO artifact_custody VALUES(?,1,?)", (sha, "test"))

    def db(self):
        db = sqlite3.connect(self.path)
        db.row_factory = sqlite3.Row
        return db


def test_inventory_batches_database_reads(tmp_path):
    archive = Archive(tmp_path)
    reconciler = Reconciler(archive)
    with patch.object(archive, "db", wraps=archive.db) as connections:
        inventory = reconciler.audit()
    assert len(inventory) == 4
    assert connections.call_count == 1


def test_inventory_and_idempotent_schedule(tmp_path):
    archive = Archive(tmp_path)
    reconcile = Reconciler(archive)
    items = reconcile.audit()
    assert len(items) == 4
    assert reconcile.audit("1" * 64) == [items[0]]
    assert reconcile.audit("f" * 64) == []
    assert items[1]["project_processing"] == "explicit_processing_required"
    assert items[2]["preview"] == "native_cad_renderer_unavailable"
    assert applicable("a.step") == ()
    assert applicable("a.gco") == ("slice_settings", "toolpath", "toolpath_thumbnail")
    reconcile.schedule()
    reconcile.schedule()
    with archive.db() as db:
        assert db.execute("SELECT count(*) FROM derivative_reconciliation").fetchone()[0] == 9


def test_failure_is_terminal_for_invalid_geometry(tmp_path):
    archive = Archive(tmp_path)
    reconcile = Reconciler(archive)
    reconcile.schedule()
    with patch.object(archive, "verified", side_effect=ValueError("bad hash"), create=True):
        assert reconcile.step()
    with archive.db() as db:
        row = db.execute("SELECT * FROM derivative_reconciliation WHERE state='failed'").fetchone()
        assert row["attempts"] == 1
        assert row["error"] == "bad hash"


def test_worker_restart_recovers_running_job_and_bounds_retries(tmp_path):
    import asyncio

    archive = Archive(tmp_path)
    reconciler = Reconciler(archive)
    reconciler.schedule()
    with archive.db() as db:
        row = db.execute("SELECT sha,kind FROM derivative_reconciliation LIMIT 1").fetchone()
        identity = (row["sha"], row["kind"])
        db.execute("UPDATE derivative_reconciliation SET state='complete'")
        db.execute(
            "UPDATE derivative_reconciliation SET state='running' WHERE sha=? AND kind=?", identity
        )

    async def restart():
        with patch("mks_wifi_bridge.artifact_reconciliation.background_ready", return_value=False):
            worker = asyncio.create_task(reconciler.run())
            await asyncio.sleep(0.05)
            worker.cancel()
            try:
                await worker
            except asyncio.CancelledError:
                pass

    asyncio.run(restart())
    with archive.db() as db:
        assert (
            db.execute(
                "SELECT state FROM derivative_reconciliation WHERE sha=? AND kind=?", identity
            ).fetchone()[0]
            == "pending"
        )
    with patch.object(archive, "verified", side_effect=OSError("temporary"), create=True):
        for expected in ("retry", "retry", "failed"):
            with archive.db() as db:
                db.execute("UPDATE derivative_reconciliation SET next_at=0")
            assert reconciler.step()
            with archive.db() as db:
                assert (
                    db.execute(
                        "SELECT state FROM derivative_reconciliation WHERE sha=? AND kind=?",
                        identity,
                    ).fetchone()[0]
                    == expected
                )
        assert not reconciler.step()


def test_project_plate_inventory_identifies_geometry(tmp_path):
    import json

    from mks_wifi_bridge.slicer_library import VERSION

    archive = Archive(tmp_path)
    with archive.db() as db:
        db.execute(
            "INSERT INTO slicer_projects VALUES(?,?,?)",
            ("2" * 64, VERSION, json.dumps({"plates": [{"id": "1", "sha256": "1" * 64}]})),
        )
    plate = Reconciler(archive).audit("2" * 64)[0]["plates"][0]
    assert plate == {"id": "1", "geometry_sha256": "1" * 64, "archived": True}


def test_eviction_does_not_schedule_an_endless_rebuild(tmp_path):
    archive = Archive(tmp_path)
    reconcile = Reconciler(archive)
    reconcile.schedule()
    with archive.db() as db:
        db.execute("UPDATE derivative_reconciliation SET state='complete'")
        db.execute(
            "UPDATE derivative_reconciliation SET state='failed' WHERE kind='source_integrity'"
        )
    reconcile.schedule()
    with archive.db() as db:
        assert (
            db.execute(
                "SELECT count(*) FROM derivative_reconciliation WHERE state='evicted'"
            ).fetchone()[0]
            == 5
        )
    assert not reconcile.step()


def test_canonical_intake_generates_previews_and_registers_once(tmp_path):
    from io import BytesIO
    from types import SimpleNamespace

    from mks_wifi_bridge.fabrication_archive import FabricationArchive
    from mks_wifi_bridge.fabrication_ingestion import ArtifactSubmission, FabricationIngestion
    from mks_wifi_bridge.model_registry import ModelRegistry

    archive = FabricationArchive(SimpleNamespace(path=str(tmp_path / "ledger.sqlite")))
    ModelRegistry(archive)
    ingest = FabricationIngestion(archive)
    stl = (
        b"solid tri\nfacet normal 0 0 1\nouter loop\nvertex 0 0 0\n"
        b"vertex 10 0 0\nvertex 0 10 0\nendloop\nendfacet\nendsolid tri\n"
    )
    gcode = b"G90\nM83\nG0 X0 Y0 Z0.2\nG1 X10 E1 F12000\n"
    for name, data, kind in (
        ("tri.stl", stl, "manufacturing_geometry"),
        ("tri.gcode", gcode, "execution_gcode"),
    ):
        ingest.submit(ArtifactSubmission(name, "http", "test:" + name, kind), BytesIO(data))
    reconcile = Reconciler(archive)
    reconcile.schedule()
    for _ in range(10):
        if not reconcile.step():
            break
    reconcile.schedule()
    assert not reconcile.step()
    with archive.db() as db:
        states = [r[0] for r in db.execute("SELECT state FROM derivative_reconciliation")]
        assert states == ["complete"] * 8
        assert db.execute("SELECT count(*) FROM model_representations").fetchone()[0] == 1


def test_reconciliation_route_precedes_collection_route(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from test_observatory import make_service

    from mks_wifi_bridge.motion_timeline import MotionTimeline
    from mks_wifi_bridge.observatory import create_app

    token = "reconciliation-test-" + "x" * 32
    monkeypatch.setenv("NEPTUNE_OBSERVATORY_TOKEN", token)
    app = create_app(make_service(), timeline=MotionTimeline(tmp_path / "ledger.sqlite"))
    with TestClient(app) as client:
        response = client.get(
            "/api/fabrication/reconciliation?limit=200",
            headers={"Authorization": "Bearer " + token},
        )
        assert response.status_code == 200
        assert response.json() == {"items": [], "next": None}
        headers = {"Authorization": "Bearer " + token}
        status = client.get("/api/fabrication/reconciliation/status", headers=headers)
        assert status.status_code == 200 and status.json()["assets"] == 0
        assert (
            client.get("/api/fabrication/reconciliation/" + "f" * 64, headers=headers).status_code
            == 404
        )
        assert (
            client.get("/api/fabrication/reconciliation/invalid", headers=headers).status_code
            == 422
        )


def test_effective_settings_are_read_from_bytes_not_profile_name(tmp_path):
    path = tmp_path / "precision.gcode"
    path.write_text("; layer_height = 0.20\n; wall_generator = classic\n")
    metadata = {
        "gateway_slice_claims": [
            {"qualification": {"settings": {"layer_height": "0.08", "wall_generator": "arachne"}}}
        ]
    }
    result = observe_settings(path, metadata)
    assert result["status"] == "incorrectly_classified"
    assert result["mismatch"] == ["layer_height", "wall_generator"]
    path.write_text("; layer_height = 0.080\n; wall_generator = Arachne\n")
    assert observe_settings(path, metadata)["status"] == "matches_requested"
    assert observe_settings(path, {})["status"] == "unverified"


def test_preview_single_flight_survives_cancelled_client():
    import asyncio
    import threading

    from mks_wifi_bridge.preview_jobs import render

    started, finish = threading.Event(), threading.Event()
    calls = []

    def work():
        calls.append(1)
        started.set()
        assert finish.wait(5)
        return "geometry"

    async def exercise():
        first = asyncio.create_task(render(work, key=("test", "same")))
        await asyncio.to_thread(started.wait, 5)
        second = asyncio.create_task(render(work, key=("test", "same")))
        await asyncio.sleep(0)
        first.cancel()
        try:
            await first
        except asyncio.CancelledError:
            pass
        finish.set()
        assert await second == "geometry"

    asyncio.run(exercise())
    assert calls == [1]


def test_cached_kiosk_requests_do_not_starve_background_work(tmp_path, monkeypatch):
    import asyncio

    from mks_wifi_bridge import preview_jobs

    monkeypatch.setattr(preview_jobs, "available_memory", lambda: 2 * 1024**3)
    monkeypatch.setattr(preview_jobs.os, "getloadavg", lambda: (0.1, 0.1, 0.1))

    async def exercise():
        for _ in range(5):
            assert await preview_jobs.render(lambda: b"cached", key=("thumbnail", "same"))
        assert preview_jobs.background_ready(tmp_path)

    asyncio.run(exercise())


def test_preview_concurrency_is_bounded_and_recovers():
    import threading

    import pytest

    from mks_wifi_bridge.preview_jobs import PreviewBusy, _submit

    release = threading.Event()

    def work():
        assert release.wait(5)
        return "preview"

    first = _submit(("test", "first"), work, (), False)
    second = _submit(("test", "second"), work, (), False)
    completed = [threading.Event(), threading.Event()]
    first.add_done_callback(lambda _: completed[0].set())
    second.add_done_callback(lambda _: completed[1].set())
    try:
        with pytest.raises(PreviewBusy):
            _submit(("test", "third"), work, (), False)
    finally:
        release.set()
    assert first.result(timeout=5) == second.result(timeout=5) == "preview"
    assert all(event.wait(5) for event in completed)
    third = _submit(("test", "third"), lambda: "recovered", (), False)
    assert third.result(timeout=5) == "recovered"


def test_active_preview_does_not_starve_integrity_checks(tmp_path, monkeypatch):
    import threading

    from mks_wifi_bridge import preview_jobs

    monkeypatch.setattr(preview_jobs, "available_memory", lambda: 2 * 1024**3)
    monkeypatch.setattr(preview_jobs.os, "getloadavg", lambda: (0.1, 0.1, 0.1))
    archive = Archive(tmp_path)
    reconciler = Reconciler(archive)
    reconciler.schedule()
    release = threading.Event()
    preview = preview_jobs._submit(("test", "held"), lambda: release.wait(5), (), False)
    try:
        assert not preview_jobs.background_ready(tmp_path)
        assert preview_jobs.background_ready(tmp_path, allow_interactive=True)
        with patch.object(archive, "verified", side_effect=ValueError("fixture"), create=True):
            assert reconciler.step(allow_previews=False)
        with archive.db() as db:
            row = db.execute(
                "SELECT kind FROM derivative_reconciliation WHERE state='failed'"
            ).fetchone()
            assert row[0] in {"source_integrity", "slice_settings"}
    finally:
        release.set()
        preview.result(timeout=5)


def test_calibration_observations_require_exact_link_and_preserve_photo(tmp_path, monkeypatch):
    import hashlib
    from io import BytesIO

    from fastapi.testclient import TestClient
    from PIL import Image
    from test_observatory import make_service

    from mks_wifi_bridge import calibration_records
    from mks_wifi_bridge.fabrication_archive import FabricationArchive
    from mks_wifi_bridge.fabrication_ingestion import ArtifactSubmission, FabricationIngestion
    from mks_wifi_bridge.motion_timeline import MotionTimeline
    from mks_wifi_bridge.observatory import create_app

    token = "calibration-test-" + "x" * 32
    monkeypatch.setenv("NEPTUNE_OBSERVATORY_TOKEN", token)
    timeline = MotionTimeline(tmp_path / "ledger.sqlite")
    app = create_app(make_service(), timeline=timeline, bind_host="0.0.0.0")
    archive = FabricationArchive(timeline)
    source_path = tmp_path / "source.stl"
    source_path.write_bytes(b"calibration source fixture")
    code_path = tmp_path / "coupon.gcode"
    code_path.write_text("; layer_height = 0.08\n; wall_generator = arachne\nG1 X1 E1\n")
    source = FabricationIngestion(archive).submit_path(
        source_path,
        ArtifactSubmission("source.stl", "http", "test:source", "manufacturing_geometry"),
    )
    code = archive.ingest(code_path)
    monkeypatch.setattr(calibration_records, "CALIBRATION_SOURCES", {source})
    with archive.db() as db:
        db.execute("INSERT INTO artifact_relationships VALUES(?,?,'derived_from')", (code, source))
    image = BytesIO()
    Image.new("RGB", (4, 4)).save(image, "PNG")
    headers = {"Authorization": "Bearer " + token}
    with TestClient(app) as client:
        base = "/api/fabrication/calibration/" + code
        assert client.get(base).status_code == 401
        info = client.get(base, headers=headers).json()
        assert info["source_sha256"] == source
        assert info["effective_settings"]["observed"]["layer_height"] == "0.08"
        photo = client.post(base + "/photos", content=image.getvalue(), headers=headers)
        assert photo.status_code == 200
        digest = hashlib.sha256(image.getvalue()).hexdigest()
        assert photo.json()["sha256"] == digest
        record = {
            "measurements": {"base_x_mm": [80.01, 80.02]},
            "instrument_resolution_mm": 0.01,
            "legibility": "clear",
            "paint_fill": "",
            "fit": "",
            "notes": "",
            "photo_sha256": [digest],
        }
        assert client.post(base, json=record, headers=headers).status_code == 200
        assert len(client.get(base, headers=headers).json()["records"]) == 1
        record["photo_sha256"] = ["f" * 64]
        assert client.post(base, json=record, headers=headers).status_code == 422
