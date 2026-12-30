"""Model-centric declarations in the existing fabrication database; no source execution."""

import hashlib
import json
import uuid

from .fabrication_archive import now

ROLES = {
    "native_design",
    "parameters",
    "manufacturing_geometry",
    "slicer_configuration",
    "executable_gcode",
    "as_built",
    "presentation",
}


class ModelRegistry:
    def __init__(self, archive):
        self.archive = archive
        with archive.db() as db:
            db.executescript("""
                INSERT OR IGNORE INTO fabrication_schema VALUES(6);
                CREATE TABLE IF NOT EXISTS models(id TEXT PRIMARY KEY,name TEXT NOT NULL,created_at
                TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS model_identity_status(
                    model_id TEXT PRIMARY KEY REFERENCES models(id),state TEXT NOT NULL,
                    evidence TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS model_revisions(id TEXT PRIMARY KEY,model_id TEXT
                NOT NULL
                REFERENCES models(id),label TEXT NOT NULL,created_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS revision_parents(revision_id TEXT REFERENCES
                model_revisions(id),parent_id TEXT REFERENCES model_revisions(id),PRIMARY
                KEY(revision_id,parent_id));
                CREATE TABLE IF NOT EXISTS model_representations(revision_id TEXT REFERENCES
                model_revisions(id),sha256 TEXT NOT NULL,role TEXT NOT NULL,active INTEGER NOT
                NULL,PRIMARY KEY(revision_id,sha256,role));
                CREATE TABLE IF NOT EXISTS model_authority(id TEXT PRIMARY KEY,revision_id TEXT
                REFERENCES model_revisions(id),role TEXT NOT NULL,sha256 TEXT NOT NULL,state
                TEXT NOT
                NULL,created_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS model_components(assembly_revision_id TEXT REFERENCES
                model_revisions(id),component_revision_id TEXT REFERENCES model_revisions(id),label
                TEXT NOT NULL,PRIMARY KEY(assembly_revision_id,component_revision_id,label));
                CREATE TABLE IF NOT EXISTS model_contexts(model_id TEXT REFERENCES
                models(id),context
                TEXT NOT NULL,PRIMARY KEY(model_id,context));
                CREATE TABLE IF NOT EXISTS fabrication_baselines(id TEXT PRIMARY
                KEY,revision_id TEXT
                REFERENCES model_revisions(id),manifest TEXT NOT NULL,approved_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS source_file_observations(
                    discovery_id TEXT NOT NULL,sha256 TEXT REFERENCES fabrication_artifacts(sha256),
                    source_host TEXT NOT NULL,path TEXT NOT NULL,metadata TEXT NOT NULL,
                    PRIMARY KEY(discovery_id,sha256));
                CREATE TABLE IF NOT EXISTS registry_audit(id TEXT PRIMARY KEY,action TEXT NOT
                NULL,payload TEXT NOT NULL,created_at TEXT NOT NULL);
            """)

    @staticmethod
    def text(value, limit=160):
        if (
            not isinstance(value, str)
            or not value.strip()
            or len(value) > limit
            or any(ord(c) < 32 for c in value)
        ):
            raise ValueError("Invalid declaration text")
        return value.strip()

    @staticmethod
    def digest(value):
        if (
            not isinstance(value, str)
            or len(value) != 64
            or any(c not in "0123456789abcdef" for c in value)
        ):
            raise ValueError("Invalid artifact digest")
        return value

    @staticmethod
    def audit(db, action, payload):
        db.execute(
            "INSERT INTO registry_audit VALUES(?,?,?,?)",
            (uuid.uuid4().hex, action, json.dumps(payload, sort_keys=True), now()),
        )

    def create(self, name, contexts=()):
        name = self.text(name)
        if not isinstance(contexts, (list, tuple)):
            raise ValueError("Contexts must be an optional list")
        contexts = [self.text(c, 2048) for c in contexts]
        if len(contexts) > 30:
            raise ValueError("Too many organizational contexts")
        identity = uuid.uuid4().hex
        with self.archive.db() as db:
            db.execute("INSERT INTO models VALUES(?,?,?)", (identity, name, now()))
            for context in contexts:
                db.execute("INSERT OR IGNORE INTO model_contexts VALUES(?,?)", (identity, context))
            self.audit(db, "create_model", {"model_id": identity})
        return {"id": identity, "name": name}

    def rename(self, model_id, name):
        name = self.text(name)
        with self.archive.db() as db:
            if not db.execute("UPDATE models SET name=? WHERE id=?", (name, model_id)).rowcount:
                raise ValueError("Unknown model")
            self.audit(db, "rename_model", {"model_id": model_id, "name": name})
        return {"id": model_id, "name": name}

    def resolve_identity(self, model_id, confirmation):
        if confirmation != "RESOLVE " + model_id:
            raise ValueError("Explicit model identity confirmation required")
        with self.archive.db() as db:
            if not db.execute("SELECT 1 FROM models WHERE id=?", (model_id,)).fetchone():
                raise ValueError("Unknown model")
            db.execute(
                "INSERT OR REPLACE INTO model_identity_status VALUES(?,?,?)",
                (model_id, "operator_declared", "Explicit operator identity confirmation"),
            )
            self.audit(db, "resolve_identity", {"model_id": model_id})
        return {"id": model_id, "state": "operator_declared", "authority_approved": False}

    def declare_origin(self, model_id, classification, evidence):
        if classification not in {"unclassified", "self_designed", "third_party"}:
            raise ValueError("Unknown design origin classification")
        evidence = self.text(evidence, 2000)
        with self.archive.db() as db:
            if not db.execute("SELECT 1 FROM models WHERE id=?", (model_id,)).fetchone():
                raise ValueError("Unknown model")
            self.audit(
                db,
                "declare_model_origin",
                {
                    "model_id": model_id,
                    "classification": classification,
                    "evidence": evidence,
                    "source": "operator_declaration",
                },
            )
        return {"classification": classification, "source": "operator_declaration"}

    def observe_sources(self, observations):
        if not isinstance(observations, list) or not 1 <= len(observations) <= 50:
            raise ValueError("Supply 1–50 source observations")
        import hashlib

        with self.archive.db() as db:
            for item in observations:
                if (
                    not isinstance(item, dict)
                    or not {"sha256", "path", "source_host", "size_bytes"} <= item.keys()
                    or type(item["size_bytes"]) is not int
                ):
                    raise ValueError("Malformed source observation")
                sha = self.digest(item["sha256"])
                path, host = self.text(item["path"], 2048), self.text(item["source_host"], 100)
                row = db.execute(
                    "SELECT size FROM fabrication_artifacts WHERE sha256=?", (sha,)
                ).fetchone()
                if row is None or row[0] != item["size_bytes"]:
                    raise ValueError("Observation must reference an existing exact artifact")
                for key in ("mtime_ns", "ctime_ns", "birthtime_ns"):
                    if item.get(key) is not None and (
                        type(item[key]) is not int or not 0 <= item[key] <= 2**63 - 1
                    ):
                        raise ValueError("Invalid source timestamp")
                identity = hashlib.sha256((host + "\0" + path).encode()).hexdigest()
                old = db.execute(
                    "SELECT metadata FROM source_file_observations WHERE "
                    "discovery_id=? AND sha256=?",
                    (identity, sha),
                ).fetchone()
                metadata = {
                    **(json.loads(old[0]) if old else {}),
                    **item,
                    "observation_kind": "filesystem_evidence",
                    "observed_at": now(),
                }
                db.execute(
                    "INSERT OR REPLACE INTO source_file_observations VALUES(?,?,?,?,?)",
                    (identity, sha, host, path, json.dumps(metadata)),
                )
            self.audit(db, "observe_sources", {"count": len(observations)})
        return {"observed": len(observations), "original_files_modified": False}

    def revision(self, model_id, label, parents=()):
        label = self.text(label)
        if not isinstance(parents, (list, tuple)):
            raise ValueError("Parents must be a revision list")
        if len(parents) > 8:
            raise ValueError("Too many parent revisions")
        identity = uuid.uuid4().hex
        with self.archive.db() as db:
            for parent in parents:
                row = db.execute(
                    "SELECT model_id FROM model_revisions WHERE id=?", (parent,)
                ).fetchone()
                if row is None or row[0] != model_id:
                    raise ValueError("Revision parents must belong to the same model")
            db.execute(
                "INSERT INTO model_revisions VALUES(?,?,?,?)", (identity, model_id, label, now())
            )
            for parent in set(parents):
                db.execute("INSERT INTO revision_parents VALUES(?,?)", (identity, parent))
            self.audit(db, "create_revision", {"revision_id": identity, "model_id": model_id})
        return {"id": identity, "model_id": model_id, "label": label}

    def representation(self, revision_id, sha, role, active=True):
        self.digest(sha)
        if role not in ROLES or type(active) is not bool:
            raise ValueError("Invalid representation role/state")
        with self.archive.db() as db:
            if (
                not active
                and db.execute(
                    "SELECT 1 FROM model_authority WHERE revision_id=? AND sha256=? AND "
                    "role=? AND state='approved'",
                    (revision_id, sha, role),
                ).fetchone()
            ):
                raise ValueError("Supersede approved authority before detaching its representation")
            db.execute(
                "INSERT INTO model_representations VALUES(?,?,?,?) ON "
                "CONFLICT(revision_id,sha256,role) DO UPDATE SET active=excluded.active",
                (revision_id, sha, role, int(active)),
            )
            self.audit(
                db,
                "representation",
                {"revision_id": revision_id, "sha256": sha, "role": role, "active": active},
            )
        return {"sha256": sha, "role": role, "active": active}

    def authority(self, revision_id, sha, role, approve=False):
        self.digest(sha)
        if role not in ROLES or type(approve) is not bool:
            raise ValueError("Invalid authority declaration")
        if approve:
            with self.archive.db() as db:
                if not db.execute(
                    "SELECT 1 FROM fabrication_artifacts WHERE sha256=?", (sha,)
                ).fetchone():
                    raise ValueError("Approve only a fingerprinted artifact declaration")
        identity = uuid.uuid4().hex
        with self.archive.db() as db:
            if not db.execute(
                "SELECT 1 FROM model_representations WHERE revision_id=? AND sha256=? "
                "AND role=? AND active=1",
                (revision_id, sha, role),
            ).fetchone():
                raise ValueError("Declare an active representation first")
            if approve:
                db.execute(
                    "UPDATE model_authority SET state='superseded' WHERE revision_id=? AND "
                    "role=? AND state='approved'",
                    (revision_id, role),
                )
            db.execute(
                "INSERT INTO model_authority VALUES(?,?,?,?,?,?)",
                (identity, revision_id, role, sha, "approved" if approve else "candidate", now()),
            )
            self.audit(
                db,
                "authority",
                {"id": identity, "approved": approve, "source": "operator_supplied"},
            )
        return {"id": identity, "state": "approved" if approve else "candidate"}

    def component(self, assembly, component, label):
        label = self.text(label)
        with self.archive.db() as db:
            cycle = db.execute(
                "WITH RECURSIVE children(id) AS (SELECT component_revision_id FROM "
                "model_components WHERE assembly_revision_id=? UNION SELECT "
                "c.component_revision_id FROM model_components c JOIN children x ON "
                "c.assembly_revision_id=x.id) SELECT 1 FROM children WHERE id=?",
                (component, assembly),
            ).fetchone()
            if assembly == component or cycle:
                raise ValueError("Component cycle rejected")
            db.execute(
                "INSERT OR IGNORE INTO model_components VALUES(?,?,?)", (assembly, component, label)
            )
            self.audit(
                db, "component", {"assembly": assembly, "component": component, "label": label}
            )
        return {"component_revision_id": component, "label": label}

    def manifest(self, revision_id):
        with self.archive.db() as db:
            revision = db.execute(
                "SELECT * FROM model_revisions WHERE id=?", (revision_id,)
            ).fetchone()
            if revision is None:
                raise ValueError("Unknown model revision")
            model = dict(
                db.execute("SELECT * FROM models WHERE id=?", (revision["model_id"],)).fetchone()
            )
            result = {
                "schema_version": 1,
                "kind": "ModelManifest",
                "model": model,
                "revision": dict(revision),
            }
            for key, sql in {
                "parents": "SELECT parent_id FROM revision_parents WHERE revision_id=?",
                "representations": "SELECT p.sha256,p.role,p.active,a.filename,c.archived "
                "FROM model_representations p LEFT JOIN fabrication_artifacts a "
                "ON a.sha256=p.sha256 "
                "LEFT JOIN artifact_custody c ON c.sha256=p.sha256 WHERE p.revision_id=?",
                "authorities": "SELECT * FROM model_authority WHERE revision_id=?",
                "components": "SELECT component_revision_id,label FROM model_components WHERE "
                "assembly_revision_id=?",
            }.items():
                result[key] = [dict(row) for row in db.execute(sql, (revision_id,))]
        return result

    def import_manifest(self, manifest, approve=False):
        """Portable declarations, atomically imported. Approval is a separate explicit choice."""
        if (
            manifest.get("schema_version") != 1
            or manifest.get("kind") != "ModelManifest"
            or type(approve) is not bool
        ):
            raise ValueError("Unsupported model manifest")
        model = manifest["model"]
        revision = manifest["revision"]
        model_id = uuid.UUID(model["id"]).hex
        revision_id = uuid.UUID(revision["id"]).hex
        name = self.text(model["name"])
        label = self.text(revision["label"])
        if uuid.UUID(revision["model_id"]).hex != model_id:
            raise ValueError("Revision/model identity mismatch")
        with self.archive.db() as db:
            existing = db.execute("SELECT name FROM models WHERE id=?", (model_id,)).fetchone()
            if existing and existing[0] != name:
                raise ValueError("Existing model name conflicts; reconcile explicitly")
            db.execute("INSERT OR IGNORE INTO models VALUES(?,?,?)", (model_id, name, now()))
            existing = db.execute(
                "SELECT model_id,label FROM model_revisions WHERE id=?", (revision_id,)
            ).fetchone()
            if existing and tuple(existing) != (model_id, label):
                raise ValueError("Existing revision declaration conflicts")
            db.execute(
                "INSERT OR IGNORE INTO model_revisions VALUES(?,?,?,?)",
                (revision_id, model_id, label, now()),
            )
            for parent in manifest.get("parents", []):
                parent_id = uuid.UUID(parent["parent_id"]).hex
                row = db.execute(
                    "SELECT model_id FROM model_revisions WHERE id=?", (parent_id,)
                ).fetchone()
                if row is None or row[0] != model_id or parent_id == revision_id:
                    raise ValueError("Unresolved or invalid revision parent")
                cycle = db.execute(
                    "WITH RECURSIVE ancestors(id) AS (SELECT parent_id FROM "
                    "revision_parents WHERE revision_id=? UNION SELECT p.parent_id "
                    "FROM revision_parents p JOIN ancestors a ON p.revision_id=a.id) "
                    "SELECT 1 FROM ancestors WHERE id=?",
                    (parent_id, revision_id),
                ).fetchone()
                if cycle:
                    raise ValueError("Revision cycle rejected")
                db.execute(
                    "INSERT OR IGNORE INTO revision_parents VALUES(?,?)", (revision_id, parent_id)
                )
            for representation in manifest.get("representations", []):
                sha = self.digest(representation["sha256"])
                role = representation["role"]
                if role not in ROLES or representation.get("active", 1) not in (0, 1, False, True):
                    raise ValueError("Invalid representation")
                db.execute(
                    "INSERT OR IGNORE INTO model_representations VALUES(?,?,?,?)",
                    (revision_id, sha, role, int(representation.get("active", 1))),
                )
            approved_roles = set()
            for authority in manifest.get("authorities", []):
                sha = self.digest(authority["sha256"])
                role = authority["role"]
                state = authority["state"]
                if role not in ROLES or state not in {"candidate", "approved", "superseded"}:
                    raise ValueError("Invalid scoped authority")
                if state == "approved":
                    if not approve:
                        state = "candidate"
                    elif role in approved_roles:
                        raise ValueError("Competing approved authorities")
                    else:
                        approved_roles.add(role)
                        if not db.execute(
                            "SELECT 1 FROM fabrication_artifacts WHERE sha256=?", (sha,)
                        ).fetchone():
                            raise ValueError("Fingerprint the referenced authority artifact first")
                        db.execute(
                            "UPDATE model_authority SET state='superseded' WHERE revision_id=? "
                            "AND role=? AND state='approved'",
                            (revision_id, role),
                        )
                representation = db.execute(
                    "SELECT active FROM model_representations "
                    "WHERE revision_id=? AND sha256=? AND role=?",
                    (revision_id, sha, role),
                ).fetchone()
                if representation is None or (state == "approved" and not representation[0]):
                    raise ValueError("Authority has no eligible representation")
                identity = uuid.UUID(authority["id"]).hex
                old = db.execute(
                    "SELECT revision_id,role,sha256 FROM model_authority WHERE id=?", (identity,)
                ).fetchone()
                if old and tuple(old) != (revision_id, role, sha):
                    raise ValueError("Authority identity conflicts")
                db.execute(
                    "INSERT OR IGNORE INTO model_authority VALUES(?,?,?,?,?,?)",
                    (identity, revision_id, role, sha, state, now()),
                )
                if approve and state == "approved":
                    db.execute(
                        "UPDATE model_authority SET state='approved' WHERE id=?", (identity,)
                    )
            for component in manifest.get("components", []):
                component_id = uuid.UUID(component["component_revision_id"]).hex
                cycle = db.execute(
                    "WITH RECURSIVE children(id) AS (SELECT component_revision_id FROM "
                    "model_components WHERE assembly_revision_id=? UNION SELECT "
                    "c.component_revision_id FROM model_components c JOIN children x "
                    "ON c.assembly_revision_id=x.id) SELECT 1 FROM children WHERE id=?",
                    (component_id, revision_id),
                ).fetchone()
                if component_id == revision_id or cycle:
                    raise ValueError("Component cycle rejected")
                db.execute(
                    "INSERT OR IGNORE INTO model_components VALUES(?,?,?)",
                    (revision_id, component_id, self.text(component["label"])),
                )
            self.audit(
                db,
                "import_manifest",
                {"model_id": model_id, "revision_id": revision_id, "approval_requested": approve},
            )
        return {"model_id": model_id, "revision_id": revision_id, "approved": approve}

    def baseline(self, revision_id):
        manifest = self.manifest(revision_id)
        approved = [row for row in manifest["authorities"] if row["state"] == "approved"]
        if not any(row["role"] == "executable_gcode" for row in approved):
            raise ValueError("Approve exact executable G-code authority first")
        for row in approved:
            with self.archive.db() as db:
                if not db.execute(
                    "SELECT 1 FROM fabrication_artifacts WHERE sha256=?", (row["sha256"],)
                ).fetchone():
                    raise ValueError("Baseline authority has no fingerprinted artifact declaration")
        component_inputs = []
        pending = list(manifest["components"])
        seen = set()
        while pending:
            component = pending.pop()
            identity = component["component_revision_id"]
            if identity in seen:
                continue
            seen.add(identity)
            child = self.manifest(identity)
            authorities = [row for row in child["authorities"] if row["state"] == "approved"]
            if not authorities:
                raise ValueError("Resolve component authority before approving baseline")
            component_inputs.append({"revision_id": identity, "authorities": authorities})
            pending.extend(child["components"])
        payload = {
            "schema_version": 1,
            "model_revision_id": revision_id,
            "authorities": approved,
            "components": manifest["components"],
            "component_inputs": sorted(component_inputs, key=lambda item: item["revision_id"]),
        }
        encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        identity = hashlib.sha256(encoded.encode()).hexdigest()
        with self.archive.db() as db:
            db.execute(
                "INSERT OR IGNORE INTO fabrication_baselines VALUES(?,?,?,?)",
                (identity, revision_id, encoded, now()),
            )
            self.audit(db, "approve_baseline", {"id": identity})
        return {"id": identity, "manifest": payload}

    def library(self, before=None, limit=200, q="", date_basis="archive"):
        if date_basis not in {"archive", "source_modified"}:
            raise ValueError("Unknown chronology basis")
        timestamp = "source_modified_at" if date_basis == "source_modified" else "created_at"
        cursor = self.cursor(before)
        with self.archive.db() as db:
            models = [
                dict(row)
                for row in db.execute(
                    "SELECT m.*,COALESCE(s.state,'operator_declared') AS identity_state "
                    "FROM (SELECT base.*,COALESCE((SELECT strftime('%Y-%m-%dT%H:%M:%fZ', "
                    "MAX(json_extract(o.metadata,'$.mtime_ns'))/1000000000.0,'unixepoch') "
                    "FROM model_revisions mr JOIN model_representations mp ON mp.revision_id=mr.id "
                    "JOIN source_file_observations o ON o.sha256=mp.sha256 "
                    "WHERE mr.model_id=base.id AND mp.active=1),'') AS "
                    "source_modified_at FROM models base) m "
                    "LEFT JOIN model_identity_status s ON s.model_id=m.id "
                    "WHERE instr(lower(name),lower(?))>0 "
                    + (f"AND (m.{timestamp},m.id)<(?,?) " if cursor else "")
                    + f"ORDER BY m.{timestamp} DESC,m.id DESC LIMIT ?",
                    (q, *(cursor or []), min(201, max(1, limit))),
                )
            ]
            for model in models:
                preview = db.execute(
                    "SELECT r.id AS revision_id,r.label,p.sha256,p.role,a.filename, "
                    "(SELECT sp.sha256 FROM model_representations sp "
                    "JOIN fabrication_artifacts sa ON sa.sha256=sp.sha256 "
                    "WHERE sp.revision_id=r.id AND sp.role='slicer_configuration' AND sp.active=1 "
                    "AND lower(sa.filename) LIKE '%.3mf' GROUP BY sp.revision_id "
                    "HAVING COUNT(*)=1) AS source_project_sha, "
                    "c.archived,c.artifact_kind,a.metadata, "
                    "EXISTS(SELECT 1 FROM model_authority x WHERE x.revision_id=r.id "
                    "AND x.sha256=p.sha256 AND x.role=p.role "
                    "AND x.state='approved') AS approved "
                    "FROM model_revisions r JOIN model_representations p ON p.revision_id=r.id "
                    "LEFT JOIN fabrication_artifacts a ON a.sha256=p.sha256 "
                    "LEFT JOIN artifact_custody c ON c.sha256=p.sha256 "
                    "WHERE r.model_id=? AND p.active=1 "
                    "ORDER BY (lower(a.filename) LIKE '%.stl' OR "
                    "c.artifact_kind='execution_gcode') DESC,approved DESC, "
                    "r.created_at DESC LIMIT 1",
                    (model["id"],),
                ).fetchone()
                model["preview"] = dict(preview) if preview else None
                if model["preview"]:
                    model["preview"]["metadata"] = json.loads(
                        model["preview"].get("metadata") or "{}"
                    )
                model["gateway_slices"] = []
                for row in db.execute(
                    "SELECT DISTINCT a.sha256,a.metadata,p.revision_id FROM model_revisions r "
                    "JOIN model_representations p ON p.revision_id=r.id "
                    "JOIN fabrication_artifacts a ON a.sha256=p.sha256 "
                    "WHERE r.model_id=? AND p.role='execution_gcode' AND p.active=1 LIMIT 20",
                    (model["id"],),
                ):
                    for claim in json.loads(row["metadata"]).get("gateway_slice_claims", []):
                        if not db.execute(
                            "SELECT 1 FROM model_representations WHERE revision_id=? "
                            "AND sha256=? AND active=1 AND role IN "
                            "('manufacturing_geometry','slicer_configuration')",
                            (row["revision_id"], claim["source_sha256"]),
                        ).fetchone():
                            continue
                        model["gateway_slices"].append(
                            {
                                "sha256": row["sha256"],
                                "source_sha256": claim["source_sha256"],
                                "profiles": claim["profiles"],
                                "estimates": claim["estimates"],
                                "state": "archived_for_operator_review",
                            }
                        )
        return models

    def import_inventory(self, report):
        """Index observation metadata only. Does not open/copy/hydrate any source."""
        if report.get("schema_version") != 1 or report.get("read_only") is not True:
            raise ValueError("Expected a read-only engineering inventory")
        count = 0
        with self.archive.db() as db:
            for item in report.get("files", []):
                sha = item.get("sha256")
                if not sha or item.get("context") == "test_or_generated":
                    continue
                self.digest(sha)
                path = self.text(item["path"], 2048)
                kind = self.text(item["kind"], 80)
                size = item["size_bytes"]
                if not isinstance(size, int) or size < 0:
                    raise ValueError("Invalid observed artifact size")
                inserted = db.execute(
                    "INSERT OR IGNORE INTO fabrication_artifacts VALUES(?,?,?,?,?)",
                    (
                        sha,
                        path.rsplit("/", 1)[-1],
                        size,
                        now(),
                        json.dumps(
                            {
                                "artifact_kind": kind,
                                "identity_evidence": "inventory_sha256",
                                "authority": "unresolved",
                            }
                        ),
                    ),
                ).rowcount
                if inserted:
                    db.execute("INSERT INTO artifact_custody VALUES(?,?,?)", (sha, 0, kind))
                db.execute(
                    "INSERT OR REPLACE INTO artifact_locations VALUES(?,?,?,?)",
                    ("engineering_inventory", path, sha, now()),
                )
                db.execute(
                    "INSERT INTO artifact_provenance VALUES(?,?,?,?,?,?,?) "
                    "ON CONFLICT(sha256,provider,source_uri,filename) "
                    "DO UPDATE SET last_seen=excluded.last_seen",
                    (
                        sha,
                        "engineering_inventory",
                        path,
                        path.rsplit("/", 1)[-1],
                        kind,
                        now(),
                        now(),
                    ),
                )
                count += 1
            self.audit(db, "inventory_metadata", {"observations": count, "hydrated": False})
        return {"observations": count, "hydrated": False, "models_created": 0}

    @staticmethod
    def cursor(before):
        if before is None:
            return None
        try:
            value = json.loads(before)
            if (
                not isinstance(value, list)
                or len(value) != 2
                or not all(isinstance(item, str) and len(item) <= 128 for item in value)
            ):
                raise ValueError()
            return value
        except (ValueError, TypeError) as error:
            raise ValueError("Invalid registry page cursor") from error

    def artifact_candidates(self, unassigned=False, before=None, limit=200, q=""):
        cursor = self.cursor(before)
        with self.archive.db() as db:
            rows = [
                dict(row)
                for row in db.execute(
                    "SELECT a.*,c.archived,c.artifact_kind FROM fabrication_artifacts a "
                    "LEFT JOIN artifact_custody c ON c.sha256=a.sha256 "
                    "WHERE instr(lower(a.filename),lower(?))>0 "
                    + (
                        "AND NOT EXISTS(SELECT 1 FROM model_representations r "
                        "WHERE r.sha256=a.sha256 AND r.active=1) "
                        if unassigned
                        else ""
                    )
                    + ("AND (a.ingested_at,a.sha256)<(?,?) " if cursor else "")
                    + "ORDER BY a.ingested_at DESC,a.sha256 DESC LIMIT ?",
                    (q, *(cursor or []), min(201, max(1, limit))),
                )
            ]
            for row in rows:
                row["locations"] = [
                    dict(value)
                    for value in db.execute(
                        "SELECT provider,path,observed_at FROM artifact_locations WHERE sha256=?",
                        (row["sha256"],),
                    )
                ]
                row["metadata"] = json.loads(row["metadata"])
        return rows

    def artifact_metadata(self, sha):
        self.digest(sha)
        with self.archive.db() as db:
            row = db.execute(
                "SELECT a.*,c.archived,c.artifact_kind FROM fabrication_artifacts a "
                "LEFT JOIN artifact_custody c ON c.sha256=a.sha256 WHERE a.sha256=?",
                (sha,),
            ).fetchone()
            if row is None:
                raise ValueError("Unknown artifact")
            result = dict(row)
            result["metadata"] = json.loads(result["metadata"])
            result["locations"] = [
                dict(item)
                for item in db.execute(
                    "SELECT provider,path,observed_at FROM artifact_locations WHERE sha256=?",
                    (sha,),
                )
            ]
        with self.archive.db() as db:
            parents = [
                row[0]
                for row in db.execute(
                    "SELECT r.child_sha256 FROM artifact_relationships r "
                    "JOIN artifact_custody c ON c.sha256=r.child_sha256 "
                    "WHERE r.parent_sha256=? AND r.relationship='derived_from' "
                    "AND c.artifact_kind='slicer_project' ORDER BY r.child_sha256",
                    (sha,),
                )
            ]
        if parents:
            result["metadata"]["source_3mf_candidates"] = parents
            if len(parents) == 1:
                result["metadata"]["source_3mf"] = parents[0]
            else:
                result["metadata"].pop("source_3mf", None)
        identities = [sha, *parents]
        placeholders = ",".join("?" for _ in identities)
        with self.archive.db() as db:
            result["provenance"] = [
                dict(row)
                for row in db.execute(
                    f"SELECT * FROM artifact_provenance WHERE sha256 IN "
                    f"({placeholders}) ORDER BY first_seen,source_uri",
                    identities,
                )
            ]
            result["source_observations"] = [
                {**dict(row), "metadata": json.loads(row["metadata"])}
                for row in db.execute(
                    f"SELECT * FROM source_file_observations WHERE sha256 IN "
                    f"({placeholders}) ORDER BY source_host,path",
                    identities,
                )
            ]
            result["relationships"] = [
                dict(row)
                for row in db.execute(
                    "SELECT r.*,a.filename AS parent_filename,b.filename AS "
                    "child_filename FROM artifact_relationships r "
                    "JOIN fabrication_artifacts a ON a.sha256=r.parent_sha256 "
                    "JOIN fabrication_artifacts b ON b.sha256=r.child_sha256 "
                    "WHERE r.parent_sha256=? OR r.child_sha256=?",
                    (sha, sha),
                )
            ]
            result["model_representations"] = [
                dict(row)
                for row in db.execute(
                    "SELECT m.id AS model_id,m.name,r.id AS revision_id,r.label,p.role "
                    "FROM model_representations p JOIN model_revisions r ON r.id=p.revision_id "
                    "JOIN models m ON m.id=r.model_id WHERE p.sha256=? AND p.active=1",
                    (sha,),
                )
            ]
            result["source_bodies"] = (
                [
                    dict(row)
                    for row in db.execute(
                        "SELECT source_sha256,resource,object_id,model_id,revision_id "
                        "FROM slicer_bodies WHERE mesh_sha256=?",
                        (sha,),
                    )
                ]
                if db.execute("SELECT 1 FROM sqlite_master WHERE name='slicer_bodies'").fetchone()
                else []
            )
            result["executions"] = (
                [
                    dict(row)
                    for row in db.execute(
                        "SELECT p.id,p.state,p.started_at,p.ended_at FROM print_sessions p "
                        "JOIN execution_identity e ON e.execution_id=p.id WHERE "
                        "e.sha256=? ORDER BY p.started_at DESC",
                        (sha,),
                    )
                ]
                if db.execute("SELECT 1 FROM sqlite_master WHERE name='print_sessions'").fetchone()
                else []
            )
            result["history_evidence"] = (
                "recorded_executions"
                if result["executions"]
                else "no_recorded_executions_history_unknown"
            )
            result["associated_plates"] = []
            for body in result["source_bodies"]:
                project = db.execute(
                    "SELECT manifest FROM slicer_projects WHERE sha256=?", (body["source_sha256"],)
                ).fetchone()
                if not project:
                    continue
                manifest = json.loads(project[0])
                observed = next(
                    (
                        item
                        for item in manifest["bodies"]
                        if item["resource"] == body["resource"]
                        and str(item["object_id"]) == str(body["object_id"])
                    ),
                    {},
                )
                roots = {str(item["object_id"]) for item in observed.get("instances", [])}
                for plate in manifest.get("plates", []):
                    if roots & {str(item.get("object_id")) for item in plate.get("instances", [])}:
                        result["associated_plates"].append(
                            {
                                "source_sha256": body["source_sha256"],
                                "id": plate["id"],
                                "name": plate["name"],
                            }
                        )
            result["related_representations"] = [
                dict(row)
                for row in db.execute(
                    "SELECT DISTINCT "
                    "other.sha256,other.role,a.filename,r.label,m.name AS model_name "
                    "FROM model_representations selected JOIN "
                    "model_representations other ON other.revision_id=selected.revision_id "
                    "JOIN model_revisions r ON r.id=other.revision_id JOIN "
                    "models m ON m.id=r.model_id "
                    "JOIN fabrication_artifacts a ON a.sha256=other.sha256 "
                    "WHERE selected.sha256=? AND selected.active=1 AND "
                    "other.active=1 AND other.sha256!=?",
                    (sha, sha),
                )
            ]
            result["design_origin"] = "unclassified"
            result["derivation"] = "generated_derivative" if parents else "original_bytes"
        if result.get("artifact_kind") == "execution_gcode" and result.get("archived"):
            from .local_gcode_index import printer_declaration

            result["printer_declaration"] = printer_declaration(self.archive.verified(sha))
        return result

    def hydrate(self, sha):
        from pathlib import Path

        from .fabrication_ingestion import ArtifactSubmission, FabricationIngestion

        artifact = self.artifact_metadata(sha)
        aliases = {
            "freecad": "design_freecad",
            "freecad_backup": "design_freecad",
            "stl": "manufacturing_geometry",
            "step": "manufacturing_geometry",
            "obj": "manufacturing_geometry",
            "blender": "design_blender",
        }
        kind = aliases.get(artifact["artifact_kind"], artifact["artifact_kind"])
        for location in artifact["locations"]:
            if location["provider"] != "engineering_inventory":
                continue
            path = Path(location["path"])
            if not path.is_file() or path.is_symlink():
                continue
            submission = ArtifactSubmission(
                path.name,
                "engineering_inventory",
                str(path),
                artifact_kind=kind,
                expected_sha256=sha,
            )
            actual = FabricationIngestion(self.archive).submit_path(path, submission)
            return {"sha256": actual, "archived": True, "source_modified": False}
        raise ValueError("Registered source unavailable; no hydration performed")

    def retire_authority(self, identity):
        with self.archive.db() as db:
            changed = db.execute(
                "UPDATE model_authority SET state='superseded' WHERE id=?", (identity,)
            ).rowcount
            if not changed:
                raise ValueError("Unknown authority declaration")
            self.audit(db, "retire_authority", {"id": identity})
        return {"id": identity, "state": "superseded"}

    def model(self, identity):
        with self.archive.db() as db:
            row = db.execute("SELECT * FROM models WHERE id=?", (identity,)).fetchone()
            if row is None:
                raise ValueError("Unknown model")
            revisions = [
                dict(item)
                for item in db.execute(
                    "SELECT * FROM model_revisions WHERE model_id=? ORDER BY created_at,id",
                    (identity,),
                )
            ]
            contexts = [
                item[0]
                for item in db.execute(
                    "SELECT context FROM model_contexts WHERE model_id=?", (identity,)
                )
            ]
        with self.archive.db() as db:
            declared = db.execute(
                "SELECT payload,created_at FROM registry_audit WHERE action='declare_model_origin' "
                "AND json_extract(payload,'$.model_id')=? ORDER BY created_at DESC,id DESC LIMIT 1",
                (identity,),
            ).fetchone()
        return {
            "model": dict(row),
            "design_origin": {**json.loads(declared[0]), "declared_at": declared[1]}
            if declared
            else {"classification": "unclassified"},
            "contexts": contexts,
            "revisions": [self.manifest(item["id"]) for item in revisions],
        }


