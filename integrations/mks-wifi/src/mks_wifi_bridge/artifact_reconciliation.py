"""Bounded, archive-only reconciliation of reproducible display derivatives.

Originals, project extraction, slicing, approval and printer execution are never
modified here. Cache eviction is expected; recorded generation is not residency.
"""

import asyncio
import hashlib
import json
import logging
import re
import sqlite3
import time
from collections import Counter
from pathlib import Path

from .gcode_fabrication import CACHE_VERSION
from .preview_jobs import PreviewBusy, background_ready, render_background
from .slicer_library import VERSION as PROJECT_VERSION

VERSION = "reconcile-v1:" + CACHE_VERSION
MAX_ATTEMPTS = 3


def applicable(filename):
    suffix = Path(filename).suffix.lower()
    if suffix in {".gcode", ".gco", ".gc", ".g"}:
        return ("slice_settings", "toolpath", "toolpath_thumbnail")
    if suffix in {".stl", ".obj"}:
        return ("surface", "surface_thumbnail")
    return ()


def cache_present(archive, sha, kind, index=None):
    if kind == "source_integrity":
        if index is not None:
            row = index["integrity"].get(sha)
        else:
            with archive.db() as db:
                row = db.execute(
                    "SELECT size,mtime_ns FROM artifact_integrity_checks WHERE sha=?", (sha,)
                ).fetchone()
        if not row:
            return False
        try:
            path = archive.root / (sha + ".gcode")
            if not path.exists():
                path = archive.root / (sha + ".blob")
            stat = path.stat()
            return (stat.st_size, stat.st_mtime_ns) == (row["size"], row["mtime_ns"])
        except OSError:
            return False
    if kind == "project_refresh":
        if index is not None:
            row = index["projects"].get(sha)
            return bool(row and row["processor"] == PROJECT_VERSION)
        with archive.db() as db:
            row = db.execute(
                "SELECT processor FROM slicer_projects WHERE sha256=?", (sha,)
            ).fetchone()
            return bool(row and row[0] == PROJECT_VERSION)
    if kind == "slice_settings":
        if index is not None:
            return sha in index["settings"]
        with archive.db() as db:
            return bool(
                db.execute(
                    "SELECT 1 FROM slice_setting_observations WHERE sha=? AND version=?",
                    (sha, VERSION),
                ).fetchone()
            )
    if kind == "model_registration":
        if index is not None:
            return sha in index["registered"]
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


SETTING_KEYS = {
    "layer_height",
    "wall_generator",
    "enable_support",
    "support_on_build_plate_only",
    "support_type",
    "support_style",
    "support_top_z_distance",
    "support_bottom_z_distance",
    "support_object_xy_distance",
    "support_interface_top_layers",
    "nozzle_diameter",
}
SETTING_LINE = re.compile(r"^;\s*([a-z_]+)\s*=\s*([^\r\n]+)", re.I)


def observe_settings(path, metadata):
    """Read the embedded settings, retaining missing or conflicting evidence."""
    if path.stat().st_size > 50 * 1024**2:
        raise ValueError("G-code exceeds settings inspection budget")
    observed = {}
    with path.open(errors="replace") as stream:
        for i, line in enumerate(stream):
            if i >= 1_500_000:
                raise ValueError("G-code exceeds settings line budget")
            match = SETTING_LINE.match(line)
            if match and match[1].lower() in SETTING_KEYS:
                observed[match[1].lower()] = match[2].strip()[:80].lower()
    expected = []
    for claim in metadata.get("gateway_slice_claims", []):
        settings = (claim.get("qualification") or {}).get("settings") or {}
        if settings:
            expected.append({k: str(v).lower() for k, v in settings.items() if k in SETTING_KEYS})
    prior = metadata.get("manufacturing_qualification_audit") or {}
    if prior.get("requested_height") and prior.get("requested_wall_generator"):
        expected.append(
            {
                "layer_height": str(prior["requested_height"]).lower(),
                "wall_generator": str(prior["requested_wall_generator"]).lower(),
            }
        )

    def same(a, b):
        try:
            return abs(float(a) - float(b)) < 0.00001
        except (TypeError, ValueError):
            return a == b

    mismatch = sorted(
        {
            k
            for claim in expected
            for k, v in claim.items()
            if k in observed and not same(observed[k], v)
        }
    )
    missing = sorted({k for claim in expected for k in claim if k not in observed})
    status = (
        "incorrectly_classified"
        if mismatch
        else "unverified"
        if missing or not expected
        else "matches_requested"
    )
    return {"status": status, "observed": observed, "mismatch": mismatch, "missing": missing}


