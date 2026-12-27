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
        assert upload(print="true", select="true").status_code == 403
        assert upload(select="true").status_code == 403
        assert upload(print="unexpected").status_code == 422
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
        library = client.get("/api/fabrication/library/executables").json()["items"]
        candidate = next(item for item in library if item["sha256"] == execution["sha256"])
        assert candidate["source_packages"] == [
            {
                "source_sha256": result["sha256"],
                "plate": "1",
                "member": "Metadata/plate_1.gcode",
            }
        ]
        assert not result["staged"] and not result["selected"] and not result["printing"]
        assert client.get("/api/fabrication/staging/queue").json()["items"] == []
        # Ingestion credentials cannot select or print, even for a valid plate.
        denied = client.post(
            "/api/files/local",
            headers=headers,
            files={"file": (source.name, source.read_bytes())},
            data={"print": "true", "plateindex": "1"},
        )
        assert denied.status_code == 403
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


def test_partial_bundle_processing_failure_preserves_archive_and_supports_retry(
    tmp_path, monkeypatch
):
    import sqlite3
    from zipfile import ZipFile

    from test_slicer_library import project

    from mks_wifi_bridge import ingestion_api

    monkeypatch.setenv("NEPTUNE_INGESTION_TOKEN", "slicer-scoped-test-token")
    source = tmp_path / "partial.gcode.3mf"
    project(source)
    with ZipFile(source, "a") as package:
        package.writestr("[Content_Types].xml", "<Types/>")
        package.writestr("Metadata/plate_1.gcode", b"G90\nG1 X10 Y10 E1\n")
    payload = source.read_bytes()
    sha = hashlib.sha256(payload).hexdigest()
    timeline = MotionTimeline(tmp_path / "partial.sqlite")
    app = create_app(make_service(), timeline=timeline)
    original_submit = ingestion_api.submit_stream

    def fail_executable(archive, submission, stream):
        if submission.artifact_kind == "execution_gcode":
            raise ValueError("Deliberate embedded toolpath validation failure")
        return original_submit(archive, submission, stream)

    with TestClient(app) as client:
        headers = {"X-Api-Key": "slicer-scoped-test-token"}
        monkeypatch.setattr(ingestion_api, "submit_stream", fail_executable)

        def upload():
            return client.post(
                "/api/files/local",
                headers=headers,
                files={"file": (source.name, payload)},
                data={"print": "false"},
            )

        failed = upload()
        assert failed.status_code == 201, failed.text
        record = failed.json()
        outcome = record["project_processing"]
        assert record["sha256"] == sha
        assert record["canonical_archive"] == "verified"
        assert outcome["state"] == "failed"
        assert outcome["error_type"] == "ValueError"
        assert "Deliberate embedded toolpath" in outcome["reason"]
        assert len(outcome["registered_bodies"]) == 1
        assert outcome["registered_executables"] == []
        assert not record["printing"] and not record["staged"]
        receipt = client.get(
            "/api/fabrication/ingestion/receipts/" + record["receipt_id"], headers=headers
        ).json()
        assert receipt["processing"] == "failed"
        assert receipt["gallery"] == "models_registered"
        assert receipt["canonical_archive"] == "verified"
        assert receipt["project_processing"] == outcome

        # A content-identical retry can finish after the downstream fault is cleared.
        monkeypatch.setattr(ingestion_api, "submit_stream", original_submit)
        retried = upload()
        assert retried.status_code == 201, retried.text
        assert retried.json()["project_processing"]["state"] == "complete"
        assert retried.json()["sha256"] == sha
        assert client.get("/api/fabrication/staging/queue").json()["items"] == []

    with sqlite3.connect(timeline.path) as db:
        assert db.execute("SELECT count(*) FROM models").fetchone()[0] == 1
