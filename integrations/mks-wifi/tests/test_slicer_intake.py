"""Actual multipart intake, scoped credentials and non-actuating compatibility."""

import hashlib
import sqlite3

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
        requested = upload(print="true", select="true")
        assert requested.status_code == 201, requested.text
        queued = requested.json()
        assert queued["staged"] and queued["print_request_queued"]
        assert not queued["selected"] and not queued["printing"]
        assert queued["printer_command_sent"] is False
        assert len(queued["stages"]) == 1
        stage = queued["stages"][0]
        assert stage["sha256"] == sha
        assert stage["status"] == "staged_requires_compatibility_confirmation"
        assert upload(print="true").json()["stages"][0]["id"] == stage["id"]
        assert upload(select="true").json()["staged"] is False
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
        stages = client.get("/api/fabrication/staging/queue").json()["items"]
        assert len(stages) == 1 and stages[0]["id"] == stage["id"]
        with sqlite3.connect(tmp_path / "intake.sqlite") as db:
            execution_id, submission_key = db.execute(
                "SELECT source_execution_id,slicer_submission_key "
                "FROM artifact_stages WHERE id=?",
                (stage["id"],),
            ).fetchone()
        assert execution_id is None
        assert submission_key == f"orca:{sha}:{sha}"
        # Scoped ingestion cannot turn a pending job into a physical command.
        assert client.post(
            f"/api/fabrication/staging/{stage['id']}/start",
            headers=headers,
            json={"confirmation": "START " + stage["id"]},
        ).status_code in {401, 403, 423}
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
        # Print on the native Orca preset queues the registered embedded executable.
        queued = client.post(
            "/api/files/local",
            headers=headers,
            files={"file": (source.name, source.read_bytes())},
            data={"print": "true", "select": "true", "plateindex": "1"},
        )
        assert queued.status_code == 201, queued.text
        pending = queued.json()
        assert pending["staged"] and pending["print_request_queued"]
        assert len(pending["stages"]) == 1
        stage = pending["stages"][0]
        assert stage["sha256"] == execution["sha256"]
        assert stage["status"] == "staged_requires_compatibility_confirmation"
        again = client.post(
            "/api/files/local",
            headers=headers,
            files={"file": (source.name, source.read_bytes())},
            data={"print": "true", "plateindex": "1"},
        )
        assert again.status_code == 201
        assert again.json()["stages"][0]["id"] == stage["id"]
        assert len(client.get("/api/fabrication/staging/queue").json()["items"]) == 1
        assert not pending["printing"] and not pending["printer_command_sent"]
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
