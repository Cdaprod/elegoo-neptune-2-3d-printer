"""Archive invariants without physical printer activity."""

import hashlib
import sqlite3
from types import SimpleNamespace

import pytest

from mks_wifi_bridge.fabrication_archive import FabricationArchive


def archive(tmp_path):
    timeline = SimpleNamespace(path=str(tmp_path / "timeline.sqlite"))
    with sqlite3.connect(timeline.path) as db:
        db.executescript("""CREATE TABLE gcode_files(id TEXT,sha256 TEXT);
        CREATE TABLE print_sessions(id TEXT PRIMARY KEY,filename TEXT,started_at TEXT,ended_at TEXT,
        state TEXT,progress REAL,file_id TEXT,source TEXT);""")
    return FabricationArchive(timeline)


def test_deduplication_source_removal_restart_and_independent_staging(tmp_path):
    store = archive(tmp_path)
    source = tmp_path / "part.gcode"
    source.write_text("G90\nM82\nG1 X0 Y0 Z.2\nG1 X10 E1\n")
    sha = store.ingest(source)
    inode = store.verified(sha).stat().st_ino
    assert store.ingest(source) == sha
    assert store.verified(sha).stat().st_ino == inode
    source.unlink()
    store = FabricationArchive(store.timeline)
    assert store.verified(sha).read_text().startswith("G90")
    assert len(store.collection("unprinted")["items"]) == 1
    with store.db() as db:
        db.execute("INSERT INTO gcode_files VALUES(?,?)", ("g", sha))
        for identity, state in [("one", "failed"), ("two", "cancelled")]:
            db.execute(
                "INSERT INTO print_sessions VALUES(?,?,?,?,?,?,?,?)",
                (identity, "part.gcode", "2026-01-01", "2026-01-02", state, 20, "g", "observed"),
            )
    for identity in ("one", "two"):
        store.link_execution(identity, sha, "operator_supplied", "unknown")
    first = store.stage_again("one")
    second = store.stage_again("one")
    assert first["id"] != second["id"]
    assert first["physical_execution"] is False
    assert not store.collection("unprinted")["items"]
    page = store.collection("history", limit=1)
    following = store.collection("history", before=page["next"], limit=1)
    assert page["items"][0]["id"] != following["items"][0]["id"]
    assert {page["items"][0]["state"], following["items"][0]["state"]} == {"failed", "cancelled"}
    store.verified(sha).write_text("corrupt")
    with pytest.raises(ValueError, match="integrity"):
        store.stage_again("one")


def test_same_filename_is_not_identity_and_metadata_does_not_invent_geometry(tmp_path):
    store = archive(tmp_path)
    source = tmp_path / "same.gcode"
    source.write_text("; first")
    first = store.ingest(source)
    source.write_text("; second")
    assert store.ingest(source) != first
    with store.db() as db:
        db.execute(
            "INSERT INTO print_sessions VALUES(?,?,?,?,?,?,?,?)",
            ("unknown", "same.gcode", "2026-01-01", None, "unknown", None, None, "observed"),
        )
    row = store.collection("history")["items"][0]
    assert row["sha256"] is None and not row["bytes_available"]
    with pytest.raises(ValueError):
        store.stage_again("unknown")


def test_blob_gcode_gets_verified_renderer_alias_without_copying_original(tmp_path):
    store = archive(tmp_path)
    source = tmp_path / "part.gcode"
    source.write_text("G90\nM82\nG1 X0 Y0 Z0.2\nG1 X10 E1\n")
    sha = store.ingest(source)
    canonical = store.verified(sha)
    canonical_blob = canonical.with_suffix(".blob")
    canonical.rename(canonical_blob)
    inode = canonical_blob.stat().st_ino

    renderer_source = store.preview_source(sha)

    assert renderer_source.suffix == ".gcode"
    assert renderer_source.stat().st_ino == inode
    assert hashlib.sha256(canonical_blob.read_bytes()).hexdigest() == sha
    geometry = store.previews.geometry(renderer_source.relative_to(store.root).as_posix())
    assert geometry["stats"]["extrusion_segments"] == 1


