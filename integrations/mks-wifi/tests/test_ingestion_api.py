"""Scoped archive receipts and protocol adapters share canonical storage."""

import hashlib

from fastapi.testclient import TestClient
from test_observatory import make_service

from mks_wifi_bridge.motion_timeline import MotionTimeline
from mks_wifi_bridge.observatory import create_app


def test_scoped_intake_receipts_and_operator_isolation(tmp_path, monkeypatch):
    token = "scoped-" + "x" * 32
    monkeypatch.setenv("NEPTUNE_INGESTION_TOKEN", token)
    app = create_app(
        make_service(),
        auth_token="operator-only",
        timeline=MotionTimeline(tmp_path / "ledger.sqlite"),
    )
    headers = {"X-Api-Key": token}
    prefix = "/api/fabrication/ingestion"
    endpoint = "/api/fabrication/ingest?filename=part.gcode"
    content = b"G90\nG1 X10 E1\n"
    sha = hashlib.sha256(content).hexdigest()
    upload = {
        **headers,
        "Content-Type": "application/octet-stream",
        "X-Content-SHA256": sha,
        "X-Artifact-Provider": "lilbitdrop",
        "X-Artifact-Source": "lilbitdrop:ios-share:part.gcode",
    }
    with TestClient(app, client=("198.51.100.8", 5000)) as client:
        assert client.get(prefix + "/capabilities").status_code == 401
        caps = client.get(prefix + "/capabilities", headers=headers).json()
        assert ".3mf" in caps["formats"]["slicer_project"]
        assert caps["archive_only"] and caps["sha256_required"]
        assert client.get("/api/fabrication/history", headers=headers).status_code == 401
        assert client.post(endpoint, content=content).status_code == 401
        assert (
            client.post(endpoint, content=content, headers={**upload, "X-Api-Key": "bad"})
            .status_code
            == 401
        )
        first = client.post(endpoint, content=content, headers=upload)
        assert first.status_code == 200
        body = first.json()
        assert body["sha256"] == sha and body["canonical_archive"] == "verified"
        assert body["processing"] == body["gallery"] == "not_confirmed"
        assert not body["printing"] and not body["printer_command_sent"]
        assert (
            client.post(endpoint, content=content, headers=upload).json()["receipt_id"]
            == body["receipt_id"]
        )
        assert (
            client.get(prefix + "/receipts/" + body["receipt_id"], headers=headers)
            .json()["sha256"]
            == sha
        )
        second = client.post(
            "/api/files/local",
            headers=headers,
            files={"file": ("part.gcode", content)},
        ).json()
        assert second["sha256"] == sha and second["receipt_id"] != body["receipt_id"]
        assert not second["staged"] and not second["printing"]
        assert (
            client.post(
                endpoint,
                content=content,
                headers={**upload, "X-Content-SHA256": "0" * 64},
            ).status_code
            == 422
        )
        assert (
            client.post(
                "/api/fabrication/ingest?filename=part.py", content=content, headers=upload
            ).status_code
            == 422
        )
        assert (
            client.post(
                "/api/fabrication/ingest?filename=fake.3mf", content=content, headers=upload
            ).status_code
            == 422
        )
        assert (
            client.post(endpoint, content=content, headers={**upload, "Content-Length": "1"})
            .status_code
            == 413
        )
        operator = {"Authorization": "Bearer operator-only"}
        assert client.get("/api/fabrication/staging/queue", headers=operator).json()["items"] == []
        original = client.get(f"/api/fabrication/artifacts/{sha}/original", headers=operator)
        assert original.content == content


def test_scope_disabled_and_legacy_publisher_compatible(tmp_path, monkeypatch):
    monkeypatch.delenv("NEPTUNE_INGESTION_TOKEN", raising=False)
    app = create_app(make_service(), timeline=MotionTimeline(tmp_path / "legacy.sqlite"))
    with TestClient(app) as client:
        assert client.get("/api/fabrication/ingestion/capabilities").status_code == 503
        response = client.post(
            "/api/fabrication/ingest?filename=part.gcode",
            content=b"G90\n",
            headers={
                "Content-Type": "application/octet-stream",
                "X-Artifact-Provider": "engineering_publication",
            },
        )
        assert response.status_code == 200 and response.json()["archived"]
