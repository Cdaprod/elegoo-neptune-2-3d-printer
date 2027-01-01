"""Explicit, bounded nozzle brush calibration through OctoPrint's existing owner."""

from __future__ import annotations

import asyncio
import hashlib
import json
import math
import os
import re
import time
import uuid
from datetime import UTC, datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from .mks_http_status import MksHttpStatusError
from .motion import parse_m114
from .octoprint_backend import OctoPrintError
from .print_execution import print_telemetry_blocker

POINTS = ("approach", "start", "end", "exit")
AXES = ("x", "y", "z")


class CleaningCancelled(ValueError):
    """Cancellation arrived before the next move was dispatched."""


def fingerprint(value):
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    ).hexdigest()


def validate_segments(current, moves, limits):
    # G1 is a straight segment. In a rectangular machine envelope, checking both
    # ends also bounds every interpolated point; reject malformed moves explicitly.
    for point in [current, *(move["point"] for move in moves)]:
        if set(point) != set(AXES) or any(
            isinstance(point[a], bool)
            or not isinstance(point[a], (int, float))
            or not math.isfinite(point[a])
            or not 0 <= point[a] <= limits[a]
            for a in AXES
        ):
            raise ValueError("Trajectory segment is outside the machine envelope")


def stamp():
    return datetime.now(UTC).isoformat()


def number(value):
    return f"{value:.3f}".rstrip("0").rstrip(".") or "0"


def validate_points(points, limits):
    if set(points) != set(POINTS):
        raise ValueError("Capture all four waypoints first")
    for point in points.values():
        if set(point) != set(AXES):
            raise ValueError("Each waypoint needs X, Y and Z")
        for axis in AXES:
            v = point[axis]
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
                raise ValueError("Invalid coordinate")
            if not 0 <= v <= limits[axis]:
                raise ValueError(f"{axis.upper()} is outside the configured machine limits")
    top = max(points["start"]["z"], points["end"]["z"])
    if min(points["approach"]["z"], points["exit"]["z"]) < top + 2:
        raise ValueError("Approach and exit must be at least 2 mm above both contact points")
    if math.dist([points["start"][a] for a in AXES], [points["end"][a] for a in AXES]) < 1:
        raise ValueError("Wipe endpoints must be at least 1 mm apart")


def trajectory(config, current, limits, clearance=False):
    """Return absolute moves only; lift before crossing and after contact."""
    points = config["points"]
    validate_points(points, limits)
    for a in AXES:
        if not math.isfinite(current[a]) or not 0 <= current[a] <= limits[a]:
            raise ValueError("Current position is outside configured limits")
    a, start, end, exit_ = (points[k] for k in POINTS)
    safe_z = max(current["z"], a["z"], exit_["z"])
    travel = min(config["travel_mm_s"], 5) if clearance else config["travel_mm_s"]
    wipe = min(config["wipe_mm_s"], 5) if clearance else config["wipe_mm_s"]
    moves = []

    def add(point, speed, kind):
        if moves and all(abs(moves[-1]["point"][k] - point[k]) < 0.0005 for k in AXES):
            return
        previous = moves[-1]["point"] if moves else current
        distance = math.dist([previous[k] for k in AXES], [point[k] for k in AXES])
        dz = abs(previous["z"] - point["z"])
        if dz > 0:
            speed = min(speed, 3 * distance / dz)
        moves.append({"point": dict(point), "mm_s": speed, "kind": kind})

    add({**current, "z": safe_z}, travel, "lift")
    add({**a, "z": safe_z}, travel, "approach")
    add(a, travel, "approach")
    add({**a, "z": safe_z}, travel, "lift")
    add({**start, "z": safe_z}, travel, "align")
    if not clearance:
        add(start, travel, "contact")
    for _ in range(config["passes"]):
        add({**end, "z": safe_z} if clearance else end, wipe, "wipe")
        add({**start, "z": safe_z} if clearance else start, wipe, "wipe")
    add({**start, "z": safe_z}, travel, "lift")
    add({**exit_, "z": safe_z}, travel, "exit")
    add(exit_, travel, "exit")
    validate_segments(current, moves, limits)
    return moves


def move_command(move):
    return (
        "G1 "
        + " ".join(a.upper() + number(move["point"][a]) for a in AXES)
        + " F"
        + number(move["mm_s"] * 60)
    )


