"""Regression tests: OctoPrint is the only printer I/O owner in OctoPrint mode."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from fastapi.testclient import TestClient

from mks_wifi_bridge.motion_timeline import MotionTimeline
from mks_wifi_bridge.observatory import PrinterService, create_app
from mks_wifi_bridge.octoprint_backend import OctoPrintBackend, OctoPrintError


def test_terminal_evidence_read_is_bounded_and_preserves_reference(monkeypatch):
    backend = OctoPrintBackend("http://octoprint:80", "test-secret")
    calls = []

    def read(path):
        calls.append(path)
        return {"connection_epoch": "c", "reference_epoch": "r", "homed_axes_acknowledged": ["x"]}

    monkeypatch.setattr(backend, "_get_sync", read)
    result = asyncio.run(backend.get("/api/plugin/neptune_terminal?limit=500"))
    assert result["reference_epoch"] == "r"
    for path in (
        "/api/plugin/neptune_terminal?limit=501",
        "/api/plugin/neptune_terminal?limit=0",
        "/api/plugin/neptune_terminal?limit=1&other=1",
    ):
        with pytest.raises(ValueError, match="Unrecognized"):
            asyncio.run(backend.get(path))
    assert calls == ["/api/plugin/neptune_terminal?limit=500"]


class StubBackend(OctoPrintBackend):
    def __init__(self) -> None:
        super().__init__("http://octoprint:80", "test-secret")
        self.calls: list[str] = []
        self.disconnected = False
        self.refreshes = 0

    def _refresh_sd_sync(self) -> None:
        self.refreshes += 1

    async def get(self, endpoint: str) -> dict[str, Any]:
        self.calls.append(endpoint)
        if self.disconnected:
            raise OctoPrintError("OctoPrint disconnected")
        if endpoint == "/api/plugin/neptune_layer_inspection":
            raise OctoPrintError("Optional inspection plugin unavailable")
        if endpoint == "/api/version":
            return {"server": "1.11.0"}
        if endpoint == "/api/connection":
            return {"current": {"state": "Operational", "port": "remote://mks:8080"}}
        if endpoint == "/api/printer":
            return {
                "temperature": {
                    "tool0": {"actual": 24.0, "target": 0.0},
                    "bed": {"actual": 23.0, "target": 0.0},
                },
                "state": {"text": "Operational", "flags": {"operational": True}},
            }
        if endpoint == "/api/job":
            return {
                "job": {"file": {"name": "part.gcode", "size": 1234}},
                "progress": {"completion": 0.0, "printTime": 0, "printTimeLeft": None},
            }
        if endpoint == "/api/files":
            return {
                "files": [
                    {"name": "part.gcode", "type": "machinecode", "size": 1234, "origin": "local"},
                    {"name": "sd.gco", "type": "machinecode", "origin": "sdcard"},
                ]
            }
        raise AssertionError(f"Unexpected endpoint {endpoint}")


def forbidden_mks(*args: Any, **kwargs: Any) -> Any:
    raise AssertionError("OctoPrint mode opened a forbidden native MKS connection")


def make_service(backend: StubBackend) -> PrinterService:
    return PrinterService(
        host=backend.host,
        port=backend.port,
        backend=backend,
        client_factory=forbidden_mks,
        sd_reader=forbidden_mks,
        motion_query=forbidden_mks,
        motion_enabled=True,
        motion_query_enabled=True,
        interval=30.0,
    )


def test_backend_reads_realistic_octoprint_status_without_mks_tcp() -> None:
    backend = StubBackend()
    service = make_service(backend)
    result = asyncio.run(service.poll_once())
    assert result["connection"]["connected"] is True
    assert result["connection"]["transport"] == "OctoPrint API"
    assert result["telemetry"]["nozzle_temperature"]["value"] == 24.0
    assert result["telemetry"]["bed_temperature"]["value"] == 23.0
    assert result["telemetry"]["print_active"]["value"] is False
    assert result["telemetry"]["current_file"]["value"] == "part.gcode"
    assert backend.calls == ["/api/connection", "/api/printer", "/api/job"]


def test_octoprint_file_catalog_has_correct_provenance() -> None:
    backend = StubBackend()
    service = make_service(backend)
    result = asyncio.run(service.refresh_sd())
    assert result["source"] == "octoprint_sdcard"
    assert result["entries"] == [
        {
            "name": "sd.gco",
            "kind": "file",
            "size_bytes": None,
            "source": "octoprint_sdcard",
        }
    ]
    assert backend.refreshes == 1
    assert backend.calls == ["/api/files"]


def test_octoprint_failures_are_stale_and_never_fallback_to_mks() -> None:
    backend = StubBackend()
    service = make_service(backend)

    async def check() -> None:
        await service.poll_once()
        backend.disconnected = True
        failed = await service.poll_once()
        assert failed["connection"]["connected"] is False
        assert failed["stale"] is True
        assert failed["last_error"] == "OctoPrint disconnected"
        assert failed["telemetry"]["nozzle_temperature"]["value"] == 24.0

    asyncio.run(check())


def test_dashboard_exposes_octoprint_mode_and_blocks_direct_controls(tmp_path: Any) -> None:
    backend = StubBackend()
    service = make_service(backend)
    app = create_app(
        service,
        bind_host="0.0.0.0",
        auth_token="test-only-observatory-secret",
        control_enabled=True,
        timeline=MotionTimeline(tmp_path / "octoprint.sqlite3"),
    )
    headers = {"Authorization": "Bearer test-only-observatory-secret"}
    with TestClient(app) as client:
        response = client.get("/api/printer/status", headers=headers)
        assert response.status_code == 200
        payload = response.json()
        assert payload["printer_backend"] == "octoprint"
        assert payload["connection"]["transport"] == "OctoPrint API"
        assert payload["print_job"]["source"] == "OctoPrint API telemetry"
        catalog = client.get("/api/control/catalog", headers=headers).json()
        assert catalog["execution_enabled"] is False
        listing = client.get(
            "/api/printer/sdcard", params={"refresh": "true"}, headers=headers
        ).json()
        assert listing["printer_listing_source"] == "octoprint_sdcard"
        arm = client.post(
            "/api/control/arm",
            json={
                "confirmation": "ENABLE OPERATOR MODE",
                "attended": True,
                "no_competing_clients": True,
                "power_switch_reachable": True,
            },
            headers=headers,
        )
        assert arm.status_code == 423
        execute = client.post("/api/control/execute", json={"macro_id": "home_x"}, headers=headers)
        assert execute.status_code == 423
        upload = client.post(
            "/api/printer/sdcard/upload",
            params={"filename": "test.gcode"},
            headers=headers,
        )
        assert upload.status_code == 423
        workflow = client.post(
            "/api/control/workflows",
            json={"macro_id": "filament_change_guided"},
            headers=headers,
        )
        assert workflow.status_code == 423


def test_octoprint_controls_are_opt_in_and_never_use_mks(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    backend = StubBackend()
    operations: list[str] = []

    async def fake_execute(operation: str) -> dict[str, Any]:
        operations.append(operation)
        return {"accepted": True, "operation": operation}

    backend.execute_control = fake_execute  # type: ignore[method-assign]
    service = make_service(backend)
    app = create_app(
        service,
        bind_host="0.0.0.0",
        auth_token="test-only-observatory-secret",
        control_enabled=True,
        timeline=MotionTimeline(tmp_path / "controls.sqlite3"),
    )
    headers = {"Authorization": "Bearer test-only-observatory-secret"}
    payload = {
        "operation": "home_x",
        "confirmation": "CONFIRM HOME_X",
        "attended": True,
        "power_switch_reachable": True,
        "travel_path_clear": True,
    }
    with TestClient(app) as client:
        assert (
            client.post("/api/octoprint/control", json=payload, headers=headers).status_code == 423
        )
        monkeypatch.setenv("NEPTUNE_OCTOPRINT_CONTROLS_ENABLED", "true")
        # TestClient startup polls the stub, so telemetry is already fresh.
        response = client.post("/api/octoprint/control", json=payload, headers=headers)
        assert response.status_code == 200
        assert response.json()["verified_complete"] is False
        assert operations == ["home_x"]
        # Duplicate suppression is automatic; no manual confirmation is required.
        assert (
            client.post(
                "/api/octoprint/control", json={"operation": "home_x"}, headers=headers
            ).status_code
            == 409
        )
        payload["confirmation"] = "CONFIRM HOME_X"
        payload["operation"] = "cancel"
        payload["confirmation"] = "CONFIRM CANCEL"
        assert (
            client.post("/api/octoprint/control", json=payload, headers=headers).status_code == 409
        )
        assert operations == ["home_x"]


def test_octoprint_command_adapter_rejects_unknown_commands() -> None:
    backend = OctoPrintBackend("http://octoprint", "fixture")
    with pytest.raises(ValueError):
        backend._post_sync("/api/printer/command", "M112")


@pytest.mark.parametrize(
    ("url", "key"),
    [
        ("http://octoprint:80/other", "abc"),
        ("http://admin:pass@octoprint:80", "abc"),
        ("ftp://octoprint", "abc"),
        ("http://octoprint:80", ""),
        ("http://octoprint:80?token=bad", "abc"),
    ],
)
def test_octoprint_rejects_unsafe_url_and_missing_key(url: str, key: str) -> None:
    with pytest.raises(ValueError):
        OctoPrintBackend(url, key)


def test_octoprint_rejects_arbitrary_api_paths() -> None:
    backend = OctoPrintBackend("http://octoprint", "fixture")
    with pytest.raises(ValueError):
        asyncio.run(backend.get("/api/printer/command"))


def test_octoprint_print_job_history_normalizes_plugin_records() -> None:
    backend = OctoPrintBackend("http://octoprint", "fixture")
    calls: list[str] = []

    def fake_get(endpoint: str) -> dict[str, Any]:
        calls.append(endpoint)
        return {
            "totalItemCount": 2,
            "allPrintJobs": [
                {
                    "databaseId": 42,
                    "fileName": "benchy.gcode",
                    "printStatusResult": "success",
                    "printStartDateTimeFormatted": "11.11.2026 12:30",
                    "printEndDateTimeFormatted": "11.11.2026 13:45",
                    "duration": 4500,
                    "filamentModels": {"total": {"material": "PLA", "usedWeight": "15.50"}},
                },
                {
                    "databaseId": 43,
                    "fileName": "bracket.gcode",
                    "printStatusResult": "cancel",
                    "printStartDateTimeFormatted": "10.11.2026 09:00",
                    "duration": 180,
                },
            ],
        }

    backend._get_sync = fake_get  # type: ignore[method-assign]
    result = asyncio.run(backend.print_job_history(100))
    assert len(calls) == 1
    assert calls[0].startswith("/plugin/PrintJobHistory/loadPrintJobHistoryByQuery?")
    assert result["total"] == 2
    assert result["sessions"][0]["outcome"] == "reported_completed"
    assert result["sessions"][0]["outcome_verified"] is False
    assert result["sessions"][0]["material"] == "PLA"
    assert result["sessions"][1]["outcome"] == "reported_cancelled"
    with pytest.raises(ValueError):
        asyncio.run(backend.print_job_history(501))


def test_octoprint_history_endpoint_is_authenticated_and_read_only(tmp_path: Any) -> None:
    backend = StubBackend()

    async def fake_history(limit: int) -> dict[str, Any]:
        return {"sessions": [], "total": 0, "returned": 0, "limit": limit}

    backend.print_job_history = fake_history  # type: ignore[method-assign]
    app = create_app(
        make_service(backend),
        bind_host="0.0.0.0",
        auth_token="test-only-observatory-secret",
        timeline=MotionTimeline(tmp_path / "history.sqlite3"),
    )
    with TestClient(app) as client:
        assert client.get("/api/print/history/octoprint").status_code == 401
        headers = {"Authorization": "Bearer test-only-observatory-secret"}
        result = client.get("/api/print/history/octoprint", headers=headers)
        assert result.status_code == 200
        assert result.json()["total"] == 0
        assert (
            client.get("/api/print/history/octoprint?limit=501", headers=headers).status_code == 422
        )


@pytest.mark.parametrize(
    "case", ["verified", "changed_selection", "missing_metadata", "unsafe_path", "modified_file"]
)
def test_active_content_identity_is_optional_and_never_filename_matching(case):
    class ContentBackend(StubBackend):
        async def get(self, endpoint):
            self.calls.append(endpoint)
            if endpoint == "/api/connection":
                return {"current": {"state": "Operational", "port": "/dev/ttyUSB0"}}
            if endpoint == "/api/plugin/neptune_sd_read":
                raise OctoPrintError("Plugin unavailable")
            if endpoint == "/api/printer":
                return {"state": {"flags": {"printing": True}}}
            if endpoint == "/api/job":
                reference = {
                    "name": "part.gcode",
                    "path": "../unsafe.gcode" if case == "unsafe_path" else "part.gcode",
                    "origin": "local",
                    "date": 1,
                }
                if case == "changed_selection" and self.calls.count(endpoint) > 1:
                    reference["date"] = 2
                return {"job": {"file": reference}}
            if endpoint == "/api/files/local/part.gcode":
                if case == "missing_metadata":
                    raise OctoPrintError("Metadata unavailable")
                return {
                    "hash": "a" * 40,
                    "path": "part.gcode",
                    "name": "part.gcode",
                    "date": 2 if case == "modified_file" else 1,
                }
            raise AssertionError(endpoint)

    backend = ContentBackend()
    result = asyncio.run(backend.read_state())
    assert result["print_active"]["value"] is True
    identity = result["content_identity"]
    assert (identity["status"] == "available") == (case == "verified")
    assert all(endpoint.startswith("/api/") for endpoint in backend.calls)


def test_shared_operations_use_octoprint_queue_without_native_connections(monkeypatch, tmp_path):
    from mks_wifi_bridge.executor import OctoPrintCommandTransport

    monkeypatch.setenv("NEPTUNE_OCTOPRINT_CONTROLS_ENABLED", "true")
    monkeypatch.setenv("NEPTUNE_COMMAND_HISTORY_PATH", str(tmp_path / "commands.json"))
    monkeypatch.setenv("NEPTUNE_CAPABILITY_REGISTRY_PATH", str(tmp_path / "registry.json"))
    monkeypatch.setattr("asyncio.open_connection", forbidden_mks)
    backend = StubBackend()
    posts = []
    backend._post_json_sync = lambda endpoint, body: (
        posts.append((endpoint, body)) or {"accepted": True}
    )
    service = make_service(backend)
    app = create_app(
        service, auth_token="test-token", timeline=MotionTimeline(tmp_path / "timeline.db")
    )
    headers = {"Authorization": "Bearer test-token"}
    with TestClient(app) as client:
        # Deterministic fresh cached state. No physical commands or extra client.
        service.telemetry["print_active"] = {"status": "available", "value": False}
        catalog = client.get("/api/control/catalog", headers=headers).json()
        assert catalog["control"]["configured"] is True
        assert catalog["control"]["session_armed"] is True
        assert isinstance(app.state.command_executor.transport_factory(), OctoPrintCommandTransport)
        macro = next(m for m in catalog["macros"] if m["id"] == "motors_enable")
        rejected = client.post(
            "/api/control/execute", json={"macro_id": "motors_enable"}, headers=headers
        )
        assert rejected.status_code in {409, 422}
        assert posts == []
        response = client.post(
            "/api/control/execute",
            json={
                "macro_id": "motors_enable",
                "confirmation": macro["name"],
            },
            headers=headers,
        )
        assert response.status_code == 202, response.text
        import time

        for _ in range(100):
            operation = client.get(
                "/api/control/operations/" + response.json()["id"], headers=headers
            ).json()
            if operation["state"] not in {"running", "queued"}:
                break
            time.sleep(0.01)
        assert operation["state"] == "transport_acknowledged", operation
        assert posts == [("/api/printer/command", {"command": "M17"})]
        assert operation["command_results"][0]["firmware_acknowledged"] is False
        assert operation["physical_completion_confirmed"] is False
        home = next(m for m in catalog["macros"] if m["id"] == "home_x")
        response = client.post(
            "/api/control/execute",
            json={
                "macro_id": "home_x",
                "confirmation": home["name"],
            },
            headers=headers,
        )
        assert response.status_code == 202, response.text
        for _ in range(100):
            operation = client.get(
                "/api/control/operations/" + response.json()["id"], headers=headers
            ).json()
            if operation["state"] not in {"running", "queued"}:
                break
            time.sleep(0.01)
        assert operation["awaiting_operator_observation"] is False
        assert "x" in app.state.command_executor.homed_axes
        assert (
            app.state.command_executor.axis_reference_observations["x"]["kind"]
            == "queued_homing_reference_estimate"
        )
        assert not operation["physical_completion_confirmed"]
        release = next(m for m in catalog["macros"] if m["id"] == "motors_disable")
        response = client.post(
            "/api/control/execute",
            json={
                "macro_id": release["id"],
                "confirmation": release["name"],
            },
            headers=headers,
        )
        assert response.status_code == 202, response.text
        for _ in range(100):
            operation = client.get(
                "/api/control/operations/" + response.json()["id"], headers=headers
            ).json()
            if operation["state"] not in {"running", "queued"}:
                break
            time.sleep(0.01)
        assert not app.state.command_executor.homed_axes
        assert app.state.command_executor.axis_positions_mm["x"] is None
        listing = client.get("/api/printer/sdcard?refresh=true", headers=headers)
        assert listing.status_code == 200
        first_layer = next(m for m in catalog["macros"] if m["id"] == "print_first_layer_sd")
        preview = client.post(
            "/api/control/preview",
            json={"macro_id": first_layer["id"], "parameters": {"filename": "sd.gco"}},
            headers=headers,
        )
        assert preview.status_code == 200, preview.text
        payload = {
            "macro_id": first_layer["id"],
            "parameters": {"filename": "sd.gco"},
            "confirmation": first_layer["name"],
            "attended": True,
            "no_competing_clients": True,
            "power_switch_reachable": True,
        }
        response = client.post("/api/control/execute", json=payload, headers=headers)
        assert response.status_code == 202, response.text
        for _ in range(100):
            operation = client.get(
                "/api/control/operations/" + response.json()["id"], headers=headers
            ).json()
            if operation["state"] not in {"running", "queued"}:
                break
            time.sleep(0.01)
        assert operation["state"] == "transport_acknowledged", operation
        assert posts[-2:] == [
            ("/api/files/sdcard/sd.gco", {"command": "select", "print": False}),
            ("/api/files/sdcard/sd.gco", {"command": "select", "print": True}),
        ]
        assert not operation["physical_completion_confirmed"]
        client.post("/api/control/disarm", headers=headers)
        assert not client.get("/api/control/catalog", headers=headers).json()["control"][
            "session_armed"
        ]


@pytest.mark.parametrize(("server", "storage"), [("1.11.0", "sdcard"), ("2.0.2", "printer")])
def test_fixed_octoprint_transport_sd_job_mapping_and_unknown_outcome(server, storage):
    from mks_wifi_bridge.executor import CommandTransportError, OctoPrintCommandTransport

    backend = StubBackend()
    posts = []
    backend._post_json_sync = lambda endpoint, body: (
        posts.append((endpoint, body)) or {"accepted": True}
    )

    original_get = backend.get

    async def version_get(endpoint):
        return {"server": server} if endpoint == "/api/version" else await original_get(endpoint)

    backend.get = version_get

    async def scenario():
        transport = OctoPrintCommandTransport(backend)
        await transport.connect()
        await transport.send("M23 TEST.gco")
        await transport.send("M24")
        assert posts == [
            ("/api/files/" + storage + "/TEST.gco", {"command": "select", "print": False}),
            ("/api/files/" + storage + "/TEST.gco", {"command": "select", "print": True}),
        ]
        with pytest.raises(CommandTransportError) as invalid:
            await transport.send("M112")
        assert not invalid.value.sent
        with pytest.raises(ValueError):
            await backend.select_sd_file("../secret.gcode")

        def timeout(endpoint, body):
            posts.append((endpoint, body))
            raise TimeoutError()

        backend._post_json_sync = timeout
        with pytest.raises(CommandTransportError) as failed:
            await transport.send("M17")
        assert failed.value.sent
        assert len(posts) == 3  # No automatic retry after ambiguous dispatch.
        await transport.close()

    asyncio.run(scenario())


def test_stage_addressed_local_start_is_explicit_and_validated(monkeypatch):
    backend = OctoPrintBackend("http://octoprint:80", "test-secret")
    calls = []

    def capture(endpoint, payload):
        calls.append((endpoint, payload))
        return {"accepted": True}

    monkeypatch.setattr(backend, "_post_json_sync", capture)
    stage = "a" * 32
    result = asyncio.run(backend.start_local_file(stage + ".gcode"))
    assert result["accepted"] is True
    assert calls == [("/api/files/local/" + stage + ".gcode", {"command": "select", "print": True})]
    with pytest.raises(ValueError):
        asyncio.run(backend.start_local_file("../other.gcode"))
    with pytest.raises(ValueError):
        asyncio.run(backend.start_local_file("arbitrary.gcode"))
    assert len(calls) == 1


def test_inspection_controls_require_exact_attended_local_job(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("NEPTUNE_OCTOPRINT_CONTROLS_ENABLED", "true")
    backend = StubBackend()
    service = make_service(backend)
    operations: list[str] = []
    digest = "a" * 40
    path = "part.gcode"
    job_state = "Printing"
    job_path = path
    original_get = backend.get

    async def fake_get(endpoint: str) -> dict[str, Any]:
        if endpoint == "/api/job":
            return {
                "job": {"file": {"origin": "local", "path": job_path}},
                "state": job_state,
            }
        return await original_get(endpoint)

    async def fake_execute(operation: str) -> dict[str, Any]:
        operations.append(operation)
        return {"accepted": True, "operation": operation}

    app = create_app(
        service,
        bind_host="0.0.0.0",
        auth_token="test-only-observatory-secret",
        control_enabled=True,
        timeline=MotionTimeline(tmp_path / "inspection.sqlite3"),
    )
    headers = {"Authorization": "Bearer test-only-observatory-secret"}
    payload = {
        "operation": "pause",
        "confirmation": "CONFIRM PAUSE",
        "attended": True,
        "power_switch_reachable": True,
        "expected_job": {"path": path, "digest": digest},
    }
    with TestClient(app) as client:
        backend.get = fake_get  # type: ignore[method-assign]
        backend.execute_control = fake_execute  # type: ignore[method-assign]
        service.telemetry["connection_transport"] = "usb"
        service.telemetry["printer_state"] = {"status": "available", "value": "printing"}
        service.telemetry["content_identity"] = {
            "status": "available",
            "value": {
                "algorithm": "sha1",
                "origin": "local",
                "path": path,
                "digest": digest,
            },
        }
        assert (
            client.post(
                "/api/octoprint/control", json={**payload, "attended": False}, headers=headers
            ).status_code
            == 409
        )
        assert (
            client.post(
                "/api/octoprint/control",
                json={**payload, "expected_job": {"path": path, "digest": "b" * 40}},
                headers=headers,
            ).status_code
            == 409
        )
        job_path = "other.gcode"
        assert (
            client.post("/api/octoprint/control", json=payload, headers=headers).status_code == 409
        )
        assert operations == []
        job_path = path
        response = client.post("/api/octoprint/control", json=payload, headers=headers)
        assert response.status_code == 200
        assert response.json()["verified_complete"] is False
        assert operations == ["pause"]
        service.telemetry["printer_state"]["value"] = "paused"
        job_state = "Paused"
        response = client.post(
            "/api/octoprint/control",
            json={**payload, "operation": "resume", "confirmation": "CONFIRM RESUME"},
            headers=headers,
        )
        assert response.status_code == 200
        assert operations == ["pause", "resume"]
        response = client.post(
            "/api/octoprint/control",
            json={**payload, "operation": "cancel", "confirmation": "CONFIRM CANCEL"},
            headers=headers,
        )
        assert response.status_code == 200
        assert response.json()["verified_complete"] is False
        assert operations == ["pause", "resume", "cancel"]
