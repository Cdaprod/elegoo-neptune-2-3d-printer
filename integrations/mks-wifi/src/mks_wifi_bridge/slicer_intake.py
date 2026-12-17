"""Scoped OrcaSlicer submission intake; Print intent never actuates the printer."""

import asyncio
import os
import shutil
from urllib.parse import quote

from fastapi import Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from starlette.datastructures import UploadFile

from .artifact_policy import transport_kind
from .fabrication_ingestion import ArtifactSubmission
from .ingestion_api import admission_gate, receipt, receipt_id, scoped_authorized, submit_stream
from .octoprint_local_import import MAX_IMPORT_BYTES


def install(app, archive):
    gate = admission_gate(app)
    processing_gate = asyncio.Semaphore(1)

    @app.get("/api/version", dependencies=[Depends(scoped_authorized)])
    def version():
        # Orca accepts an absent optional "text" field; do not impersonate an OctoPrint server.
        return {
            "api": "0.1",
            "application": "Neptune Observatory",
            "protocol": "OctoPrint-compatible intake",
            "capabilities": {
                "upload": True,
                "select": False,
                "print": "staging_only",
                "archive_first": True,
            },
        }

    @app.post("/api/files/local", dependencies=[Depends(scoped_authorized)])
    async def upload(request: Request):
        try:
            length = int(request.headers.get("content-length", ""))
        except ValueError as error:
            raise HTTPException(411, "A bounded Content-Length is required") from error
        if not 0 < length <= MAX_IMPORT_BYTES + 131072:
            raise HTTPException(413, "Slicer submission exceeds 50 MiB plus bounded form metadata")
        reserve = max(0, int(os.getenv("NEPTUNE_ARCHIVE_MIN_FREE_BYTES", str(1024**3))))
        if shutil.disk_usage(archive.root).free < reserve + 4 * length:
            raise HTTPException(507, "Canonical archive storage reserve would be violated")
        receive = request.receive
        received = 0

        async def bounded_receive():
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > length:
                    raise HTTPException(413, "Submission exceeds declared content length")
            return message

        request = Request(request.scope, receive=bounded_receive)
        async with gate:
            try:
                async with (
                    asyncio.timeout(300),
                    request.form(max_files=1, max_fields=8, max_part_size=16384) as form,
                ):
                    print_value = str(form.get("print", "false")).lower()
                    select_value = str(form.get("select", "false")).lower()
                    if print_value not in {"true", "1", "false", "0", ""} or select_value not in {
                        "true",
                        "1",
                        "false",
                        "0",
                        "",
                    }:
                        raise HTTPException(422, "Invalid OrcaSlicer print/select request flag")
                    # The native Print action submits a pending job. Neither flag
                    # may dispatch an OctoPrint command or select a physical file.
                    print_requested = print_value in {"true", "1"}
                    file = form.get("file")
                    if not isinstance(file, UploadFile) or not file.filename:
                        raise HTTPException(422, "One named manufacturing file is required")
                    if file.size is None or not 0 < file.size <= MAX_IMPORT_BYTES:
                        raise HTTPException(413, "Manufacturing file exceeds archive intake bound")
                    source_path = str(form.get("path", ""))
                    if (
                        len(source_path) > 512
                        or "\\" in source_path
                        or source_path.startswith("/")
                        or ".." in source_path.split("/")
                    ):
                        raise HTTPException(422, "Invalid source path")
                    plate = str(form.get("plateindex", ""))
                    if plate and (not plate.isdecimal() or not 1 <= int(plate) <= 100):
                        raise HTTPException(422, "Invalid plate index")
                    kind = transport_kind(file.filename)
                    if kind not in {"slicer_project", "execution_gcode"}:
                        raise ValueError("Orca host accepts G-code and 3MF only")
                    submission = ArtifactSubmission(
                        file.filename,
                        "orca_slicer",
                        "orca-host:" + quote(source_path + "/" + file.filename, safe="/"),
                        artifact_kind=kind,
                        expected_sha256=request.headers.get("x-content-sha256"),
                    )
                    await file.seek(0)
                    task = asyncio.create_task(
                        asyncio.to_thread(submit_stream, archive, submission, file.file)
                    )
                    try:
                        sha = await asyncio.shield(task)
                    except asyncio.CancelledError:
                        await task
                        raise
                    processing = None
                    if kind == "slicer_project":
                        from .slicer_library import ingest_sliced_project

                        async with processing_gate:
                            processor = asyncio.create_task(
                                asyncio.to_thread(ingest_sliced_project, archive, sha)
                            )
                            try:
                                processing = await asyncio.shield(processor)
                            except asyncio.CancelledError:
                                await processor
                                raise
                    staged = []
                    if print_requested:
                        if kind == "slicer_project":
                            if (
                                not isinstance(processing, dict)
                                or processing.get("state") != "complete"
                            ):
                                raise HTTPException(
                                    409,
                                    "Package archived but executable processing failed; "
                                    "no print job staged",
                                )
                            executables = processing.get("executables", [])
                            if not executables:
                                raise HTTPException(
                                    422, "Sliced package has no executable G-code to stage"
                                )
                            candidates = [
                                (entry["sha256"], str(entry["plate"]))
                                for entry in executables
                                if not plate or str(entry["plate"]) == plate
                            ]
                            if len(candidates) != (1 if plate else len(executables)):
                                raise HTTPException(
                                    422, "Requested plate has no exact registered executable"
                                )
                        else:
                            candidates = [(sha, None)]
                        # Exact executable identities, never filenames, determine stages.
                        for candidate, candidate_plate in candidates:
                            try:
                                stage = await asyncio.to_thread(
                                    archive.stage_slicer_submission,
                                    candidate,
                                    sha if kind == "slicer_project" else None,
                                    candidate_plate,
                                )
                            except (OSError, ValueError) as error:
                                raise HTTPException(409, str(error)) from error
                            staged.append(stage)
                    resource = "/api/fabrication/artifacts/" + sha + "/original"
                    identity = receipt_id(
                        sha, submission.provider, submission.source_uri, submission.filename
                    )
                    custody = await asyncio.to_thread(receipt, archive, sha, identity)
                    return JSONResponse(
                        {
                            **custody,
                            "project_processing": processing,
                            "done": True,
                            "archived": True,
                            "sha256": sha,
                            "selected": False,
                            "printing": False,
                            "staged": bool(staged),
                            "print_request_queued": bool(staged),
                            "stages": staged,
                            "printer_command_sent": False,
                            "files": {
                                "local": {
                                    "name": file.filename,
                                    "origin": "local",
                                    "storage_provider": "canonical_archive",
                                    "path": sha,
                                    "refs": {"resource": resource, "download": resource},
                                }
                            },
                        },
                        status_code=201,
                    )
            except TimeoutError as error:
                raise HTTPException(
                    408, "Slicer intake timed out; retry is content-idempotent"
                ) from error
            except ValueError as error:
                raise HTTPException(422, str(error)) from error
