"""Operator supplied calibration evidence, bound to immutable source and toolpath bytes."""

import asyncio
import hashlib
import json
import math
import uuid
from io import BytesIO

from fastapi import Depends, HTTPException, Request
from PIL import Image

from .artifact_reconciliation import observe_settings
from .fabrication_archive import now
from .fabrication_ingestion import ArtifactSubmission, FabricationIngestion

CALIBRATION_SOURCES = {
    "61288af05fa4cfd0325a9cc2a96f3acc718a29d37cef5e554358fb037ede1f8c",
    "02ee1bd4301c9834716da6186c3e26511f26ffc6825ef2b3c7f18497d75b747a",
}
NOMINAL = {
    "base_x_mm": 80,
    "base_y_mm": 50,
    "base_z_mm": 2.4,
    "engraving_depth_mm": 0.4,
    "wall_0_4_mm": 0.4,
    "wall_0_6_mm": 0.6,
    "wall_0_8_mm": 0.8,
    "wall_1_2_mm": 1.2,
    "slot_0_2_mm": 0.2,
    "slot_0_3_mm": 0.3,
    "slot_0_4_mm": 0.4,
    "slot_0_5_mm": 0.5,
    "ramp_10_deg": 10,
    "ramp_20_deg": 20,
    "ramp_30_deg": 30,
}


