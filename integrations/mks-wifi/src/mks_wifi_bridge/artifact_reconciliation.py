"""Bounded, archive-only reconciliation of reproducible display derivatives.

Originals, project extraction, slicing, approval and printer execution are never
modified here. Cache eviction is expected; recorded generation is not residency.
"""

import asyncio
import hashlib
import json
import logging
import sqlite3
import time
from pathlib import Path

from .gcode_fabrication import CACHE_VERSION
from .slicer_library import VERSION as PROJECT_VERSION

VERSION = "reconcile-v1:" + CACHE_VERSION
MAX_ATTEMPTS = 3


def applicable(filename):
    suffix = Path(filename).suffix.lower()
    if suffix in {".gcode", ".gco", ".gc", ".g"}:
        return ("toolpath", "toolpath_thumbnail")
    if suffix in {".stl", ".obj"}:
        return ("surface", "surface_thumbnail")
    return ()


def cache_present(archive, sha, kind):
    if kind == "model_registration":
        with archive.db() as db:
            return bool(
                db.execute(
                    "SELECT 1 FROM model_representations WHERE sha256=? AND active=1", (sha,)
                ).fetchone()
            )
    cache = archive.root / "derivatives"
    if kind in {"surface", "surface_thumbnail"}:
        return (
            cache / ("stl-surface-v2-" + sha + (".json" if kind == "surface" else ".png"))
        ).is_file()
    source = archive.root / (sha + ".gcode")
    if not source.is_file():
        source = cache / "sources" / (sha + ".gcode")
    try:
        stat = source.stat()
        key = hashlib.sha256(
            "\0".join(
                map(
                    str,
                    (
                        CACHE_VERSION,
                        source.relative_to(archive.root).as_posix(),
                        stat.st_size,
                        stat.st_mtime_ns,
                        stat.st_ctime_ns,
                    ),
                )
            ).encode()
        ).hexdigest()
    except OSError:
        return False
    return (cache / (key + (".json" if kind == "toolpath" else "-raster-v1-iso.png"))).is_file()