def test_execution_link_survives_geometry_cache_eviction(tmp_path):
    store = archive(tmp_path)
    source = tmp_path / "part.gcode"
    source.write_text("G1 X10 E1")
    sha = store.ingest(source)
    with store.db() as db:
        db.execute("INSERT INTO gcode_files VALUES(?,?)", ("g", sha))
        db.execute(
            "INSERT INTO print_sessions VALUES(?,?,?,?,?,?,?,?)",
            ("historic", "part.gcode", "2000-01-01", "2000-01-02", "failed", 5, "g", "observed"),
        )
    store.link_execution("historic", sha, "operator_supplied", "unknown")
    store.collection("history")
    with store.db() as db:
        db.execute("UPDATE print_sessions SET file_id=NULL")
        db.execute("DELETE FROM gcode_files")
    assert store.collection("history")["items"][0]["sha256"] == sha
    assert store.stage_again("historic")["sha256"] == sha


def test_source_neutral_ingestion_deduplicates_bytes_and_preserves_provenance(tmp_path):
    from io import BytesIO

    from mks_wifi_bridge.fabrication_ingestion import ArtifactSubmission, FabricationIngestion

    store = archive(tmp_path)
    service = FabricationIngestion(store)
    content = b"G90\nG1 X10 E1\n"
    identities = []
    for provider, uri in [("removable", "/card/part.gcode"), ("wireless_handoff", "drop:42")]:
        submission = ArtifactSubmission("part.gcode", provider, uri)
        identities.append(service.submit(submission, BytesIO(content)))
        assert service.submit(submission, BytesIO(content)) == identities[-1]
    assert identities[0] == identities[1]
    with store.db() as db:
        assert db.execute("SELECT count(*) FROM fabrication_artifacts").fetchone()[0] == 1
        assert db.execute("SELECT count(*) FROM artifact_provenance").fetchone()[0] == 2
        assert db.execute("SELECT count(*) FROM artifact_stages").fetchone()[0] == 0
    assert len(list(store.root.glob("*.gcode"))) == 1
    with pytest.raises(ValueError):
        service.submit(
            ArtifactSubmission("part.step", "http", "upload:part.step", "design"), BytesIO(content)
        )
    assert not list(store.root.glob(".ingest-*"))


def test_http_ingestion_is_archive_only_and_enforces_origin(tmp_path):
    from fastapi.testclient import TestClient
    from test_observatory import make_service

    from mks_wifi_bridge.motion_timeline import MotionTimeline
    from mks_wifi_bridge.observatory import create_app

    app = create_app(make_service(), timeline=MotionTimeline(tmp_path / "api.sqlite"))
    with TestClient(app) as client:
        headers = {"Content-Type": "application/octet-stream"}
        result = client.post(
            "/api/fabrication/ingest?filename=part.gcode",
            content=b"G90\nG1 X10 E1",
            headers=headers,
        )
        assert result.status_code == 200
        assert result.json()["archived"] and not result.json()["printer_command_sent"]
        assert (
            client.post(
                "/api/fabrication/ingest?filename=part.gcode",
                content=b"G90",
                headers={**headers, "Origin": "http://evil.example"},
            ).status_code
            == 403
        )
        assert (
            client.post(
                "/api/fabrication/ingest?filename=../part.gcode", content=b"G90", headers=headers
            ).status_code
            == 422
        )


def test_expected_digest_rejection_never_publishes_artifact(tmp_path):
    from io import BytesIO

    from mks_wifi_bridge.fabrication_ingestion import ArtifactSubmission, FabricationIngestion

    store = archive(tmp_path)
    with pytest.raises(ValueError, match="SHA-256"):
        FabricationIngestion(store).submit(
            ArtifactSubmission("bad.gcode", "http", "upload:bad", expected_sha256="0" * 64),
            BytesIO(b"wrong contents"),
        )
    assert not list(store.root.glob("*.gcode"))
    with store.db() as db:
        assert db.execute("SELECT count(*) FROM fabrication_artifacts").fetchone()[0] == 0