def install(app, read_auth, write_auth, archive):
    with archive.db() as db:
        db.execute("""CREATE TABLE IF NOT EXISTS calibration_measurements(
            id TEXT PRIMARY KEY,gcode_sha TEXT NOT NULL,source_sha TEXT NOT NULL,
            recorded_at TEXT NOT NULL,payload TEXT NOT NULL)""")

    def identity(sha):
        path = archive.verified(sha)
        with archive.db() as db:
            row = db.execute(
                "SELECT a.metadata FROM fabrication_artifacts a JOIN artifact_custody c "
                "ON a.sha256=c.sha256 WHERE a.sha256=? AND c.artifact_kind='execution_gcode'",
                (sha,),
            ).fetchone()
            if not row:
                raise ValueError("Archived G-code required")
            sources = {
                r[0]
                for r in db.execute(
                    "SELECT r.child_sha256 FROM artifact_relationships r JOIN artifact_custody c "
                    "ON c.sha256=r.child_sha256 WHERE r.parent_sha256=? "
                    "AND r.relationship='derived_from' AND c.archived=1",
                    (sha,),
                )
            } & CALIBRATION_SOURCES
            if len(sources) != 1:
                raise ValueError("Verified calibration source relationship required")
            source = sources.pop()
            archive.verified(source)
            metadata = json.loads(row[0])
        return {
            "source_sha256": source,
            "gcode_sha256": sha,
            "nominal": NOMINAL,
            "geometry_revision": source,
            "effective_settings": observe_settings(path, metadata),
            "profiles": [
                {
                    "names": c.get("profiles", {}),
                    "sha256": c.get("profile_sha256"),
                    "orca_version": c.get("orca_version"),
                }
                for c in metadata.get("gateway_slice_claims", [])
            ],
            "snap_fit": "Exploratory only; nominal snap clearances are not qualified.",
        }

    @app.get("/api/fabrication/calibration/{sha}", dependencies=[Depends(read_auth)])
    async def detail(sha: str):
        try:
            result = await asyncio.to_thread(identity, sha)
            with archive.db() as db:
                result["records"] = [
                    {"id": r["id"], "recorded_at": r["recorded_at"], **json.loads(r["payload"])}
                    for r in db.execute(
                        "SELECT * FROM calibration_measurements WHERE gcode_sha=? "
                        "ORDER BY recorded_at DESC",
                        (sha,),
                    )
                ]
            return result
        except (ValueError, OSError) as error:
            raise HTTPException(404, str(error)) from error

    @app.post("/api/fabrication/calibration/{sha}/photos", dependencies=[Depends(write_auth)])
    async def photo(sha: str, request: Request):
        try:
            await asyncio.to_thread(identity, sha)
            data = bytearray()
            async for chunk in request.stream():
                data.extend(chunk)
                if len(data) > 10 * 1024**2:
                    raise ValueError("Photo exceeds 10 MiB")
            with Image.open(BytesIO(data)) as image:
                if image.format not in {"JPEG", "PNG"} or image.width * image.height > 25_000_000:
                    raise ValueError("A bounded JPEG or PNG is required")
                extension = "jpg" if image.format == "JPEG" else "png"
                image.verify()
            digest = hashlib.sha256(data).hexdigest()
            submission = ArtifactSubmission(
                f"calibration-{digest[:16]}.{extension}",
                "operator_observation",
                f"calibration:{sha}#{digest}",
                "observation",
                expected_sha256=digest,
            )
            await asyncio.to_thread(FabricationIngestion(archive).submit, submission, BytesIO(data))
            return {"sha256": digest}
        except (ValueError, OSError, Image.DecompressionBombError) as error:
            raise HTTPException(422, str(error)) from error

    @app.post("/api/fabrication/calibration/{sha}", dependencies=[Depends(write_auth)])
    async def record(sha: str, request: Request):
        try:
            info = await asyncio.to_thread(identity, sha)
            body = bytearray()
            async for chunk in request.stream():
                body.extend(chunk)
                if len(body) > 16384:
                    raise ValueError("Measurement record exceeds limit")
            data = json.loads(body)
            if not isinstance(data, dict) or set(data) != {
                "measurements",
                "instrument_resolution_mm",
                "legibility",
                "paint_fill",
                "fit",
                "notes",
                "photo_sha256",
            }:
                raise ValueError("Invalid measurement record")
            values = data["measurements"]
            if not isinstance(values, dict) or not values or set(values) - set(NOMINAL):
                raise ValueError("Select known nominal dimensions")
            for readings in values.values():
                if (
                    not isinstance(readings, list)
                    or not 1 <= len(readings) <= 10
                    or any(
                        type(v) not in (int, float) or not math.isfinite(v) or not 0 < v <= 1000
                        for v in readings
                    )
                ):
                    raise ValueError("Invalid measurement readings")
            resolution = data["instrument_resolution_mm"]
            if type(resolution) not in (int, float) or not 0 < resolution <= 10:
                raise ValueError("Instrument resolution required")
            if any(
                not isinstance(data[k], str) or len(data[k]) > 1000
                for k in ("legibility", "paint_fill", "fit", "notes")
            ):
                raise ValueError("Invalid observation text")
            photos = data["photo_sha256"]
            if (
                not isinstance(photos, list)
                or len(photos) > 10
                or any(not isinstance(v, str) or len(v) != 64 for v in photos)
            ):
                raise ValueError("Invalid photo references")
            for photo_sha in photos:
                archive.verified(photo_sha)
                with archive.db() as db:
                    if not db.execute(
                        "SELECT 1 FROM artifact_provenance WHERE sha256=? "
                        "AND provider='operator_observation' AND source_uri=?",
                        (photo_sha, f"calibration:{sha}#{photo_sha}"),
                    ).fetchone():
                        raise ValueError("Photo does not belong to this calibration")
            payload = {
                **data,
                "effective_settings": info["effective_settings"],
                "profiles": info["profiles"],
                "authority": "operator_observation",
            }
            identity_key = uuid.uuid4().hex
            with archive.db() as db:
                db.execute(
                    "INSERT INTO calibration_measurements VALUES(?,?,?,?,?)",
                    (identity_key, sha, info["source_sha256"], now(), json.dumps(payload)),
                )
            return {"id": identity_key, "physical_execution": False}
        except (ValueError, TypeError, OSError) as error:
            raise HTTPException(422, str(error)) from error
