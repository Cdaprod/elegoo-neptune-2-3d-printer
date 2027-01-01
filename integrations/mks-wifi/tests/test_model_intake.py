"""Exercise archive, candidate library, previews and original retrieval without a printer."""

import hashlib
import io
from zipfile import ZipFile

import pytest
from fastapi.testclient import TestClient
from test_observatory import make_service
from test_slicer_library import project

from mks_wifi_bridge.motion_timeline import MotionTimeline
from mks_wifi_bridge.observatory import create_app


def package(members):
    output = io.BytesIO()
    with ZipFile(output, "w") as archive:
        for name, data in members.items():
            archive.writestr(name, data)
    return output.getvalue()


@pytest.mark.parametrize(
    ("filename", "raw", "preview"),
    [
        (
            "part.stl",
            b"solid p\nfacet normal 0 0 1\nouter loop\nvertex 0 0 0\n"
            b"vertex 1 0 0\nvertex 0 1 0\nendloop\nendfacet\nendsolid p\n",
            True,
        ),
        ("part.obj", b"v 0 0 0\nv 1 0 0\nv 0 1 0\nf -3 -2 -1\n", True),
        (
            "part.step",
            b"ISO-10303-21;\nHEADER;\nFILE_NAME('part','date');\nENDSEC;\nEND-ISO-10303-21;\n",
            False,
        ),
        ("part.stp", b"ISO-10303-21;\nEND-ISO-10303-21;", False),
        (
            "part.FCStd",
            package(
                {"Document.xml": "<Document><Objects><Object name='Body'/></Objects></Document>"}
            ),
            False,
        ),
    ],
)
def test_original_candidate_and_retrieval(tmp_path, monkeypatch, filename, raw, preview):
    monkeypatch.setenv("NEPTUNE_INGESTION_TOKEN", "scoped-" + "x" * 32)
    app = create_app(
        make_service(), auth_token="operator", timeline=MotionTimeline(tmp_path / "ledger.sqlite")
    )
    sha = hashlib.sha256(raw).hexdigest()
    scoped = {
        "X-Api-Key": "scoped-" + "x" * 32,
        "Content-Type": "application/octet-stream",
        "X-Content-SHA256": sha,
        "X-Artifact-Provider": "native_airdrop",
    }
    operator = {"Authorization": "Bearer operator"}
    with TestClient(app) as client:
        for _ in range(2):
            response = client.post(
                "/api/fabrication/ingest",
                params={"filename": filename},
                content=raw,
                headers=scoped,
            )
            assert response.status_code == 200, response.text
            receipt = response.json()
            assert receipt["gallery"] == "models_registered"
            assert receipt["model_processing"]["state"] == "complete"
            assert not any(
                receipt[k] for k in ("printing", "selected", "staged", "printer_command_sent")
            )
        models = client.get("/api/model-registry/models", headers=operator).json()["items"]
        assert len(models) == 1 and models[0]["identity_state"] == "candidate"
        assert models[0]["id"] == receipt["model_processing"]["model_id"]
        original = client.get(f"/api/fabrication/artifacts/{sha}/original", headers=operator)
        assert original.content == raw
        if preview:
            surface = client.get(f"/api/model-registry/artifacts/{sha}/geometry", headers=operator)
            assert surface.status_code == 200 and surface.json()["stats"]["rendered_triangles"] == 1
            image = client.get(f"/api/model-registry/artifacts/{sha}/thumbnail", headers=operator)
            assert image.content.startswith(b"\x89PNG")
        else:
            assert (
                client.get(
                    f"/api/model-registry/artifacts/{sha}/geometry", headers=operator
                ).status_code
                == 404
            )
        assert client.get("/api/fabrication/staging/queue", headers=operator).json()["items"] == []


def test_unsliced_3mf_registers_bodies_without_executables(tmp_path, monkeypatch):
    path = tmp_path / "part.3mf"
    project(path)
    with ZipFile(path, "a") as archive:
        archive.writestr("[Content_Types].xml", "<Types/>")
    raw = path.read_bytes()
    monkeypatch.setenv("NEPTUNE_INGESTION_TOKEN", "scoped-" + "x" * 32)
    app = create_app(
        make_service(), auth_token="operator", timeline=MotionTimeline(tmp_path / "ledger.sqlite")
    )
    headers = {
        "X-Api-Key": "scoped-" + "x" * 32,
        "Content-Type": "application/octet-stream",
        "X-Content-SHA256": hashlib.sha256(raw).hexdigest(),
        "X-Artifact-Provider": "lilbitdrop",
    }
    with TestClient(app) as client:
        response = client.post(
            "/api/fabrication/ingest?filename=part.3mf", content=raw, headers=headers
        )
        assert response.status_code == 200, response.text
        receipt = response.json()
        assert receipt["gallery"] == "models_registered", receipt
        assert receipt["project_processing"]["executables"] == []
        assert (
            client.get(
                "/api/fabrication/artifacts/" + receipt["sha256"] + "/original",
                headers={"Authorization": "Bearer operator"},
            ).content
            == raw
        )


def test_existing_archive_backfill_requires_operator_and_is_idempotent(tmp_path):
    app = create_app(
        make_service(), auth_token="operator", timeline=MotionTimeline(tmp_path / "ledger.sqlite")
    )
    operator = {"Authorization": "Bearer operator"}
    raw = b"v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n"
    with TestClient(app, client=("198.51.100.8", 5000)) as client:
        response = client.post(
            "/api/fabrication/ingest?filename=old.obj&artifact_kind=manufacturing_geometry",
            content=raw,
            headers={**operator, "Content-Type": "application/octet-stream"},
        )
        assert response.status_code == 200
        assert response.json()["gallery"] == "not_confirmed"
        endpoint = "/api/model-registry/intake/backfill"
        assert (
            client.post(endpoint, json={"confirmation": "REGISTER ARCHIVED MODELS"}).status_code
            == 401
        )
        assert client.post(endpoint, headers=operator, json={}).status_code == 422
        confirmation = {"confirmation": "REGISTER ARCHIVED MODELS"}
        result = client.post(endpoint, headers=operator, json=confirmation).json()
        assert result["items"][0]["state"] == "complete"
        assert result["next"] is None
        assert client.post(endpoint, headers=operator, json=confirmation).json()["items"] == []
        assert len(client.get("/api/model-registry/models", headers=operator).json()["items"]) == 1