def test_printer_sd_discovery_never_matches_filename_and_size(tmp_path):
    store = archive(tmp_path)
    source = tmp_path / "PART.GCO"
    source.write_bytes(b"G1 X10 E1")
    sha = store.ingest(source, "removable_media")
    entry = {"name": "PART.GCO", "kind": "file", "size_bytes": source.stat().st_size}
    store.observe_discovery([entry])
    row = store.collection("discovered")["items"][0]
    assert row["sha256"] is None
    assert row["lifecycle"]["identity"] == "discovered_not_archived"
    assert row["lifecycle"]["execution"] == "no_recorded_executions"
    store.observe_discovery(
        [{**entry, "verified_sha256": sha, "identity_evidence": "verified_content_snapshot"}]
    )
    row = store.collection("discovered")["items"][0]
    assert row["sha256"] == sha and row["lifecycle"]["archive"] == "archived"
    store.observe_discovery([], available=False)
    source.unlink()
    row = store.collection("discovered")["items"][0]
    assert row["lifecycle"]["discovery"] == "unavailable"
    assert row["lifecycle"]["archive"] == "archived"
    assert store.verified(sha).is_file()


def test_backup_restore_preserves_originals_and_execution_identity(tmp_path):
    from mks_wifi_bridge.archive_backup import backup, restore

    store = archive(tmp_path)
    source = tmp_path / "source.gcode"
    source.write_bytes(b"G90\nG1 X10 E1")
    sha = store.ingest(source)
    with store.db() as db:
        db.execute("INSERT INTO gcode_files VALUES(?,?)", ("g", sha))
        db.execute(
            "INSERT INTO print_sessions VALUES(?,?,?,?,?,?,?,?)",
            ("old", "source.gcode", "2000", "2001", "failed", 10, "g", "printer_sd"),
        )
    store.link_execution("old", sha, "operator_supplied", "native_sd")
    store.collection("history")
    path = tmp_path / "backup.tar.gz"
    backup(store.timeline.path, path)
    source.unlink()
    target = tmp_path / "restored"
    restore(path, target)
    restored = FabricationArchive(type(store.timeline)(path=str(target / "ledger.sqlite")))
    assert restored.verified(sha).read_bytes() == b"G90\nG1 X10 E1"
    assert restored.collection("history")["items"][0]["id"] == "old"
    assert restored.collection("history")["items"][0]["state"] == "failed"
    with pytest.raises(ValueError):
        restore(path, target)


def test_legacy_filename_association_is_not_verified_execution_identity(tmp_path):
    store = archive(tmp_path)
    source = tmp_path / "same.gcode"
    source.write_bytes(b"G1 X20 E1")
    sha = store.ingest(source)
    with store.db() as db:
        db.execute("INSERT INTO gcode_files VALUES(?,?)", ("guessed_by_name", sha))
        db.execute(
            "INSERT INTO print_sessions VALUES(?,?,?,?,?,?,?,?)",
            (
                "native",
                "same.gcode",
                "2000",
                "2001",
                "unknown",
                None,
                "guessed_by_name",
                "printer_sd",
            ),
        )
    row = store.collection("history")["items"][0]
    assert row["sha256"] is None
    assert row["lifecycle"]["execution"] == "unknown"
    with pytest.raises(ValueError):
        store.stage_again("native")
    store.link_execution("native", sha, "operator_supplied", "native_sd")
    row = store.collection("history")["items"][0]
    assert row["identity_evidence"] == "operator_supplied"
    assert row["execution_transport"] == "native_sd"


