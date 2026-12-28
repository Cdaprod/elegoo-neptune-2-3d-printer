"""Versioned archive-only API; existing custody and provenance are the authority."""

import asyncio
import hashlib
import hmac
import json
import os
import re
import shutil
import tempfile
from urllib.parse import urlsplit

from fastapi import Depends, HTTPException, Request

from .artifact_policy import (
    ARTIFACT_EXTENSIONS,
    MAX_BYTES,
    TRANSPORT_EXCLUSIONS,
    TRANSPORT_KINDS,
    transport_kind,
    validate_transport_stream,
)
from .fabrication_ingestion import ArtifactSubmission, FabricationIngestion
from .octoprint_local_import import LibraryImportError

PROVIDERS = {
    "http",
    "removable_media",
    "orca_slicer",
    "lilbitdrop",
    "native_airdrop",
    "engineering_publication",
    "filesystem_watcher",
    "ci_publication",
}


def scoped_authorized(request: Request):
    expected = os.getenv("NEPTUNE_INGESTION_TOKEN", "")
    if not expected:
        raise HTTPException(503, "Scoped ingestion is not configured")
    # A shared operator token is not a scoped credential.
    operator = getattr(request.app.state, "auth_token", None)
    if operator and hmac.compare_digest(expected.encode(), operator.encode()):
        raise HTTPException(503, "Ingestion credential must be separate from operator credential")
    supplied = request.headers.get("x-api-key", "")
    if not supplied or not hmac.compare_digest(supplied.encode(), expected.encode()):
        raise HTTPException(401, "Ingestion authentication required")
    origin = request.headers.get("origin")
    if origin and (
        urlsplit(origin).scheme not in {"http", "https"}
        or urlsplit(origin).netloc.lower() != request.headers.get("host", "").lower()
    ):
        raise HTTPException(403, "Request origin is not allowed")


def receipt_id(sha, provider, source_uri, filename):
    identity = json.dumps([provider, source_uri, filename], separators=(",", ":")).encode()
    return sha + "." + hashlib.sha256(identity).hexdigest()


def receipt(archive, sha, identity):
    with archive.db() as db:
        rows = db.execute(
            "SELECT p.*,a.size,a.metadata AS archive_metadata,c.archived "
            "FROM artifact_provenance p "
            "JOIN fabrication_artifacts a ON a.sha256=p.sha256 "
            "JOIN artifact_custody c ON c.sha256=p.sha256 WHERE p.sha256=?",
            (sha,),
        )
        row = next(
            (
                row
                for row in rows
                if receipt_id(sha, row["provider"], row["source_uri"], row["filename"]) == identity
            ),
            None,
        )
    if row is None or not row["archived"]:
        raise HTTPException(404, "Archived submission receipt not found")
    archive.verified(sha)
    metadata = json.loads(row["archive_metadata"])
    processing = metadata.get("slicer_intake_processing")
    model = metadata.get("model_intake")
    gateway = None
    if row["provider"] == "filesystem_watcher" and row["source_uri"].startswith(
        "printbay-gateway:v1:"
    ):
        from .gateway_provenance import receipt as gateway_receipt

        gateway = gateway_receipt(metadata, row["source_uri"], sha)
    return {
        "schema_version": 1,
        "receipt_id": identity,
        "sha256": sha,
        "filename": row["filename"],
        "artifact_kind": row["artifact_kind"],
        "size": row["size"],
        "archived": True,
        "canonical_archive": "verified",
        "processing": processing["state"]
        if processing
        else model["state"]
        if model
        else "not_confirmed",
        "gallery": "models_registered"
        if (model and model.get("state") == "complete")
        or (processing and (processing.get("bodies") or processing.get("registered_bodies")))
        else "not_confirmed",
        **({"project_processing": processing} if processing else {}),
        **({"model_processing": model} if model else {}),
        **({"gateway_link": gateway} if gateway else {}),
        "first_seen": row["first_seen"],
        "last_seen": row["last_seen"],
        "printer_command_sent": False,
        "staged": False,
        "selected": False,
        "printing": False,
    }


def submit_stream(archive, submission, stream, validate_content=True):
    if validate_content:
        validate_transport_stream(stream, submission.filename)
    return FabricationIngestion(archive).submit(submission, stream)


def admission_gate(app):
    if not hasattr(app.state, "ingestion_gate"):
        app.state.ingestion_gate = asyncio.Semaphore(2)
    return app.state.ingestion_gate