def install(app, read_auth, write_auth, archive):
    import asyncio
    import sqlite3

    from fastapi import Depends, HTTPException, Request

    registry = ModelRegistry(archive)
    from .preview_jobs import render

    @app.get("/api/printbay/jobs", dependencies=[Depends(read_auth)])
    def gateway_jobs(q: str = "", limit: int = 100):
        from .gateway_provenance import jobs

        if len(q) > 200 or not 1 <= limit <= 200:
            raise HTTPException(422, "Print Bay filter or limit exceeds bounds")
        return {"schema_version": 1, "items": jobs(archive, q, limit)}

    @app.post("/api/model-registry/intake/backfill", dependencies=[Depends(write_auth)])
    async def backfill(request: Request, after: str = ""):
        from .model_intake import backfill as register_page
        from .model_intake import process

        raw = bytearray()
        async for chunk in request.stream():
            raw.extend(chunk)
            if len(raw) > 1024:
                raise HTTPException(413, "Confirmation exceeds limit")
        try:
            if json.loads(raw) != {"confirmation": "REGISTER ARCHIVED MODELS"}:
                raise ValueError("Explicit model registration confirmation required")
            return await process(request.app, register_page, archive, after)
        except (ValueError, TypeError) as error:
            raise HTTPException(422, str(error)) from error

    @app.get("/api/model-registry/artifacts/{sha}/metadata", dependencies=[Depends(read_auth)])
    def metadata(sha: str):
        try:
            return registry.artifact_metadata(sha)
        except ValueError as error:
            raise HTTPException(404, str(error)) from error

    @app.post("/api/model-registry/artifacts/{sha}/hydrate", dependencies=[Depends(write_auth)])
    async def hydrate(sha: str, request: Request):
        raw = bytearray()
        async for chunk in request.stream():
            raw.extend(chunk)
            if len(raw) > 1024:
                raise HTTPException(413, "Confirmation exceeds limit")
        try:
            if json.loads(raw) != {"confirmation": "ARCHIVE " + sha}:
                raise ValueError("Explicit archival approval required")
            return await asyncio.to_thread(registry.hydrate, sha)
        except (ValueError, OSError, KeyError, TypeError) as error:
            raise HTTPException(422, str(error)) from error

    @app.get("/api/model-registry/artifacts/{sha}/geometry", dependencies=[Depends(read_auth)])
    async def geometry(sha: str):
        from .engineering_preview import EngineeringPreview

        try:
            registry.digest(sha)
            return await render(
                EngineeringPreview(archive).geometry, sha, key=("surface", sha, "geometry")
            )
        except (OSError, ValueError) as error:
            raise HTTPException(404, str(error)) from error

    @app.get("/api/model-registry/artifacts/{sha}/thumbnail", dependencies=[Depends(read_auth)])
    async def thumbnail(sha: str):
        from fastapi.responses import Response

        from .engineering_preview import EngineeringPreview

        try:
            registry.digest(sha)
            data = await render(
                EngineeringPreview(archive).thumbnail, sha, key=("surface", sha, "thumbnail")
            )
            return Response(
                data,
                media_type="image/png",
                headers={"Cache-Control": "private, max-age=86400"},
            )
        except (OSError, ValueError) as error:
            raise HTTPException(404, str(error)) from error

    def page(loader, timestamp, identity, before, limit, q, **kwargs):
        if not 1 <= limit <= 200 or len(q) > 200:
            raise HTTPException(422, "Registry page limit or filter exceeds bounds")
        try:
            rows = loader(before=before, limit=limit + 1, q=q, **kwargs)
        except ValueError as error:
            raise HTTPException(422, str(error)) from error
        items = rows[:limit]
        cursor = (
            json.dumps([items[-1][timestamp], items[-1][identity]]) if len(rows) > limit else None
        )
        return {"schema_version": 1, "items": items, "next": cursor}

    @app.get("/api/model-registry/artifacts", dependencies=[Depends(read_auth)])
    def artifacts(
        unassigned: bool = False, before: str | None = None, limit: int = 24, q: str = ""
    ):
        return page(
            registry.artifact_candidates,
            "ingested_at",
            "sha256",
            before,
            limit,
            q,
            unassigned=unassigned,
        )

    @app.get("/api/model-registry/models", dependencies=[Depends(read_auth)])
    def models(
        before: str | None = None, limit: int = 200, q: str = "", date_basis: str = "archive"
    ):
        return page(
            registry.library,
            "source_modified_at" if date_basis == "source_modified" else "created_at",
            "id",
            before,
            limit,
            q,
            date_basis=date_basis,
        )

    @app.get("/api/model-registry/models/{identity}", dependencies=[Depends(read_auth)])
    def model(identity: str):
        try:
            return registry.model(identity)
        except ValueError as error:
            raise HTTPException(404, str(error)) from error

    @app.get("/api/model-registry/revisions/{identity}/manifest", dependencies=[Depends(read_auth)])
    def manifest(identity: str):
        try:
            return registry.manifest(identity)
        except ValueError as error:
            raise HTTPException(404, str(error)) from error

    @app.post("/api/model-registry/actions", dependencies=[Depends(write_auth)])
    async def action(request: Request):
        raw = bytearray()
        async for chunk in request.stream():
            raw.extend(chunk)
            if len(raw) > 65536:
                raise HTTPException(413, "Registry declaration exceeds limit")
        try:
            data = json.loads(raw)
            if not isinstance(data, dict):
                raise ValueError("Expected a declaration object")
            operation = data.pop("operation", None)
            operations = {
                "create_model": registry.create,
                "rename_model": registry.rename,
                "resolve_identity": registry.resolve_identity,
                "declare_origin": registry.declare_origin,
                "observe_sources": registry.observe_sources,
                "create_revision": registry.revision,
                "representation": registry.representation,
                "authority": registry.authority,
                "component": registry.component,
                "approve_baseline": registry.baseline,
                "retire_authority": registry.retire_authority,
                "import_manifest": registry.import_manifest,
            }
            if operation not in operations:
                raise ValueError("Unknown registry operation")
            return operations[operation](**data)
        except (ValueError, TypeError, OSError) as error:
            raise HTTPException(422, str(error)) from error
        except sqlite3.Error as error:
            raise HTTPException(
                409, "Declaration references conflict or are unavailable"
            ) from error

    return registry