class Reconciler:
    def __init__(self, archive):
        self.archive = archive
        self.runtime = {"state": "starting", "last_scheduled_at": None}
        with archive.db() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS derivative_reconciliation(
                sha TEXT NOT NULL, kind TEXT NOT NULL, version TEXT NOT NULL,
                state TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0,
                next_at REAL NOT NULL DEFAULT 0, error TEXT, updated REAL NOT NULL,
                PRIMARY KEY(sha,kind,version))""")
            db.execute("""CREATE TABLE IF NOT EXISTS slice_setting_observations(
                sha TEXT NOT NULL,version TEXT NOT NULL,result TEXT NOT NULL,updated REAL NOT NULL,
                PRIMARY KEY(sha,version))""")
            db.execute("""CREATE TABLE IF NOT EXISTS artifact_integrity_checks(
                sha TEXT PRIMARY KEY,size INTEGER NOT NULL,mtime_ns INTEGER NOT NULL,
                checked_at REAL NOT NULL)""")

    def audit(self, sha=None):
        """Read-only inventory; paths and names are not identity evidence."""
        with self.archive.db() as db:
            rows = db.execute(
                """SELECT a.sha256,a.filename,a.metadata,c.artifact_kind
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
            settings = {
                r["sha"]: json.loads(r["result"])
                for r in db.execute(
                    "SELECT sha,result FROM slice_setting_observations WHERE version=?", (VERSION,)
                )
            }
            integrity = {
                r["sha"]: dict(r)
                for r in db.execute("SELECT sha,size,mtime_ns FROM artifact_integrity_checks")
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
                        "SELECT r.parent_sha256 FROM artifact_relationships r "
                        "JOIN artifact_custody c ON c.sha256=r.child_sha256 AND c.archived=1 "
                        "WHERE r.relationship IN ('derived_from','sliced_from')"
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
        index = {
            "integrity": integrity,
            "projects": projects,
            "settings": settings,
            "registered": registered,
        }
        items = []
        for row in rows:
            sha, name = row["sha256"], row["filename"]
            kinds = ("source_integrity",) + applicable(name)
            if sha in projects and projects[sha]["processor"] != PROJECT_VERSION:
                kinds += ("project_refresh",)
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
            metadata = json.loads(row["metadata"])
            qualification = settings.get(sha) or metadata.get("manufacturing_qualification_audit")
            if row["artifact_kind"] == "execution_gcode":
                entry["slice_qualification"] = qualification or {"status": "not_inspected"}
            for kind in kinds:
                record = jobs.get((sha, kind), {})
                entry["derivatives"][kind] = {
                    "resident": cache_present(self.archive, sha, kind, index),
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
            blockers = []
            if entry.get("project_processing") not in (None, "registered"):
                blockers.append(entry["project_processing"])
            if entry.get("preview") == "native_cad_renderer_unavailable":
                blockers.append(entry["preview"])
            if entry.get("source_link") == "unverified":
                blockers.append("source_relationship_unverified")
            if qualification and qualification.get("status") == "unverified":
                blockers.append("effective_slice_settings_unverified")
            if any(not plate["archived"] for plate in entry.get("plates", [])):
                blockers.append("plate_geometry_missing")
            if entry.get("registration") and "model_registration" not in kinds:
                blockers.append("registration_requires_review")
            blockers.extend(
                kind + ": " + (detail["error"] or "failed")
                for kind, detail in entry["derivatives"].items()
                if detail["state"] == "failed" and not detail["resident"]
            )
            if (qualification and qualification.get("status") == "incorrectly_classified") or (
                entry.get("project_processing") == "stale_processor_review_required"
            ):
                entry["classification"] = "stale"
            elif blockers:
                entry["classification"] = "blocked"
            elif any(
                d["state"] in ("running", "pending", "retry") and not d["resident"]
                for d in entry["derivatives"].values()
            ):
                entry["classification"] = "processing"
            elif any(not d["resident"] for d in entry["derivatives"].values()):
                entry["classification"] = "incomplete"
            else:
                entry["classification"] = "complete"
            entry["blockers"] = blockers
            items.append(entry)
        return items

    def status(self):
        items = self.audit()
        return {
            "assets": len(items),
            "classifications": dict(Counter(item["classification"] for item in items)),
            "derivative_states": dict(
                Counter(
                    detail["state"] for item in items for detail in item["derivatives"].values()
                )
            ),
            "worker": dict(self.runtime),
            "scope": "Archived originals; cache residency and recorded checks, not print readiness",
        }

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
                    if kind == "source_integrity":
                        db.execute(
                            """UPDATE derivative_reconciliation SET state='pending',attempts=0,
                            next_at=0,error=NULL,updated=? WHERE sha=? AND kind=? AND version=?
                            AND state IN ('complete','evicted')""",
                            (now, item["sha256"], kind, VERSION),
                        )

    def step(self, *, allow_previews=True):
        now = time.time()
        with self.archive.db() as db:
            db.execute("BEGIN IMMEDIATE")
            # A process may have stopped while rendering. Rendering is idempotent.
            db.execute(
                """UPDATE derivative_reconciliation SET state='pending'
                WHERE version=? AND state='running' AND updated<?""",
                (VERSION, now - 3600),
            )
            # Integrity and settings checks do not use the preview pool. Keep
            # them moving while interactive rendering occupies that pool.
            kinds = "" if allow_previews else " AND kind IN ('source_integrity','slice_settings')"
            row = db.execute(
                """SELECT * FROM derivative_reconciliation
                WHERE version=? AND state IN ('pending','retry') AND next_at<=?"""
                + kinds
                + " ORDER BY updated,sha,kind LIMIT 1",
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
            if kind == "source_integrity":
                stat = self.archive.verified(sha).stat()
                with self.archive.db() as db:
                    db.execute(
                        "INSERT OR REPLACE INTO artifact_integrity_checks VALUES(?,?,?,?)",
                        (sha, stat.st_size, stat.st_mtime_ns, time.time()),
                    )
            elif kind == "model_registration":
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
            elif kind == "project_refresh":
                from .slicer_library import ingest_sliced_project, refresh_registered_project

                def refresh():
                    refresh_registered_project(self.archive, sha)
                    result = ingest_sliced_project(self.archive, sha)
                    if result["state"] != "complete":
                        raise OSError(result.get("reason", "Project refresh failed"))

                render_background(("project", sha, PROJECT_VERSION), refresh)
            elif kind == "slice_settings":
                with self.archive.db() as db:
                    metadata = json.loads(
                        db.execute(
                            "SELECT metadata FROM fabrication_artifacts WHERE sha256=?", (sha,)
                        ).fetchone()[0]
                    )
                result = observe_settings(self.archive.verified(sha), metadata)
                with self.archive.db() as db:
                    db.execute(
                        "INSERT OR REPLACE INTO slice_setting_observations VALUES(?,?,?,?)",
                        (sha, VERSION, json.dumps(result), time.time()),
                    )
            elif kind.startswith("surface"):
                from .engineering_preview import EngineeringPreview

                preview = EngineeringPreview(self.archive)
                render_background(
                    ("surface", sha, "geometry" if kind == "surface" else "thumbnail"),
                    preview.geometry if kind == "surface" else preview.thumbnail,
                    sha,
                )
            else:
                path = self.archive.preview_source(sha)
                relative = path.relative_to(self.archive.root).as_posix()
                if kind == "toolpath":
                    render_background(
                        ("archive", sha, "geometry"), self.archive.previews.geometry, relative
                    )
                else:
                    render_background(
                        ("archive", sha, "thumbnail", "png"),
                        self.archive.previews.raster_preview,
                        relative,
                    )
            if not cache_present(self.archive, sha, kind):
                raise OSError("Derivative cache was not persisted")
            state, error, retry = "complete", None, 0
        except PreviewBusy:
            with self.archive.db() as db:
                db.execute(
                    """UPDATE derivative_reconciliation SET state='pending',
                    attempts=MAX(0,attempts-1),next_at=?,updated=?
                    WHERE sha=? AND kind=? AND version=?""",
                    (time.time() + 30, time.time(), sha, kind, VERSION),
                )
            return False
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
        # The single Observatory worker owns this queue. Recover interrupted
        # idempotent work immediately on process restart.
        with self.archive.db() as db:
            db.execute(
                "UPDATE derivative_reconciliation SET state='pending',next_at=0 "
                "WHERE version=? AND state='running'",
                (VERSION,),
            )
        next_schedule = 0
        while True:
            worked = False
            try:
                if await asyncio.to_thread(
                    background_ready, self.archive.root, allow_interactive=True
                ):
                    self.runtime["state"] = "processing"
                    if time.monotonic() >= next_schedule:
                        await asyncio.to_thread(self.schedule)
                        self.runtime["last_scheduled_at"] = time.time()
                        next_schedule = time.monotonic() + 300
                    previews_ready = await asyncio.to_thread(background_ready, self.archive.root)
                    worked = await asyncio.to_thread(self.step, allow_previews=previews_ready)
                    self.runtime["state"] = "idle"
                else:
                    self.runtime["state"] = "deferred_for_resources_or_interactive_preview"
            except (OSError, sqlite3.Error):
                self.runtime["state"] = "storage_unavailable"
                logging.getLogger(__name__).exception("Artifact reconciliation unavailable")
            # Recheck resources between individual jobs. Idle or deferred
            # workers back off; a populated queue need not wait 30 seconds
            # after every successful job.
            await asyncio.sleep(1 if worked else 30)