def install(app, archive, legacy_auth):
    gate = admission_gate(app)

    @app.get("/api/fabrication/ingestion/capabilities", dependencies=[Depends(scoped_authorized)])
    def capabilities():
        return {
            "schema_version": 1,
            "max_bytes": MAX_BYTES,
            "formats": {
                kind: sorted(ARTIFACT_EXTENSIONS[kind] - TRANSPORT_EXCLUSIONS)
                for kind in sorted(TRANSPORT_KINDS)
            },
            "providers": sorted(PROVIDERS),
            "archive_only": True,
            "sha256_required": True,
            "processing": {
                "stl": "existing_surface_preview",
                "gcode": "existing_deposition_preview",
                "3mf": "unsliced_body_candidates; sliced_packages_require_orca_workflow",
                "obj": "candidate_registration_and_surface_preview",
                "step": "candidate_registration_and_header_metadata",
                "fcstd": "candidate_registration_and_embedded_thumbnail_when_present",
            },
        }

    @app.get(
        "/api/fabrication/ingestion/receipts/{identity}",
        dependencies=[Depends(scoped_authorized)],
    )
    async def lookup(identity: str):
        if not re.fullmatch(r"[a-f0-9]{64}\.[a-f0-9]{64}", identity):
            raise HTTPException(404, "Unknown receipt")
        try:
            return await asyncio.to_thread(receipt, archive, identity.split(".")[0], identity)
        except (OSError, ValueError) as error:
            raise HTTPException(409, "Archived bytes could not be verified") from error

    @app.post("/api/fabrication/ingest")
    async def ingest(request: Request, filename: str, artifact_kind: str | None = None):
        scoped = "x-api-key" in request.headers
        if scoped:
            scoped_authorized(request)
        else:
            # Existing trusted browser/publisher clients retain their original contract.
            await legacy_auth(request)
        if request.headers.get("content-type", "").split(";")[0] != "application/octet-stream":
            raise HTTPException(415, "Submit raw artifact bytes")
        provider = request.headers.get("x-artifact-provider", "http")
        if provider not in PROVIDERS:
            raise HTTPException(422, "Unsupported ingestion adapter")
        source_uri = request.headers.get("x-artifact-source", "upload:" + filename)
        expected = request.headers.get("x-content-sha256")
        declared_kind = artifact_kind
        if scoped and not expected:
            raise HTTPException(422, "X-Content-SHA256 required")
        try:
            if scoped:
                inferred = transport_kind(filename)
                if artifact_kind is not None and artifact_kind != inferred:
                    raise ValueError("Declared type does not match filename")
                artifact_kind = inferred
            if not scoped and artifact_kind is None:
                try:
                    artifact_kind = transport_kind(filename)
                except ValueError:
                    pass
            submission = ArtifactSubmission(
                filename,
                provider,
                source_uri,
                artifact_kind=artifact_kind or "execution_gcode",
                expected_sha256=expected,
            )
            submission.validate()
            lengths = request.headers.getlist("content-length")
            if scoped and (
                request.headers.get("transfer-encoding")
                or len(lengths) != 1
                or not re.fullmatch(r"[0-9]{1,10}", lengths[0])
            ):
                raise HTTPException(411, "One bounded Content-Length required")
            declared = int(lengths[0]) if lengths else None
            if declared is not None and not 0 < declared <= MAX_BYTES:
                raise HTTPException(413, "Artifact exceeds 50 MiB")
            reserve = max(0, int(os.getenv("NEPTUNE_ARCHIVE_MIN_FREE_BYTES", str(1024**3))))
            async with gate:
                if shutil.disk_usage(archive.root).free < reserve + 2 * (declared or MAX_BYTES):
                    raise HTTPException(507, "Canonical archive storage reserve would be violated")
                with tempfile.SpooledTemporaryFile(max_size=1024 * 1024) as stream:
                    size = 0
                    async with asyncio.timeout(300):
                        async for chunk in request.stream():
                            size += len(chunk)
                            if size > MAX_BYTES or (declared is not None and size > declared):
                                raise HTTPException(413, "Artifact exceeds declared limit")
                            stream.write(chunk)
                    if declared is not None and size != declared:
                        raise HTTPException(400, "Incomplete artifact")
                    stream.seek(0)
                    task = asyncio.create_task(
                        asyncio.to_thread(
                            submit_stream,
                            archive,
                            submission,
                            stream,
                            scoped
                            or (
                                declared_kind is None
                                and submission.artifact_kind
                                in {"manufacturing_geometry", "design_freecad", "slicer_project"}
                            ),
                        )
                    )
                    try:
                        sha = await asyncio.shield(task)
                    except asyncio.CancelledError:
                        await task
                        raise
            # Explicit publication clients register their own representations.
            # Transport uploads and the HMI model upload register candidates here.
            register_models = provider not in {
                "engineering_publication",
                "orca_slicer",
                "ci_publication",
            } and (scoped or declared_kind is None)
            if register_models and submission.artifact_kind in {
                "manufacturing_geometry",
                "design_freecad",
                "slicer_project",
            }:
                from .model_intake import process, register_original

                # Custody has already succeeded. Report downstream failures separately.
                try:
                    await process(
                        request.app,
                        register_original,
                        archive,
                        sha,
                        filename,
                        submission.artifact_kind,
                    )
                except (ValueError, OSError, KeyError, SyntaxError) as error:
                    with archive.db() as db:
                        row = db.execute(
                            "SELECT metadata FROM fabrication_artifacts WHERE sha256=?", (sha,)
                        ).fetchone()
                        data = json.loads(row[0])
                        data["model_intake"] = {"state": "failed", "reason": str(error)[:240]}
                        db.execute(
                            "UPDATE fabrication_artifacts SET metadata=? WHERE sha256=?",
                            (json.dumps(data), sha),
                        )
            if (
                scoped
                and provider == "filesystem_watcher"
                and source_uri.startswith("printbay-gateway:v1:")
            ):
                if submission.artifact_kind != "execution_gcode":
                    raise ValueError("Gateway slice provenance requires G-code")
                from .gateway_provenance import link

                await asyncio.to_thread(link, archive, sha, source_uri, filename)
            identity = receipt_id(sha, provider, source_uri, filename)
            return await asyncio.to_thread(receipt, archive, sha, identity)
        except TimeoutError as error:
            raise HTTPException(408, "Ingestion timed out; retry with the same identity") from error
        except (ValueError, LibraryImportError) as error:
            raise HTTPException(422, str(error)) from error