def terminal_modes(events):
    """Require acknowledged mode commands in the current terminal ring."""
    position = extrusion = units = pending = None
    for event in events:
        text = event.get("text", "")
        if event.get("direction") == "send":
            if pending:
                position = extrusion = None
            cmd = text.removeprefix("Send: ").strip().upper()
            pending = cmd if cmd in ("G20", "G21", "G90", "G91", "M82", "M83") else None
            if cmd in ("M112", "M999"):
                position = extrusion = units = None
        elif event.get("direction") == "recv" and pending:
            line = text.removeprefix("Recv: ").strip()
            if line.lower().startswith(("error:", "!!", "unknown command")):
                position = extrusion = units = pending = None
            elif re.match(r"^ok(?:\s|$)", line, re.I):
                if pending in ("G20", "G21"):
                    units = pending
                elif pending in ("G90", "G91"):
                    position, extrusion = pending, None
                else:
                    extrusion = pending
                pending = None
    if pending or units != "G21":
        return None, None
    return position, extrusion


def terminal_units(events):
    """Accept only an acknowledged units command in this connection."""
    units = pending = None
    for event in events:
        text = event.get("text", "")
        if event.get("direction") == "send":
            if pending:
                units = None
            cmd = text.removeprefix("Send: ").strip().upper()
            pending = cmd if cmd in ("G20", "G21") else None
            if cmd in ("M112", "M999"):
                units = None
        elif event.get("direction") == "recv" and pending:
            line = text.removeprefix("Recv: ").strip()
            if line.lower().startswith(("error:", "!!", "unknown command")):
                units = pending = None
            elif re.match(r"^ok(?:\s|$)", line, re.I):
                units, pending = pending, None
    return None if pending else units


