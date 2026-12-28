"""Register archived unsliced originals as unapproved model observations."""

import io
import json
import re
import uuid
from pathlib import Path
from zipfile import ZipFile

from .fabrication_archive import now
from .model_registry import ModelRegistry
from .slicer_library import xml


def processing_gate(app):
    import asyncio

    if not hasattr(app.state, "model_intake_gate"):
        app.state.model_intake_gate = asyncio.Semaphore(1)
    return app.state.model_intake_gate


async def process(app, function, *args):
    import asyncio

    async with processing_gate(app):
        task = asyncio.create_task(asyncio.to_thread(function, *args))
        try:
            return await asyncio.shield(task)
        except asyncio.CancelledError:
            await task
            raise


def backfill(archive, after=""):
    """Register a bounded page of existing transport originals, never derivatives."""
    from .artifact_policy import validate_transport_content

    if after and not re.fullmatch(r"[a-f0-9]{64}", after):
        raise ValueError("Invalid model intake cursor")
    with archive.db() as db:
        rows = db.execute(
            "SELECT a.sha256,a.filename,c.artifact_kind FROM fabrication_artifacts a "
            "JOIN artifact_custody c ON c.sha256=a.sha256 "
            "WHERE c.archived=1 AND c.artifact_kind IN "
            "('manufacturing_geometry','design_freecad','slicer_project') AND a.sha256>? "
            "AND EXISTS(SELECT 1 FROM artifact_provenance p WHERE p.sha256=a.sha256 AND "
            "p.provider IN ('http','lilbitdrop','native_airdrop','filesystem_watcher')) "
            "AND NOT EXISTS(SELECT 1 FROM model_representations r WHERE r.sha256=a.sha256 "
            "AND r.active=1) ORDER BY a.sha256 LIMIT 11",
            (after,),
        ).fetchall()
    results = []
    for row in rows[:10]:
        try:
            path = archive.verified(row["sha256"])
            validate_transport_content(path, row["filename"])
            result = register_original(
                archive, row["sha256"], row["filename"], row["artifact_kind"]
            )
            results.append({"sha256": row["sha256"], "state": result["state"]})
        except (ValueError, OSError, KeyError, SyntaxError) as error:
            results.append({"sha256": row["sha256"], "state": "failed", "reason": str(error)[:240]})
    return {"items": results, "next": rows[9]["sha256"] if len(rows) > 10 else None}


def describe(path, suffix):
    """Read bounded descriptive fields without opening CAD applications."""
    data = path.read_bytes()
    result = {"format": suffix.lstrip("."), "preview": "unavailable"}
    if suffix == ".stl":
        result["preview"] = "surface"
    elif suffix == ".obj":
        result["preview"] = "surface"
    elif suffix in {".step", ".stp"}:
        header = data[:65536].decode("latin-1")
        for key in ("FILE_NAME", "FILE_DESCRIPTION", "FILE_SCHEMA"):
            match = re.search(r"\b" + key + r"\s*\((.{0,4096}?)\)\s*;", header, re.S)
            if match:
                result[key.lower()] = " ".join(match[1].split())[:512]
    elif suffix == ".fcstd":
        with ZipFile(io.BytesIO(data)) as package:
            info = package.getinfo("Document.xml")
            if info.file_size > 16 * 1024**2:
                raise ValueError("FreeCAD document metadata exceeds limit")
            root = xml(package.read(info))
            result["object_count"] = len(root.findall("./Objects/Object"))
            result["embedded_thumbnail"] = "thumbnails/Thumbnail.png" in package.namelist()
            if result["embedded_thumbnail"]:
                result["preview"] = "embedded_thumbnail"
    return result


def register_original(archive, sha, filename, kind):
    """One provisional model per exact original; never infer revision equivalence."""
    suffix = Path(filename).suffix.lower()
    if suffix == ".3mf":
        with ZipFile(archive.verified(sha)) as package:
            if any(
                name.lower().endswith((".gcode", ".gco", ".gc", ".g"))
                for name in package.namelist()
            ):
                return {"state": "requires_sliced_project_workflow"}
        from .slicer_library import ingest_sliced_project

        return ingest_sliced_project(archive, sha, provider="model_3mf_processor")
    roles = {
        ".stl": "manufacturing_geometry",
        ".obj": "manufacturing_geometry",
        ".step": "native_design",
        ".stp": "native_design",
        ".fcstd": "native_design",
    }
    if suffix not in roles or kind not in {"manufacturing_geometry", "design_freecad"}:
        raise ValueError("Unsupported model original")
    details = describe(archive.verified(sha), suffix)
    registry = ModelRegistry(archive)
    with archive.db() as db:
        db.execute("""CREATE TABLE IF NOT EXISTS model_original_intake(
            sha256 TEXT PRIMARY KEY REFERENCES fabrication_artifacts(sha256),
            model_id TEXT NOT NULL REFERENCES models(id),
            revision_id TEXT NOT NULL REFERENCES model_revisions(id))""")
        db.execute("BEGIN IMMEDIATE")
        existing = db.execute(
            "SELECT model_id,revision_id FROM model_original_intake WHERE sha256=?", (sha,)
        ).fetchone()
        if existing:
            model, revision = existing
        else:
            model, revision = uuid.uuid4().hex, uuid.uuid4().hex
            name = Path(filename).stem[:160] or sha[:12]
            db.execute("INSERT INTO models VALUES(?,?,?)", (model, name, now()))
            db.execute(
                "INSERT INTO model_identity_status VALUES(?,?,?)",
                (model, "candidate", "Exact archived original; identity and authority unapproved"),
            )
            db.execute(
                "INSERT INTO model_revisions VALUES(?,?,?,?)",
                (revision, model, "Original observation", now()),
            )
            db.execute(
                "INSERT INTO model_representations VALUES(?,?,?,1)", (revision, sha, roles[suffix])
            )
            db.execute("INSERT INTO model_original_intake VALUES(?,?,?)", (sha, model, revision))
            registry.audit(db, "register_original_candidate", {"sha256": sha, "model_id": model})
        row = db.execute(
            "SELECT metadata FROM fabrication_artifacts WHERE sha256=?", (sha,)
        ).fetchone()
        metadata = json.loads(row[0])
        metadata["model_intake"] = {
            "state": "complete",
            "model_id": model,
            "revision_id": revision,
            "description": details,
        }
        db.execute(
            "UPDATE fabrication_artifacts SET metadata=? WHERE sha256=?",
            (json.dumps(metadata), sha),
        )
    return metadata["model_intake"]


def embedded_thumbnail(archive, sha):
    from PIL import Image

    with ZipFile(archive.verified(sha)) as package:
        info = package.getinfo("thumbnails/Thumbnail.png")
        if info.file_size > 8 * 1024**2:
            raise ValueError("Thumbnail exceeds limit")
        with Image.open(io.BytesIO(package.read(info))) as image:
            if image.format != "PNG" or image.width * image.height > 4_000_000:
                raise ValueError("Unsupported thumbnail")
            output = io.BytesIO()
            image.convert("RGB").save(output, format="PNG")
            return output.getvalue()
