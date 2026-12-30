import asyncio
import math
import sqlite3
from types import SimpleNamespace

import pytest

from mks_wifi_bridge.nozzle_cleaning import (
    CleaningCancelled,
    CleaningService,
    terminal_modes,
    terminal_units,
    trajectory,
    validate_points,
    validate_segments,
)

LIMITS = {"x": 220, "y": 220, "z": 250}
CONFIG = {
    "points": {
        "approach": {"x": 10, "y": 180, "z": 15},
        "start": {"x": 20, "y": 190, "z": 9},
        "end": {"x": 50, "y": 195, "z": 9},
        "exit": {"x": 55, "y": 180, "z": 16},
    },
    "passes": 2,
    "wipe_mm_s": 5,
    "travel_mm_s": 15,
}


def test_clearance_and_contact_paths_are_distinct_and_bounded():
    current = {"x": 1, "y": 2, "z": 4}
    clearance = trajectory(CONFIG, current, LIMITS, clearance=True)
    contact = trajectory(CONFIG, current, LIMITS)
    assert all(m["point"]["z"] >= 15 for m in clearance)
    assert any(m["kind"] == "wipe" and m["point"]["z"] == 9 for m in contact)
    assert sum(m["kind"] == "wipe" for m in contact) == 4
    previous = current
    for move in contact:
        point = move["point"]
        distance = math.dist(list(previous.values()), list(point.values()))
        if distance:
            assert move["mm_s"] * abs(point["z"] - previous["z"]) / distance <= 3.000001
        previous = point


def test_rejects_out_of_bounds_and_insufficient_clearance():
    points = {name: dict(point) for name, point in CONFIG["points"].items()}
    points["end"]["x"] = 221
    with pytest.raises(ValueError, match="outside"):
        validate_points(points, LIMITS)
    points["end"]["x"] = 50
    points["approach"]["z"] = 10
    with pytest.raises(ValueError, match="2 mm"):
        validate_points(points, LIMITS)


def test_modes_require_acknowledged_mm_and_extrusion_commands():
    def send(text):
        return {"direction": "send", "text": "Send: " + text}

    ok = {"direction": "recv", "text": "Recv: ok"}
    events = [send("G21"), ok, send("G90"), ok, send("M82"), ok]
    assert terminal_units(events) == "G21"
    assert terminal_units(events + [send("G20")]) is None
    assert terminal_units(events + [send("G20"), ok]) == "G20"
    assert terminal_modes(events) == ("G90", "M82")
    assert terminal_modes(events[:-1]) == (None, None)
    assert terminal_modes(events + [send("G20"), ok]) == (None, None)
    assert terminal_modes(
        events + [send("G91"), {"direction": "recv", "text": "Recv: Error: rejected"}]
    ) == (None, None)


def test_correlated_position_query_never_retries_interleaved_commands(tmp_path):
    class Backend:
        def __init__(self):
            self.events = []
            self.commands = []
            self.interleave = False

        def add(self, direction, text):
            self.events.append(
                {"sequence": len(self.events) + 1, "direction": direction, "text": text}
            )

        async def get(self, path):
            assert path.startswith("/api/plugin/neptune_terminal?")
            return {
                "source": "octoprint_live_terminal_hook",
                "events": list(self.events),
                "latest_sequence": len(self.events),
                "connection_epoch": "connection",
                "reference_epoch": "reference",
                "homed_axes_acknowledged": list("xyz"),
            }

        def _post_json_sync(self, path, body):
            assert path == "/api/printer/command"
            command = body["command"]
            self.commands.append(command)
            self.add("send", "Send: " + command)
            if self.interleave:
                self.add("send", "Send: G28")
            self.add("recv", "Recv: X:1 Y:2 Z:3")
            self.add("recv", "Recv: ok")

    def db():
        conn = sqlite3.connect(tmp_path / "observatory.db")
        conn.row_factory = sqlite3.Row
        return conn

    backend = Backend()
    service = CleaningService(
        SimpleNamespace(backend=backend), SimpleNamespace(), SimpleNamespace(), db, lambda: False
    )

    async def scenario():
        assert await service.observed_command("M114") == {"x": 1, "y": 2, "z": 3}
        backend.interleave = True
        with pytest.raises(ValueError, match="Interleaved"):
            await service.observed_command("M114")

    asyncio.run(scenario())
    assert backend.commands == ["M114", "M114"]


def test_machine_changes_invalidate_calibration(tmp_path, monkeypatch):
    monkeypatch.setenv("NEPTUNE_CLEANING_PRINTER_ID", "test-printer")
    monkeypatch.setenv("NEPTUNE_CLEANING_MACHINE_REVISION", "1")

    class Backend:
        profile = {"current": True, "volume": {"width": 220}}

        async def get(self, path):
            if path == "/api/connection":
                return {"current": {"printerProfile": "default", "port": "USB", "baudrate": 115200}}
            if path == "/api/printerprofiles":
                return {"profiles": {"default": self.profile}}
            raise AssertionError(path)

    def db():
        conn = sqlite3.connect(tmp_path / "test.db")
        conn.row_factory = sqlite3.Row
        return conn

    backend = Backend()
    service = CleaningService(
        SimpleNamespace(backend=backend),
        SimpleNamespace(axis_limits_mm=LIMITS.copy()),
        SimpleNamespace(),
        db,
        lambda: False,
    )

    async def scenario():
        pid = await service.identity()
        config = {**CONFIG, "machine_sha256": await service.machine_fingerprint(pid)}
        await service.require_machine(pid, config)
        backend.profile["volume"]["width"] = 210
        with pytest.raises(ValueError, match="recapture"):
            await service.require_machine(pid, config)
        backend.profile["volume"]["width"] = 220
        monkeypatch.setenv("NEPTUNE_CLEANING_MACHINE_REVISION", "2")
        with pytest.raises(ValueError, match="recapture"):
            await service.require_machine(pid, config)

    asyncio.run(scenario())


def test_invalid_segments_and_cancelled_move_never_dispatch(tmp_path):
    with pytest.raises(ValueError, match="segment"):
        validate_segments(
            {"x": 0, "y": 0, "z": 0}, [{"point": {"x": 1, "y": 2, "z": float("nan")}}], LIMITS
        )

    class Backend:
        commands = []

        async def get(self, path):
            return {
                "source": "octoprint_live_terminal_hook",
                "events": [],
                "latest_sequence": 0,
                "connection_epoch": "c",
                "reference_epoch": "r",
                "homed_axes_acknowledged": list("xyz"),
            }

        def _post_json_sync(self, path, body):
            self.commands.append(body["command"])

    def db():
        conn = sqlite3.connect(tmp_path / "test.db")
        conn.row_factory = sqlite3.Row
        return conn

    backend = Backend()
    service = CleaningService(
        SimpleNamespace(backend=backend),
        SimpleNamespace(execution_enabled=True),
        SimpleNamespace(),
        db,
        lambda: False,
    )

    async def scenario():
        service.cancel.set()
        with pytest.raises(CleaningCancelled):
            await service.observed_command("G1 X1 Y2 Z3 F60")

    asyncio.run(scenario())
    assert backend.commands == []
