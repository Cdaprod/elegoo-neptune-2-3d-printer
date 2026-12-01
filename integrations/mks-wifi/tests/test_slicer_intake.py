"""Actual multipart intake, scoped credentials and non-actuating compatibility."""

import hashlib

from fastapi.testclient import TestClient
from test_observatory import make_service

from mks_wifi_bridge.motion_timeline import MotionTimeline
from mks_wifi_bridge.observatory import create_app


def test_slicer_upload_is_content_addressed_and_never_a_printer_action(tmp_path, monkeypatch):
    monkeypatch.setenv("NEPTUNE_INGESTION_TOKEN", "slicer-scoped-test-token")
    app = create_app(make_service(), timeline=MotionTimeline(tmp_path / "intake.sqlite"))
    with TestClient(app) as client:
        assert client.get("/api/version").status_code == 401
        headers = {"X-Api-Key": "slicer-scoped-test-token"}
        version = client.get("/api/version", headers=headers).json()
        assert version["api"] == "0.1" and "text" not in version
        raw = b"G90\nG1 X10 Y10 E1\n"

        def upload(**fields):
            return client.post(
                "/api/files/local",
                headers=headers,
                files={"file": ("original.gcode", raw, "application/octet-stream")},
                data=fields,
            )

        first = upload(print="false", path="")
        assert first.status_code == 201
        body = first.json()
        sha = hashlib.sha256(raw).hexdigest()
        assert (
            body["sha256"] == sha
            and body["archived"]
            and not body["selected"]
            and not body["staged"]
            and not body["printing"]
        )
        assert upload(print="false").json()["sha256"] == sha
        assert upload(print="true").status_code == 423
        assert upload(select="true").status_code == 423
        assert upload(path="../outside").status_code == 422
        assert upload(plateindex="0").status_code == 422
        assert (
            client.post(
                "/api/files/local",
                headers={**headers, "X-Content-SHA256": "0" * 64},
                files={"file": ("changed.gcode", raw)},
            ).status_code
            == 422
        )
        assert (
            client.post(
                "/api/files/local",
                headers={**headers, "Content-Length": "1"},
                files={"file": ("oversized.gcode", raw)},
            ).status_code
            == 413
        )
        assert (
            client.get(
                "/api/version", headers={**headers, "Origin": "http://unrelated.example"}
            ).status_code
            == 403
        )
        assert client.get("/api/fabrication/staging/queue").json()["items"] == []
        # Slicer credentials cannot access operator history or control interfaces.
        remote = TestClient(app, client=("198.51.100.8", 5000))
        assert remote.get("/api/fabrication/history", headers=headers).status_code == 401


def test_slicer_intake_disabled_without_scoped_token(tmp_path, monkeypatch):
    monkeypatch.delenv("NEPTUNE_INGESTION_TOKEN", raising=False)
    app = create_app(make_service(), timeline=MotionTimeline(tmp_path / "disabled.sqlite"))
    with TestClient(app) as client:
        assert client.get("/api/version").status_code == 503


def test_bundled_project_keeps_geometry_executable_identity_and_retries(tmp_path, monkeypatch):
    from zipfile import ZipFile

    from test_slicer_library import project

    monkeypatch.setenv("NEPTUNE_INGESTION_TOKEN", "slicer-scoped-test-token")
    source = tmp_path / "manufacturing.gcode.3mf"
    project(source)
    gcode = b"G90\nG1 X10 Y10 E1\n"
    with ZipFile(source, "a") as package:
        package.writestr("[Content_Types].xml", "<Types/>")
        package.writestr("Metadata/plate_1.gcode", gcode)
    timeline = MotionTimeline(tmp_path / "bundle.sqlite")
    app = create_app(make_service(), timeline=timeline)
    with TestClient(app) as client:
        headers = {"X-Api-Key": "slicer-scoped-test-token"}

        def upload():
            return client.post(
                "/api/files/local",
                headers=headers,
                files={"file": (source.name, source.read_bytes())},
                data={"print": "false", "plateindex": "1"},
            )

        first = upload()
        assert first.status_code == 201, first.text
        result = first.json()
        processed = result["project_processing"]
        assert processed["state"] == "complete"
        assert processed["bodies"] == 1
        execution = processed["executables"][0]
        assert execution["sha256"] == hashlib.sha256(gcode).hexdigest()
        assert execution["model_revisions"]
        assert result["sha256"] == hashlib.sha256(source.read_bytes()).hexdigest()
        assert upload().json()["project_processing"] == processed
        custody = client.get(
            "/api/fabrication/ingestion/receipts/" + result["receipt_id"], headers=headers
        )
        assert custody.json()["processing"] == "complete"
        assert custody.json()["project_processing"] == processed
        assert not result["staged"] and not result["selected"] and not result["printing"]
        assert client.get("/api/fabrication/staging/queue").json()["items"] == []
        # Immutable representations remain available after the application restarts.
    import sqlite3

    with sqlite3.connect(timeline.path) as db:
        assert db.execute("SELECT count(*) FROM models").fetchone()[0] == 1
        assert (
            db.execute(
                "SELECT count(*) FROM model_representations WHERE sha256=?", (execution["sha256"],)
            ).fetchone()[0]
            == 1
        )