def test_print_bay_archive_delivery_is_confirmed_profile_checked_and_receive_only(
    tmp_path, monkeypatch
):
    from fastapi.testclient import TestClient
    from test_observatory import make_service

    import mks_wifi_bridge.observatory as module
    from mks_wifi_bridge.motion_timeline import MotionTimeline

    monkeypatch.setenv("NEPTUNE_HMI_IMPORT_ENABLED", "true")
    calls = []

    async def get(endpoint):
        calls.append(endpoint)
        if endpoint == "/api/connection":
            return {"current": {"state": "Operational", "port": "/dev/ttyUSB-printer"}}
        if endpoint == "/api/files/local":
            return {
                "files": [
                    {
                        "name": uploads[-1][0],
                        "hash": hashlib.sha1(uploads[-1][1]).hexdigest(),
                    }
                ]
            }
        assert endpoint == "/api/printerprofiles"
        return {
            "profiles": {
                "current": {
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

    reads = []

    async def read_local_file(name):
        reads.append(name)
        return next(data for filename, data in uploads if filename == name)

    backend = SimpleNamespace(
        get=get, read_local_file=read_local_file, base_url="http://octoprint", api_key="test-only"
    )
    timeline = MotionTimeline(tmp_path / "bay.sqlite")
    store = FabricationArchive(timeline)
    source = tmp_path / "plate.gcode"
    source.write_bytes(b"G90\nM82\nG1 X0 Y0 Z0.2\nG1 X10 Y10 E1\n")
    sha = store.ingest(source)
    uploads = []

    def upload(base, key, name, data):
        uploads.append((name, data))
        return {"status": "imported", "filename": name, "selected": False, "print_started": False}

    monkeypatch.setattr(module, "upload_local_gcode", upload)
    client = TestClient(module.create_app(make_service(backend=backend), timeline=timeline))
    stage = client.post(f"/api/fabrication/artifacts/{sha}/stage").json()
    endpoint = f"/api/fabrication/staging/{stage['id']}/deliver"
    assert client.post(endpoint, json={}).status_code == 422
    assert not uploads
    assert (
        client.post(f"/api/fabrication/artifacts/{sha}/stage?transport=native_sd").status_code
        == 423
    )
    confirmation = {"confirmation": "DELIVER " + stage["id"], "compatibility_acknowledged": True}
    result = client.post(endpoint, json=confirmation)
    assert result.status_code == 200 and result.json()["print_started"] is False
    assert len(uploads) == 1 and uploads[0][1] == source.read_bytes()
    assert calls == ["/api/connection", "/api/printerprofiles"]
    assert reads == [uploads[0][0]]
    assert client.post(endpoint, json=confirmation).status_code == 409
    assert len(uploads) == 1
    foreign = tmp_path / "Neptune-compatible-name.gcode"
    foreign.write_bytes(b"; printer_model = MK3S\nG90\nM82\nG1 X0 Y0 Z0.2\nG1 X10 Y10 E1\n")
    foreign_sha = store.ingest(foreign)
    foreign_stage = client.post(f"/api/fabrication/artifacts/{foreign_sha}/stage").json()
    blocked = client.post(
        f"/api/fabrication/staging/{foreign_stage['id']}/deliver",
        json={"confirmation": "DELIVER " + foreign_stage["id"], "compatibility_acknowledged": True},
    )
    assert blocked.status_code == 409 and "another printer" in blocked.json()["detail"]
    assert len(uploads) == 1


def test_print_start_requires_verified_stage_and_explicit_operator_confirmation(
    tmp_path, monkeypatch
):
    from fastapi.testclient import TestClient
    from test_observatory import make_service

    import mks_wifi_bridge.observatory as module
    from mks_wifi_bridge.motion_timeline import MotionTimeline

    monkeypatch.setenv("NEPTUNE_HMI_IMPORT_ENABLED", "true")
    monkeypatch.setenv("NEPTUNE_OCTOPRINT_CONTROLS_ENABLED", "true")
    timeline = MotionTimeline(tmp_path / "start.sqlite")
    store = FabricationArchive(timeline)
    source = tmp_path / "verified.gcode"
    source.write_bytes(b"G90\nG1 X10 Y10 E1\n")
    sha = store.ingest(source)
    calls = []
    delivered_name = "a" * 32 + ".gcode"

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
            return {
                "files": [
                    {
                        "name": delivered_name,
                        "hash": hashlib.sha1(source.read_bytes()).hexdigest(),
                    }
                ]
            }
        return {"state": {"flags": {"operational": True}}, "temperature": {}}

    async def start_local_file(filename):
        calls.append(filename)
        return {"accepted": True}

    async def read_local_file(filename):
        assert filename == delivered_name
        return source.read_bytes()

    backend = SimpleNamespace(
        get=get,
        read_local_file=read_local_file,
        start_local_file=start_local_file,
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
            "data_age_seconds": 0.5,
            "telemetry": {"printer_state": {"value": "idle"}},
        },
    )
    with TestClient(module.create_app(service, timeline=timeline)) as client:
        stage = client.post(f"/api/fabrication/artifacts/{sha}/stage").json()
        endpoint = f"/api/fabrication/staging/{stage['id']}/start"
        assert client.post(endpoint, json={}).status_code == 422
        assert (
            client.post(endpoint, json={"confirmation": "START " + stage["id"]}).status_code == 409
        )
        assert not calls
        with store.db() as db:
            db.execute(
                "UPDATE artifact_stages SET status='delivered_octoprint_local',"
                "delivered_filename=? WHERE id=?",
                (delivered_name, stage["id"]),
            )
        unavailable = client.post(
            endpoint,
            json={
                "confirmation": "START " + stage["id"],
                "inspection": {"enabled": True, "after_layer": 1},
            },
        )
        assert unavailable.status_code == 409
        assert not calls
        with store.db() as db:
            assert (
                db.execute(
                    "SELECT status FROM artifact_stages WHERE id=?", (stage["id"],)
                ).fetchone()[0]
                == "delivered_octoprint_local"
            )
        result = client.post(endpoint, json={"confirmation": "START " + stage["id"]})
        assert result.status_code == 200, result.text
        assert result.json()["accepted"]
        assert not result.json()["verified_complete"]
        assert calls == [delivered_name]
        assert (
            client.post(endpoint, json={"confirmation": "START " + stage["id"]}).status_code == 409
        )
        assert calls == [delivered_name]
        with store.db() as db:
            assert (
                db.execute(
                    "SELECT status FROM artifact_stages WHERE id=?", (stage["id"],)
                ).fetchone()[0]
                == "print_start_requested"
            )


def test_quality_is_append_only_and_never_rewrites_machine_outcome(tmp_path):
    store = archive(tmp_path)
    with store.db() as db:
        db.execute(
            "INSERT INTO print_sessions VALUES(?,?,?,?,?,?,?,?)",
            ("failed", "unknown.gcode", "2000", "2001", "failed", None, None, "printer_sd"),
        )
    first = store.assess_quality("failed", "accepted", "Usable despite interrupted final travel")
    second = store.assess_quality("failed", "rejected", "Later inspection found separation")
    assert first["id"] != second["id"]
    detail = store.execution_detail("failed")
    assert detail["execution"]["state"] == "failed"
    assert len(detail["quality_assessments"]) == 2
    assert all(row["source"] == "operator_supplied" for row in detail["quality_assessments"])
    assert detail["execution"]["sha256"] is None


def test_external_history_import_is_idempotent_and_does_not_guess_artifact(tmp_path):
    store = archive(tmp_path)
    record = {
        "id": "octoprint-42",
        "filename": "same.gcode",
        "state": "failed",
        "started_at": "2026-01-01T10:00:00+00:00",
        "ended_at": None,
    }
    assert store.import_execution_history([record]) == 1
    store.import_execution_history([record])
    rows = store.collection("history")["items"]
    assert len(rows) == 1 and rows[0]["sha256"] is None
    assert rows[0]["state"] == "failed"
    store.import_execution_history([{**record, "id": "octoprint-43", "started_at": "unknown"}])
    assert len(store.collection("history")["items"]) == 2


def test_native_sd_snapshot_does_not_invent_plate_from_filename(tmp_path):
    store = archive(tmp_path)
    source = tmp_path / "plate-2.gcode"
    source.write_text("G90\\nG1 X10")
    sha = store.ingest(source)
    with store.db() as db:
        db.execute(
            "INSERT INTO print_sessions VALUES(?,?,?,?,?,?,?,?)",
            ("sd", source.name, "2026-01-01", None, "unknown", None, None, "observed"),
        )
    store.link_execution("sd", sha, "native_sd_verified_snapshot", "native_sd")
    assert store.execution_detail("sd")["plate_sources"] == []
    assert store.stage_again("sd")["physical_execution"] is False


def test_preparation_atomic_resolution(tmp_path, monkeypatch):
    import json
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from mks_wifi_bridge.fabrication_ingestion import ArtifactSubmission, FabricationIngestion

    store = archive(tmp_path)
    package = tmp_path / "part.3mf"
    package.write_bytes(b"package fixture")
    sha = FabricationIngestion(store).submit_path(
        package,
        ArtifactSubmission(package.name, "local", str(package), artifact_kind="slicer_project"),
    )
    executables = {}
    for plate in ("1", "2"):
        source = tmp_path / ("plate_" + plate + ".gcode")
        source.write_text("G90\nG1 X" + plate + " E1\n")
        executable = store.ingest(source)
        executables[plate] = executable
        with store.db() as db:
            db.execute(
                "UPDATE fabrication_artifacts SET metadata=? WHERE sha256=?",
                (
                    json.dumps(
                        {
                            "slicer_package_sources": [
                                {
                                    "source_sha256": sha,
                                    "plate": plate,
                                    "member": "Metadata/plate_" + plate + ".gcode",
                                }
                            ]
                        }
                    ),
                    executable,
                ),
            )
            db.execute(
                "INSERT INTO artifact_relationships VALUES(?,?,?)",
                (executable, sha, "derived_from"),
            )
    first = store.prepare_package(sha)
    assert first["physical_execution"] is False
    before = store.package_preparations()
    assert store.prepare_package(sha) == first
    assert store.package_preparations() == before
    assert len(before) == 1
    assert not store.stages()
    store = FabricationArchive(store.timeline)
    assert store.package_preparations() == before
    with pytest.raises(ValueError, match="no unique archived executable"):
        store.resolve_preparation(sha, "3")
    assert store.package_preparations() == before
    assert not store.stages()
    original = store._stage_slicer_submission

    def fail_after_stage(*args):
        original(*args)
        raise ValueError("injected failure")

    monkeypatch.setattr(store, "_stage_slicer_submission", fail_after_stage)
    with pytest.raises(ValueError, match="injected failure"):
        store.resolve_preparation(sha, "1")
    assert len(store.package_preparations()) == 1
    assert not store.stages()
    monkeypatch.setattr(store, "_stage_slicer_submission", original)
    barrier = Barrier(2)

    def resolve(plate):
        barrier.wait(timeout=5)
        try:
            return store.resolve_preparation(sha, plate)
        except ValueError as exc:
            assert "no longer exists" in str(exc)
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(resolve, ("1", "2")))
    winners = [result for result in results if result is not None]
    assert len(winners) == 1
    assert winners[0]["physical_execution"] is False
    assert len(store.stages()) == 1
    assert store.stages()[0]["id"] == winners[0]["id"]
    assert not store.package_preparations()
    stage = store.stages()[0]
    assert stage["package_sha"] == sha
    assert stage["plate_id"] in executables
    assert stage["sha256"] == executables[stage["plate_id"]]
    assert stage["member"] == "Metadata/plate_" + stage["plate_id"] + ".gcode"
    assert stage["status"] == "staged_requires_compatibility_confirmation"
    with pytest.raises(ValueError, match="no longer exists"):
        store.resolve_preparation(sha, stage["plate_id"])
    assert len(store.stages()) == 1
    # A reused older stage must remain addressable beyond the recent queue limit.
    with store.db() as db:
        db.executemany(
            "INSERT INTO artifact_stages(id,sha256,created_at,status) VALUES(?,?,?,?)",
            [
                (f"{i:032x}", stage["sha256"], "2099-01-01T00:00:00Z", stage["status"])
                for i in range(101)
            ],
        )
    assert stage["id"] not in {item["id"] for item in store.stages()}
    assert stage["id"] in {item["id"] for item in store.stages(stage["id"])}