class CleaningService:
    def __init__(self, printer, executor, workflows, db_factory, commissioning_busy):
        self.printer, self.executor, self.workflows = printer, executor, workflows
        self.db_factory = db_factory
        self.commissioning_busy = commissioning_busy
        self.samples = {}
        self.task = None
        self.cancel = asyncio.Event()
        self.run = {"status": "idle"}
        self.approved_clearance = None
        self.last_query = 0.0
        self.previews = {}
        self.sequence_guard = None
        self.sequence_epoch = None
        self.schema()
        with self.db_factory() as db:
            # A restart cannot establish whether a previously sent move finished.
            db.execute(
                "UPDATE nozzle_cleaning_runs SET status='interrupted_unknown' "
                "WHERE status IN ('starting','running')"
            )

    def schema(self):
        with self.db_factory() as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS nozzle_cleaning_versions("
                "printer_id TEXT NOT NULL,version INTEGER NOT NULL,config TEXT NOT NULL,"
                "created_at TEXT NOT NULL,PRIMARY KEY(printer_id,version))"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS nozzle_cleaning_runs("
                "id TEXT PRIMARY KEY,printer_id TEXT NOT NULL,status TEXT NOT NULL,"
                "started_at TEXT NOT NULL,details TEXT NOT NULL)"
            )

    def record_run(self):
        with self.db_factory() as db:
            db.execute(
                "INSERT OR REPLACE INTO nozzle_cleaning_runs VALUES(?,?,?,?,?)",
                (
                    self.run["id"],
                    self.run["printer_id"],
                    self.run["status"],
                    self.run["started_at"],
                    json.dumps(self.run, sort_keys=True),
                ),
            )

    def query_enabled(self):
        return os.getenv("NEPTUNE_CLEANING_POSITION_QUERY_ENABLED", "false").lower() == "true"

    async def identity(self):
        backend = self.printer.backend
        printer_id = os.getenv("NEPTUNE_CLEANING_PRINTER_ID", "").strip()
        if not backend or not printer_id or len(printer_id) > 100:
            raise ValueError("Configure a unique NEPTUNE_CLEANING_PRINTER_ID and use OctoPrint")
        connection = (await backend.get("/api/connection")).get("current") or {}
        profile = connection.get("printerProfile")
        if not isinstance(profile, str) or not profile:
            raise ValueError("OctoPrint did not report the active printer profile")
        return printer_id + ":" + profile

    async def machine_fingerprint(self, pid):
        backend = self.printer.backend
        connection = (await backend.get("/api/connection")).get("current") or {}
        profile_id = connection.get("printerProfile")
        printer_id = os.getenv("NEPTUNE_CLEANING_PRINTER_ID", "").strip()
        revision = os.getenv("NEPTUNE_CLEANING_MACHINE_REVISION", "").strip()
        if not revision or not printer_id or not profile_id or pid != printer_id + ":" + profile_id:
            raise ValueError("Configure a machine revision and verify the active printer identity")
        profiles = (await backend.get("/api/printerprofiles")).get("profiles") or {}
        profile = profiles.get(profile_id)
        if not isinstance(profile, dict) or not profile.get("current"):
            raise ValueError("Active OctoPrint printer profile is unavailable")
        return fingerprint(
            {
                "printer_id": pid,
                "machine_revision": revision,
                "profile": profile,
                "connection": {
                    k: connection.get(k) for k in ("port", "baudrate", "printerProfile")
                },
                "axis_limits_mm": self.executor.axis_limits_mm,
            }
        )

    async def require_machine(self, pid, config):
        digest = await self.machine_fingerprint(pid)
        if not config or config.get("machine_sha256") != digest:
            raise ValueError("Machine configuration changed; recapture all four waypoints")
        return digest

    async def idle(self, owned=False):
        p = self.printer
        if not p.backend:
            raise ValueError("OctoPrint is required")
        if not owned:
            reason = print_telemetry_blocker(p.status_payload())
            if reason:
                raise ValueError(reason)
            if ((p.status_payload().get("telemetry") or {}).get("print_active") or {}).get(
                "value"
            ) is not False:
                raise ValueError("Printer activity is not confirmed idle")
        if (
            self.executor.active_id is not None
            or self.workflows.active is not None
            or self.commissioning_busy()
        ):
            raise ValueError("Another machine operation is active")
        job = await p.backend.get("/api/job")
        conn = (await p.backend.get("/api/connection")).get("current") or {}
        if job.get("state") != "Operational" or conn.get("state") != "Operational":
            raise ValueError("OctoPrint must be connected and idle")
        if owned:
            flags = ((await p.backend.get("/api/printer")).get("state") or {}).get("flags") or {}
            if not flags.get("operational") or any(
                flags.get(k) for k in ("printing", "paused", "error", "closedOrError")
            ):
                raise ValueError("OctoPrint no longer reports an idle operational printer")
        if p.backend.connection_transport != "usb":
            if p.physical_status_reader is None:
                raise ValueError(
                    "Independent printer idle status is required for network transport"
                )
            physical = await p.physical_status_reader.read_state()
            if physical.get("status") != "available" or physical.get("state") != "idle":
                raise ValueError("Independent printer status does not confirm idle")

    async def events(self, limit=500):
        data = await self.printer.backend.get(f"/api/plugin/neptune_terminal?limit={limit}")
        if data.get("source") != "octoprint_live_terminal_hook" or not isinstance(
            data.get("events"), list
        ):
            raise ValueError("The Neptune Terminal plugin is required")
        epoch = data.get("connection_epoch")
        reference = data.get("reference_epoch")
        if (
            not isinstance(epoch, str)
            or not epoch
            or not isinstance(reference, str)
            or not reference
        ):
            raise ValueError(
                "Current OctoPrint connection epoch unavailable; update the Neptune Terminal plugin"
            )
        if set(data.get("homed_axes_acknowledged") or ()) != set(AXES):
            raise ValueError("All XYZ axes need an acknowledged home in the current connection")
        epoch += ":" + reference
        if self.sequence_epoch is not None and epoch != self.sequence_epoch:
            raise ValueError("Printer connection changed; motion state unknown")
        return data["events"], data.get("latest_sequence"), epoch

    async def observed_command(self, command, timeout=10):
        """Dispatch once; require matching send and its reply without intervening sends."""
        backend = self.printer.backend
        # OctoPrint may poll M105 between moves. Let an outstanding poll finish
        # before dispatch, but never treat its acknowledgment as our response.
        settle_deadline = time.monotonic() + 5
        while True:
            events, cursor, epoch = await self.events()
            if not isinstance(cursor, int):
                raise ValueError("Terminal sequence unavailable")
            if self.sequence_guard is not None:
                between = [e for e in events if e.get("sequence", 0) > self.sequence_guard]
                if cursor > self.sequence_guard and (
                    not between or between[0]["sequence"] != self.sequence_guard + 1
                ):
                    raise ValueError("Terminal history overflow; motion state unknown")
                if any(
                    e.get("direction") == "send"
                    and e.get("text", "").removeprefix("Send: ").strip() != "M105"
                    for e in between
                ):
                    raise ValueError(
                        "Printer received an intervening command; motion state unknown"
                    )
            pending = False
            for event in events:
                if event.get("direction") == "send":
                    pending = True
                elif event.get("direction") == "recv" and re.match(
                    r"^ok(?:\s|$)", event.get("text", "").removeprefix("Recv: ").strip(), re.I
                ):
                    pending = False
            if not pending:
                break
            if time.monotonic() >= settle_deadline:
                raise ValueError("Terminal has an unacknowledged command; no command sent")
            await asyncio.sleep(0.25)
        if command != "M114":
            if not self.executor.execution_enabled:
                raise ValueError("Machine controls were locked")
            from .executor import _COMMAND_PATTERN

            if command != "G21" and (
                not _COMMAND_PATTERN.fullmatch(command)
                or not command.startswith(("G1 ", "G90", "G91", "M82", "M83", "M400"))
            ):
                raise ValueError("Cleaning command rejected")
        if command.startswith("G1 ") and self.cancel.is_set():
            raise CleaningCancelled("Cancelled before the next move")

        def dispatch():
            if command.startswith("G1 ") and self.cancel.is_set():
                raise CleaningCancelled("Cancelled before the next move")
            backend._post_json_sync("/api/printer/command", {"command": command})

        await asyncio.to_thread(dispatch)
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            await asyncio.sleep(0.25)
            events, latest, current_epoch = await self.events()
            if current_epoch != epoch:
                raise ValueError("Printer connection changed; command outcome unknown")
            recent = [
                e for e in events if isinstance(e.get("sequence"), int) and e["sequence"] > cursor
            ]
            if latest and latest > cursor and (not recent or recent[0]["sequence"] != cursor + 1):
                raise ValueError("Terminal history overflow; command outcome unknown")
            lines, sent, poll_pending = [], False, False
            for event in recent:
                text = str(event.get("text", ""))
                if event.get("direction") == "send":
                    actual = text.removeprefix("Send: ").strip()
                    if not sent and actual == command:
                        if poll_pending:
                            raise ValueError(
                                "Temperature poll was not acknowledged; outcome unknown"
                            )
                        sent = True
                    elif not sent and actual == "M105" and not poll_pending:
                        poll_pending = True
                    else:
                        raise ValueError("Interleaved printer command; outcome unknown")
                elif event.get("direction") == "recv" and poll_pending and not sent:
                    if re.match(r"^ok(?:\s|$)", text.removeprefix("Recv: ").strip(), re.I):
                        poll_pending = False
                elif sent and event.get("direction") == "recv":
                    line = text.removeprefix("Recv: ").strip()
                    if line.lower().startswith(("error:", "!!", "unknown command")):
                        raise ValueError("Firmware rejected command")
                    lines.append(line)
                    if re.match(r"^ok(?:\s|$)", line, re.I):
                        if self.sequence_guard is not None:
                            self.sequence_guard = event["sequence"]
                        if command == "M114":
                            self.last_command_epoch = epoch
                            parsed = parse_m114(lines)
                            if any(parsed["axes"][a]["status"] != "available" for a in AXES):
                                raise ValueError("Firmware did not return complete XYZ")
                            return {a: parsed["axes"][a]["value_mm"] for a in AXES}
                        return None
            # Re-read from the original cursor so the send and reply remain correlated.
        raise ValueError(
            "No correlated firmware reply; outcome unknown. Do not retry automatically."
        )

    def config(self, printer_id):
        self.schema()
        with self.db_factory() as db:
            row = db.execute(
                "SELECT version,config FROM nozzle_cleaning_versions "
                "WHERE printer_id=? ORDER BY version DESC LIMIT 1",
                (printer_id,),
            ).fetchone()
        return (row[0], json.loads(row[1])) if row else (0, None)

    def remember(self, printer_id, coords):
        token = uuid.uuid4().hex
        now = time.monotonic()
        self.samples = {k: v for k, v in self.samples.items() if now - v["time"] < 1800}
        if len(self.samples) >= 64:
            self.samples.pop(next(iter(self.samples)))
        self.samples[token] = {
            "printer_id": printer_id,
            "coords": coords,
            "time": now,
            "epoch": self.last_command_epoch,
        }
        return token

    async def state(self):
        try:
            pid = await self.identity()
            version, config = self.config(pid)
            with self.db_factory() as db:
                row = db.execute(
                    "SELECT status,details FROM nozzle_cleaning_runs WHERE printer_id=? "
                    "ORDER BY started_at DESC LIMIT 1",
                    (pid,),
                ).fetchone()
            latest = json.loads(row["details"]) if row else None
            if latest and row["status"] == "interrupted_unknown":
                latest["status"] = row["status"]
            try:
                await self.events(1)
                reference_status = "XYZ home acknowledged; physical reference unverified"
            except (ValueError, OctoPrintError) as exc:
                reference_status = str(exc)
            try:
                if config:
                    await self.require_machine(pid, config)
                machine_status = "Current" if config else "Not calibrated"
            except (ValueError, OctoPrintError) as exc:
                machine_status = str(exc)
            return {
                "printer_id": pid,
                "version": version,
                "config": config,
                "limits": self.executor.axis_limits_mm,
                "run": self.run if self.task and not self.task.done() else latest or self.run,
                "reference_status": reference_status,
                "machine_status": machine_status,
                "query_enabled": self.query_enabled(),
                "execution_enabled": os.getenv("NEPTUNE_NOZZLE_CLEANING_ENABLED", "false").lower()
                == "true"
                and self.executor.execution_enabled,
                "clearance_approved_version": self.approved_clearance,
            }
        except (ValueError, OctoPrintError, MksHttpStatusError) as exc:
            return {"unavailable": str(exc), "run": self.run}

    async def capture(self):
        if not self.query_enabled():
            raise ValueError("Cleaning position queries are disabled by server configuration")
        if self.printer.io_lock.locked():
            raise ValueError("Printer connection is busy")
        async with self.printer.io_lock:
            await self.idle()
            pid = await self.identity()
            events, _, _ = await self.events()
            if terminal_units(events) != "G21":
                raise ValueError("Establish acknowledged G21 millimetre mode before capturing")
            if time.monotonic() - self.last_query < 5:
                raise ValueError("Wait five seconds before another position query")
            self.last_query = time.monotonic()
            coords = await self.observed_command("M114")
            token = self.remember(pid, coords)
            return {
                "sample": token,
                "coords": coords,
                "observed_at": stamp(),
                "reference": "Firmware coordinates; homing requires operator confirmation",
            }

    async def set_modes(self, request):
        if (
            not self.query_enabled()
            or os.getenv("NEPTUNE_NOZZLE_CLEANING_ENABLED", "false").lower() != "true"
            or os.getenv("NEPTUNE_OCTOPRINT_CONTROLS_ENABLED", "false").lower() != "true"
            or not self.executor.execution_enabled
            or request.confirmation != "SET MODES"
            or not request.reference_confirmed
        ):
            raise ValueError("Mode setup requires enabled controls and explicit confirmation")
        if self.printer.io_lock.locked() or self.task and not self.task.done():
            raise ValueError("Another printer operation is active")
        async with self.printer.io_lock:
            await self.idle()
            _, cursor, epoch = await self.events()
            self.sequence_guard, self.sequence_epoch = cursor, epoch
            self.previews.clear()
            self.approved_clearance = None
            try:
                for command in ("G21", "G90", request.extrusion_mode):
                    await self.idle(owned=True)
                    await self.observed_command(command)
            finally:
                self.sequence_guard = self.sequence_epoch = None
        return {"status": "acknowledged", "modes": ["G21", "G90", request.extrusion_mode]}

    async def save(self, request):
        if not request.reference_confirmed:
            raise ValueError("Confirm the coordinate reference before saving")
        if self.task and not self.task.done():
            raise ValueError("Cleaning is active")
        pid = await self.identity()
        version, prior = self.config(pid)
        machine_sha256 = await self.machine_fingerprint(pid)
        _, _, epoch = await self.events()
        if request.version != version:
            raise ValueError("Configuration changed; reload before saving")
        points = dict(prior["points"]) if prior else {}
        if (
            request.captures
            and prior
            and (
                prior.get("capture_epoch") != epoch or prior.get("machine_sha256") != machine_sha256
            )
            and set(request.captures) != set(POINTS)
        ):
            raise ValueError(
                "Reference changed; recapture all four waypoints before changing coordinates"
            )
        if (
            prior
            and prior.get("machine_sha256") != machine_sha256
            and set(request.captures) != set(POINTS)
        ):
            raise ValueError("Machine configuration changed; recapture all four waypoints")
        for name, token in request.captures.items():
            sample = self.samples.get(token)
            if (
                name not in POINTS
                or not sample
                or sample["printer_id"] != pid
                or sample["epoch"] != epoch
                or time.monotonic() - sample["time"] >= 1800
            ):
                raise ValueError("Capture expired or belongs to another printer")
            points[name] = sample["coords"]
        validate_points(points, self.executor.axis_limits_mm)
        config = {
            "points": points,
            "passes": request.passes,
            "wipe_mm_s": request.wipe_mm_s,
            "travel_mm_s": request.travel_mm_s,
            "temperature_c": request.temperature_c,
            "capture_epoch": epoch if request.captures else (prior or {}).get("capture_epoch"),
            "machine_sha256": machine_sha256,
        }
        with self.db_factory() as db:
            db.execute("BEGIN IMMEDIATE")
            latest = db.execute(
                "SELECT COALESCE(MAX(version),0) FROM nozzle_cleaning_versions WHERE printer_id=?",
                (pid,),
            ).fetchone()[0]
            if latest != version:
                raise ValueError("Configuration changed; reload before saving")
            db.execute(
                "INSERT INTO nozzle_cleaning_versions VALUES(?,?,?,?)",
                (pid, version + 1, json.dumps(config, sort_keys=True), stamp()),
            )
        self.approved_clearance = None
        return {"version": version + 1, "config": config}

    async def preview(self, req):
        pid = await self.identity()
        version, config = self.config(pid)
        machine_sha256 = await self.require_machine(pid, config)
        sample = self.samples.get(req.sample)
        if (
            version != req.version
            or not config
            or not sample
            or sample["printer_id"] != pid
            or time.monotonic() - sample["time"] > 60
        ):
            raise ValueError("Read a fresh position and load the current calibration")
        events, _, epoch = await self.events()
        if sample["epoch"] != epoch:
            raise ValueError("Printer connection changed; capture position again")
        modes = terminal_modes(events)
        if not all(modes):
            raise ValueError(
                "Acknowledged G21, positioning and extrusion modes are required "
                "in the current terminal"
            )
        moves = trajectory(config, sample["coords"], self.executor.axis_limits_mm, req.clearance)
        token = uuid.uuid4().hex
        self.previews = {
            k: v for k, v in self.previews.items() if time.monotonic() - v["time"] < 60
        }
        if len(self.previews) >= 64:
            self.previews.pop(next(iter(self.previews)))
        self.previews[token] = {
            "pid": pid,
            "version": version,
            "clearance": req.clearance,
            "current": sample["coords"],
            "modes": modes,
            "moves": moves,
            "epoch": epoch,
            "machine_sha256": machine_sha256,
            "time": time.monotonic(),
        }
        return {
            "token": token,
            "moves": moves,
            "gcode": ["G90"]
            + [line for move in moves for line in (move_command(move), "M400")]
            + list(modes),
            "expires_seconds": 60,
        }

    async def start(self, req):
        if not self.query_enabled():
            raise ValueError("Cleaning position queries are disabled")
        if os.getenv("NEPTUNE_NOZZLE_CLEANING_ENABLED", "false").lower() != "true":
            raise ValueError("Cleaning execution is disabled by server configuration")
        if os.getenv("NEPTUNE_OCTOPRINT_CONTROLS_ENABLED", "false").lower() != "true":
            raise ValueError("OctoPrint controls are disabled")
        if not req.reference_confirmed or not req.clearance_confirmed or not req.idle_confirmed:
            raise ValueError("Confirm idle printer, homed coordinates and physical clearance")
        if req.confirmation != ("CLEARANCE TEST" if req.clearance else "WIPE"):
            raise ValueError("Exact action confirmation required")
        if self.task and not self.task.done() or self.printer.io_lock.locked():
            raise ValueError("Another printer operation is active")
        pid = await self.identity()
        version, config = self.config(pid)
        if not config or version != req.version:
            raise ValueError("Load the current calibration version")
        machine_sha256 = await self.require_machine(pid, config)
        identity = (pid, version)
        preview = self.previews.pop(req.preview_token, None)
        if (
            not preview
            or (preview["pid"], preview["version"], preview["clearance"])
            != (pid, version, req.clearance)
            or time.monotonic() - preview["time"] > 60
            or preview.get("machine_sha256") != machine_sha256
        ):
            raise ValueError("Review a fresh trajectory before starting")
        if not req.clearance and self.approved_clearance != (*identity, preview["epoch"]):
            raise ValueError("Run and physically confirm the clearance test for this version first")
        if self.task and not self.task.done() or self.printer.io_lock.locked():
            raise ValueError("Another printer operation is active")
        self.approved_clearance = None
        # Reserve before scheduling, so simultaneous start requests cannot both enter.
        self.cancel = asyncio.Event()
        self.run = {
            "id": uuid.uuid4().hex,
            "printer_id": pid,
            "status": "starting",
            "version": version,
            "clearance": req.clearance,
            "started_at": stamp(),
            "step": 0,
            "epoch": preview["epoch"],
            "machine_sha256": machine_sha256,
        }
        self.record_run()
        self.task = asyncio.create_task(self.execute(pid, version, config, req.clearance, preview))
        return dict(self.run)

    async def execute(self, pid, version, config, clearance, preview):
        p = self.printer
        try:
            async with p.io_lock:
                await self.idle()
                if await self.identity() != pid:
                    raise ValueError("Printer identity changed")
                await self.require_machine(pid, config)
                events, cursor, epoch = await self.events()
                if epoch != preview["epoch"]:
                    raise ValueError("Printer connection changed; review a fresh trajectory")
                position_mode, extrusion_mode = terminal_modes(events)
                if (
                    (position_mode, extrusion_mode) != preview["modes"]
                    or not position_mode
                    or not extrusion_mode
                ):
                    raise ValueError("Position and extrusion modes are not known from the terminal")
                self.sequence_guard = cursor
                self.sequence_epoch = epoch
                await asyncio.sleep(max(0, 5 - (time.monotonic() - self.last_query)))
                await self.idle(owned=True)
                self.last_query = time.monotonic()
                current = await self.observed_command("M114")
                if any(abs(current[a] - preview["current"][a]) > 0.05 for a in AXES):
                    raise ValueError("Position changed since preview; review again")
                moves = preview["moves"]
                self.run["total"] = len(moves)
                if not clearance and config["temperature_c"] is not None:
                    status = await p.backend.get("/api/printer")
                    temp = ((status.get("temperature") or {}).get("tool0") or {}).get("actual")
                    if (
                        not isinstance(temp, (int, float))
                        or not math.isfinite(temp)
                        or abs(temp - config["temperature_c"]) > 5
                    ):
                        raise ValueError("Nozzle is not at the configured cleaning temperature")
                self.run["status"] = "running"
                self.record_run()
                await self.observed_command("G90")
                for index, move in enumerate(moves):
                    if self.cancel.is_set():
                        break
                    await self.idle(owned=True)
                    await self.require_machine(pid, config)
                    if self.cancel.is_set():
                        break
                    self.run["step"] = index + 1
                    self.record_run()
                    try:
                        await self.observed_command(move_command(move), timeout=300)
                    except CleaningCancelled:
                        break
                    await self.observed_command("M400", timeout=300)
                # Restore both modes: G90/G91 may reset the extrusion mode.
                await self.idle(owned=True)
                await self.observed_command(position_mode)
                await self.observed_command(extrusion_mode)
                self.run["status"] = "cancelled" if self.cancel.is_set() else "completed"
                if self.run["status"] == "completed" and clearance:
                    self.run["awaiting_physical_confirmation"] = True
        except Exception as exc:
            self.run["status"] = "failed_or_unknown"
            self.run["error"] = str(exc) or type(exc).__name__
            self.approved_clearance = None
        finally:
            self.sequence_guard = None
            self.sequence_epoch = None
            self.run["ended_at"] = stamp()
            self.record_run()


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class Save(Input):
    version: int = Field(ge=0)
    captures: dict[str, str] = Field(default_factory=dict)
    passes: int = Field(default=2, ge=1, le=5)
    wipe_mm_s: float = Field(default=5, ge=1, le=10)
    travel_mm_s: float = Field(default=15, ge=1, le=30)
    temperature_c: float | None = Field(default=None, ge=150, le=260)
    reference_confirmed: bool = False


class Preview(Input):
    version: int = Field(ge=1)
    sample: str
    clearance: bool = True


class SetModes(Input):
    extrusion_mode: Literal["M82", "M83"]
    reference_confirmed: bool = False
    confirmation: str


class Start(Input):
    version: int = Field(ge=1)
    preview_token: str
    clearance: bool
    reference_confirmed: bool = False
    clearance_confirmed: bool = False
    idle_confirmed: bool = False
    confirmation: str


class ConfirmClearance(Input):
    run_id: str
    physically_observed: bool = False


class ConfirmWipe(Input):
    run_id: str
    physically_observed: bool = False


def cleaning_router(
    printer, executor, workflows, db_factory, auth, control_token, control_auth, commissioning_busy
):
    service = CleaningService(printer, executor, workflows, db_factory, commissioning_busy)
    router = APIRouter(prefix="/api/nozzle-cleaning", dependencies=[Depends(auth)])

    async def respond(fn, *args):
        try:
            return await fn(*args)
        except (ValueError, OctoPrintError, MksHttpStatusError) as exc:
            raise HTTPException(409, str(exc)) from exc

    @router.get("")
    async def state():
        return await service.state()

    @router.post("/position", dependencies=[Depends(control_token)])
    async def position():
        return await respond(service.capture)

    @router.put("/config", dependencies=[Depends(control_token)])
    async def save(req: Save):
        return await respond(service.save, req)

    @router.post("/modes", dependencies=[Depends(control_auth)])
    async def modes(req: SetModes):
        return await respond(service.set_modes, req)

    @router.post("/preview", dependencies=[Depends(control_token)])
    async def preview(req: Preview):
        return await respond(service.preview, req)

    @router.post("/start", dependencies=[Depends(control_auth)])
    async def start(req: Start):
        return await respond(service.start, req)

    @router.post("/cancel", dependencies=[Depends(control_token)])
    async def cancel():
        if not service.task or service.task.done():
            raise HTTPException(409, "No cleaning operation is active")
        service.cancel.set()
        return {"status": "cancel_requested", "note": "Stops after the current move finishes."}

    @router.post("/confirm-clearance", dependencies=[Depends(control_auth)])
    async def confirm_clearance(req: ConfirmClearance):
        run = service.run
        if (
            not req.physically_observed
            or req.run_id != run.get("id")
            or not run.get("awaiting_physical_confirmation")
            or run.get("status") != "completed"
        ):
            raise HTTPException(409, "Confirm the completed clearance test for this run")
        pid = await respond(service.identity)
        version, config = service.config(pid)
        machine = await respond(service.require_machine, pid, config)
        _, _, epoch = await respond(service.events)
        if (pid, version, epoch, machine) != (
            run.get("printer_id"),
            run.get("version"),
            run.get("epoch"),
            run.get("machine_sha256"),
        ):
            raise HTTPException(409, "Calibration changed since the clearance test")
        service.approved_clearance = (pid, version, epoch)
        run["awaiting_physical_confirmation"] = False
        service.record_run()
        return {"approved_version": version}

    @router.post("/confirm-wipe", dependencies=[Depends(control_auth)])
    async def confirm_wipe(req: ConfirmWipe):
        run = service.run
        if (
            not req.physically_observed
            or req.run_id != run.get("id")
            or run.get("clearance")
            or run.get("status") != "completed"
        ):
            raise HTTPException(409, "Confirm an observed completed contact wipe")
        pid = await respond(service.identity)
        _, _, epoch = await respond(service.events)
        version, config = service.config(pid)
        machine = await respond(service.require_machine, pid, config)
        if (pid, version, epoch, machine) != (
            run.get("printer_id"),
            run.get("version"),
            run.get("epoch"),
            run.get("machine_sha256"),
        ):
            raise HTTPException(409, "Printer reference or calibration changed")
        run["physically_qualified_at"] = stamp()
        service.record_run()
        return {"qualified_version": version}

    @router.get("/preflight")
    async def preflight(extrusion_mode: Literal["M82", "M83"]):
        pid = await respond(service.identity)
        version, config = service.config(pid)
        machine = await respond(service.require_machine, pid, config)
        with service.db_factory() as db:
            rows = db.execute(
                "SELECT details FROM nozzle_cleaning_runs WHERE printer_id=? "
                "AND status='completed' ORDER BY started_at DESC",
                (pid,),
            ).fetchall()
        receipt = next(
            (
                r
                for row in rows
                if (r := json.loads(row["details"])).get("version") == version
                and r.get("machine_sha256") == machine
                and r.get("physically_qualified_at")
                and not r.get("clearance")
            ),
            None,
        )
        if not config or not receipt:
            raise HTTPException(
                409, "A physically observed contact wipe is required for this version"
            )
        moves = trajectory(config, config["points"]["approach"], service.executor.axis_limits_mm)
        commands = (
            ["G90"]
            + [line for move in moves for line in (move_command(move), "M400")]
            + ["G90", extrusion_mode]
        )
        return {
            "printer_id": pid,
            "version": version,
            "qualification_run_id": receipt["id"],
            "machine_sha256": machine,
            "config_sha256": fingerprint(config),
            "preconditions": "Operator must establish a trusted homed reference and be at the "
            "safe approach waypoint, "
            "with G21, G90 and the selected extrusion mode active. Verify physical clearance and "
            "cleaning temperature before use. Review before manually adding to a profile.",
            "gcode": commands,
        }

    return router