class Reconciler:
    def __init__(self, archive):
        self.archive = archive
        with archive.db() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS derivative_reconciliation(
                sha TEXT NOT NULL, kind TEXT NOT NULL, version TEXT NOT NULL,
                state TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0,
                next_at REAL NOT NULL DEFAULT 0, error TEXT, updated REAL NOT NULL,
                PRIMARY KEY(sha,kind,version))""")

    def audit(self, sha=None):
        """Read-only inventory; paths and names are not identity evidence."""
        with self.archive.db() as db:
            rows = db.execute(
                """SELECT a.sha256,a.filename,c.artifact_kind
                FROM fabrication_artifacts a JOIN artifact_custody c ON c.sha256=a.sha256
                WHERE c.archived=1 AND (? IS NULL OR a.sha256=?) ORDER BY a.sha256""",
                (sha, sha),
            ).fetchall()
            jobs = {
                (r["sha"], r["kind"]): dict(r)
                for r in db.execute(
                    "SELECT * FROM derivative_reconciliation WHERE version=?", (VERSION,)
                )
            }
            tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            projects = (
                {
                    r["sha256"]: dict(r)
                    for r in db.execute("SELECT sha256,processor,manifest FROM slicer_projects")
                }
                if "slicer_projects" in tables
                else {}
            )
            archived = {
                r[0] for r in db.execute("SELECT sha256 FROM artifact_custody WHERE archived=1")
            }
            linked = (
                {
                    r[0]
                    for r in db.execute(
                        "SELECT parent_sha256 FROM artifact_relationships "
                        "WHERE relationship IN ('derived_from','sliced_from')"
                    )
                }
                if "artifact_relationships" in tables
                else set()
            )
            registered = (
                {
                    r[0]
                    for r in db.execute(
                        "SELECT DISTINCT sha256 FROM model_representations WHERE active=1"
                    )
                }
                if "model_representations" in tables
                else set()
            )
            transport = {
                r[0]
                for r in db.execute("""SELECT DISTINCT sha256 FROM artifact_provenance
                WHERE provider IN ('http','lilbitdrop','native_airdrop','filesystem_watcher')""")
            }
        items = []
        for row in rows:
            sha, name = row["sha256"], row["filename"]
            kinds = applicable(name)
            if (
                sha in transport
                and sha not in registered
                and row["artifact_kind"] in {"manufacturing_geometry", "design_freecad"}
                and Path(name).suffix.lower() in {".stl", ".obj", ".step", ".stp", ".fcstd"}
            ):
                kinds += ("model_registration",)
            entry = {
                "sha256": sha,
                "filename": name,
                "kind": row["artifact_kind"],
                "registered": sha in registered,
                "derivatives": {},
            }
            for kind in kinds:
                record = jobs.get((sha, kind), {})
                entry["derivatives"][kind] = {
                    "resident": cache_present(self.archive, sha, kind),
                    "state": record.get("state", "untracked"),
                    "error": record.get("error"),
                }
            if name.lower().endswith(".3mf"):
                project = projects.get(sha)
                entry["project_processing"] = (
                    "explicit_processing_required"
                    if not project
                    else "stale_processor_review_required"
                    if project["processor"] != PROJECT_VERSION
                    else "registered"
                )
                if project:
                    try:
                        manifest = json.loads(project["manifest"])
                        plates = manifest.get("plates", [])
                        entry["plates"] = [
                            {
                                "id": p.get("id"),
                                "geometry_sha256": p.get("sha256"),
                                "archived": p.get("sha256") in archived,
                            }
                            for p in plates
                        ]
                        entry["body_count"] = len(manifest.get("bodies", []))
                    except (ValueError, TypeError, AttributeError):
                        entry["project_processing"] = "invalid_manifest_review_required"
            elif name.lower().endswith((".step", ".stp", ".fcstd")):
                entry["preview"] = "native_cad_renderer_unavailable"
            if row["artifact_kind"] == "execution_gcode":
                entry["source_link"] = "recorded" if sha in linked else "unverified"
            if row["artifact_kind"] == "manufacturing_geometry" and sha not in registered:
                entry["registration"] = "review_intake"
            items.append(entry)
        return items

    def schedule(self):
        items = self.audit()
        now = time.time()
        with self.archive.db() as db:
            for item in items:
                for kind, info in item["derivatives"].items():
                    if info["resident"]:
                        continue
                    db.execute(
                        """INSERT OR IGNORE INTO derivative_reconciliation
                        (sha,kind,version,state,updated) VALUES(?,?,?,'pending',?)""",
                        (item["sha256"], kind, VERSION, now),
                    )
                    # Cache eviction is normal. Do not regenerate forever when the
                    # bounded cache cannot hold the entire archive.
                    db.execute(
                        """UPDATE derivative_reconciliation SET state='evicted',
                        error='Cache evicted; available on demand',updated=?
                        WHERE sha=? AND kind=? AND version=? AND state='complete'""",
                        (now, item["sha256"], kind, VERSION),
                    )

    def step(self):
        now = time.time()
        with self.archive.db() as db:
            db.execute("BEGIN IMMEDIATE")
            # A process may have stopped while rendering. Rendering is idempotent.
            db.execute(
                """UPDATE derivative_reconciliation SET state='pending'
                WHERE version=? AND state='running' AND updated<?""",
                (VERSION, now - 3600),
            )
            row = db.execute(
                """SELECT * FROM derivative_reconciliation
                WHERE version=? AND state IN ('pending','retry') AND next_at<=?
                ORDER BY updated,sha,kind LIMIT 1""",
                (VERSION, now),
            ).fetchone()
            if not row:
                return False
            sha, kind = row["sha"], row["kind"]
            db.execute(
                """UPDATE derivative_reconciliation SET state='running',
                attempts=attempts+1,updated=? WHERE sha=? AND kind=? AND version=?""",
                (now, sha, kind, VERSION),
            )
        try:
            # Verify canonical bytes before every derived operation.
            self.archive.verified(sha)
            if kind == "model_registration":
                from .artifact_policy import validate_transport_content
                from .model_intake import register_original

                with self.archive.db() as db:
                    asset = db.execute(
                        """SELECT a.filename,c.artifact_kind FROM fabrication_artifacts a
                        JOIN artifact_custody c ON c.sha256=a.sha256
                        WHERE a.sha256=? AND c.archived=1""",
                        (sha,),
                    ).fetchone()
                if not asset or Path(asset["filename"]).suffix.lower() not in {
                    ".stl",
                    ".obj",
                    ".step",
                    ".stp",
                    ".fcstd",
                }:
                    raise ValueError("Unsupported registration; explicit review required")
                validate_transport_content(self.archive.verified(sha), asset["filename"])
                register_original(self.archive, sha, asset["filename"], asset["artifact_kind"])
            elif kind.startswith("surface"):
                from .engineering_preview import EngineeringPreview

                preview = EngineeringPreview(self.archive)
                (preview.geometry if kind == "surface" else preview.thumbnail)(sha)
            else:
                path = self.archive.preview_source(sha)
                relative = path.relative_to(self.archive.root).as_posix()
                if kind == "toolpath":
                    self.archive.previews.geometry(relative)
                else:
                    self.archive.previews.raster_preview(relative)
            if not cache_present(self.archive, sha, kind):
                raise OSError("Derivative cache was not persisted")
            state, error, retry = "complete", None, 0
        except (ValueError, OSError, RuntimeError, ImportError, KeyError, TypeError) as exc:
            attempts = row["attempts"] + 1
            state = (
                "failed"
                if isinstance(exc, (ValueError, KeyError, TypeError)) or attempts >= MAX_ATTEMPTS
                else "retry"
            )
            error = str(exc)[:240]
            retry = time.time() + min(3600, 30 * 2**attempts)
        with self.archive.db() as db:
            db.execute(
                """UPDATE derivative_reconciliation SET state=?,error=?,next_at=?,updated=?
                WHERE sha=? AND kind=? AND version=?""",
                (state, error, retry, time.time(), sha, kind, VERSION),
            )
        return True

    async def run(self):
        # One bounded renderer at a time; yield between jobs on the Pi.
        while True:
            try:
                await asyncio.to_thread(self.schedule)
                await asyncio.to_thread(self.step)
            except (OSError, sqlite3.Error):
                logging.getLogger(__name__).exception("Artifact reconciliation unavailable")
            await asyncio.sleep(30)
