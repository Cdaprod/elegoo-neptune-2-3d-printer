"""Scoped archive receipts and protocol adapters share canonical storage."""

import hashlib
import importlib.util
import json
import socket
import threading
import time
from pathlib import Path
from urllib.request import Request, urlopen

import uvicorn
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
            client.post(
                endpoint, content=content, headers={**upload, "X-Api-Key": "bad"}
            ).status_code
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
            client.get(prefix + "/receipts/" + body["receipt_id"], headers=headers).json()["sha256"]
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
            client.post(
                endpoint, content=content, headers={**upload, "Content-Length": "1"}
            ).status_code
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


def test_ios_receiver_forwards_to_real_canonical_http_api(tmp_path, monkeypatch):
    token = "scoped-" + "x" * 32
    receiver_token = "receiver-" + "y" * 32
    monkeypatch.setenv("NEPTUNE_INGESTION_TOKEN", token)
    app = create_app(
        make_service(),
        timeline=MotionTimeline(tmp_path / "ledger.sqlite"),
    )
    scripts = Path(__file__).parents[3] / "integrations/lilbitdrop"

    def load(name):
        spec = importlib.util.spec_from_file_location(name, scripts / (name + ".py"))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    receiver = load("receiver")
    bridge = load("ios_share")
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(16)
        port = listener.getsockname()[1]
        api = uvicorn.Server(uvicorn.Config(app, lifespan="off", log_level="error"))
        api_thread = threading.Thread(target=api.run, kwargs={"sockets": [listener]}, daemon=True)
        api_thread.start()
        handoff = receiver.Receiver(
            ("127.0.0.1", 0), tmp_path / "incoming", receiver_token, token, port
        )
        gateway = bridge.ShareServer(("127.0.0.1", 0), receiver_token, handoff.server_port)
        threads = [
            threading.Thread(target=service.serve_forever, daemon=True)
            for service in (handoff, gateway)
        ]
        for thread in threads:
            thread.start()
        try:
            deadline = time.monotonic() + 10
            while not api.started and time.monotonic() < deadline:
                time.sleep(0.02)
            assert api.started
            raw = b"v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n"
            request = Request(
                f"http://127.0.0.1:{gateway.server_port}/share?filename=mesh.obj",
                data=raw,
                headers={
                    "Authorization": "Bearer " + receiver_token,
                    "Content-Type": "application/octet-stream",
                },
                method="POST",
            )
            with urlopen(request, timeout=10) as response:
                result = json.load(response)
            assert result["status"] == "archived"
            assert result["sha256"] == hashlib.sha256(raw).hexdigest()
            assert result["artifact_kind"] == "manufacturing_geometry"
            assert result["gallery"] == "models_registered"
            assert result["transport"] == "ios-share"
            assert not result["printing"]
            native_path = Path(__file__).parents[3] / "integrations/native-airdrop/submit.py"
            spec = importlib.util.spec_from_file_location("native_submit", native_path)
            native = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(native)
            spool = tmp_path / "spool"
            spool.mkdir(mode=0o700)
            (spool / "mesh.obj").write_bytes(raw)
            token_file = tmp_path / "ingestion-token"
            token_file.write_text(token)
            token_file.chmod(0o600)
            air = native.submit(spool, "mesh.obj", token_file, port)
            assert air["sha256"] == result["sha256"]
            assert air["receipt_id"] != result["receipt_id"]
            native_lookup = Request(
                f"http://127.0.0.1:{port}/api/fabrication/ingestion/receipts/" + air["receipt_id"],
                headers={"X-Api-Key": token},
            )
            with urlopen(native_lookup, timeout=10) as response:
                native_receipt = json.load(response)
            assert (
                native_receipt["model_processing"]["model_id"]
                == result["model_processing"]["model_id"]
            )
            assert native_receipt["gallery"] == "models_registered"
            assert not native_receipt["printer_command_sent"]
            assert not list(handoff.completed.iterdir())
            assert not list(handoff.partial.iterdir())
            lookup = Request(
                f"http://127.0.0.1:{port}/api/fabrication/ingestion/receipts/"
                + result["receipt_id"],
                headers={"X-Api-Key": token},
            )
            with urlopen(lookup, timeout=10) as response:
                assert json.load(response)["sha256"] == result["sha256"]
        finally:
            for service in (gateway, handoff):
                service.shutdown()
                service.server_close()
            for thread in threads:
                thread.join(timeout=2)
            api.should_exit = True
            api_thread.join(timeout=5)
