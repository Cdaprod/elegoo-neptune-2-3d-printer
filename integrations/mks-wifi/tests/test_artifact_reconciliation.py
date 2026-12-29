import sqlite3
from unittest.mock import patch

from mks_wifi_bridge.artifact_reconciliation import Reconciler, applicable


class Archive:
    def __init__(self, root):
        self.root = root
        (root / "derivatives").mkdir()
        self.path = root / "test.sqlite"
        with self.db() as db:
            db.executescript("""
                CREATE TABLE fabrication_artifacts(sha256 TEXT,filename TEXT);
                CREATE TABLE artifact_custody(sha256 TEXT,archived INTEGER,artifact_kind TEXT);
                CREATE TABLE model_representations(sha256 TEXT,active INTEGER);
                CREATE TABLE artifact_provenance(sha256 TEXT,provider TEXT);
                CREATE TABLE slicer_projects(sha256 TEXT,processor TEXT,manifest TEXT);
            """)
            for i, name in enumerate(("a.stl", "b.3mf", "c.step", "d.gcode"), 1):
                sha = str(i) * 64
                db.execute("INSERT INTO fabrication_artifacts VALUES(?,?)", (sha, name))
                db.execute("INSERT INTO artifact_custody VALUES(?,1,?)", (sha, "test"))

    def db(self):
        db = sqlite3.connect(self.path)
        db.row_factory = sqlite3.Row
        return db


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
    assert applicable("a.gco") == ("toolpath", "toolpath_thumbnail")
    reconcile.schedule()
    reconcile.schedule()
    with archive.db() as db:
        assert db.execute("SELECT count(*) FROM derivative_reconciliation").fetchone()[0] == 4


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
    reconcile.schedule()
    with archive.db() as db:
        assert (
            db.execute(
                "SELECT count(*) FROM derivative_reconciliation WHERE state='evicted'"
            ).fetchone()[0]
            == 4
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
    for _ in range(5):
        if not reconcile.step():
            break
    reconcile.schedule()
    assert not reconcile.step()
    with archive.db() as db:
        states = [r[0] for r in db.execute("SELECT state FROM derivative_reconciliation")]
        assert states == ["complete"] * 5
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
        assert (
            client.get("/api/fabrication/reconciliation/" + "f" * 64, headers=headers).status_code
            == 404
        )
        assert (
            client.get("/api/fabrication/reconciliation/invalid", headers=headers).status_code
            == 422
        )
