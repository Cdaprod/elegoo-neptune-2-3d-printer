"""Validate gateway claims and link archived candidates without granting print authority."""

import base64
import json
import re
import zlib

PREFIX = "printbay-gateway:v1:"
SHA = re.compile(r"[a-f0-9]{64}")


def warnings_for_metadata(metadata):
    warnings = []
    for claim in metadata.get("gateway_slice_claims", []):
        warnings.extend(w for w in claim.get("warnings", []) if isinstance(w, str))
        support = claim.get("support") or {}
        if support.get("verification") == "no_support_paths_review_required":
            warnings.append("No support paths were verified; inspect floating regions.")
        elif support.get("verification") == "support_paths_review_required":
            warnings.append("Inspect generated support coverage before printing.")
    return list(dict.fromkeys(warnings))


def decode(uri, executable):
    if not uri.startswith(PREFIX):
        return None
    encoded = uri[len(PREFIX) :]
    try:
        compressed = encoded.startswith("z.")
        if compressed:
            encoded = encoded[2:]
        raw = base64.b64decode(encoded + "=" * (-len(encoded) % 4), altchars=b"-_", validate=True)
        if compressed:
            decoder = zlib.decompressobj()
            raw = decoder.decompress(raw, 32769)
            if len(raw) > 32768 or not decoder.eof or decoder.unused_data:
                raise ValueError("Invalid compressed gateway provenance")
        data = json.loads(raw)
    except (ValueError, UnicodeError, zlib.error) as error:
        raise ValueError("Invalid gateway provenance") from error
    required = {
        "original_filename",
        "source_sha256",
        "gcode_filename",
        "gcode_sha256",
        "profiles",
        "profile_sha256",
        "orca_version",
        "slice_seconds",
        "estimates",
    }
    if (
        not isinstance(data, dict)
        or not required <= set(data)
        or set(data) - required - {"warnings", "support", "qualification"}
    ):
        raise ValueError("Invalid gateway manifest fields")
    warnings = data.get("warnings", [])
    if (
        not isinstance(warnings, list)
        or len(warnings) > 4
        or any(not isinstance(w, str) or len(w) > 240 for w in warnings)
    ):
        raise ValueError("Invalid gateway warnings")
    qualification = data.get("qualification")
    if qualification is not None:
        fields = {
            "version",
            "candidate",
            "settings",
            "layers",
            "interface_layers",
            "min_z",
            "max_z",
            "volume_mm3",
            "coverage",
            "model_origin_candidates",
            "underside_candidates",
            "alternatives",
        }
        setting_keys = {
            "enable_support",
            "support_type",
            "support_style",
            "support_on_build_plate_only",
            "support_threshold_angle",
            "support_critical_regions_only",
            "support_remove_small_overhang",
            "support_top_z_distance",
            "support_bottom_z_distance",
            "support_object_xy_distance",
            "support_interface_top_layers",
            "support_interface_bottom_layers",
            "independent_support_layer_height",
            "layer_height",
            "wall_generator",
            "outer_wall_line_width",
            "outer_wall_speed",
            "small_perimeter_speed",
            "small_perimeter_threshold",
            "min_feature_size",
            "min_bead_width",
            "resolution",
            "xy_contour_compensation",
            "xy_hole_compensation",
            "gap_fill_target",
            "filter_out_gap_fill",
            "nozzle_diameter",
        }

        def number(value, limit):
            return type(value) in (int, float) and 0 <= value <= limit

        def valid_precision(value):
            if not isinstance(value, dict) or set(value) != {
                "family",
                "version",
                "lettering",
                "contact",
                "surface",
            }:
                return False
            surface = value["surface"]
            valid_surface = isinstance(surface, dict) and (
                surface in ({"status": "unavailable"}, {"status": "unclassified"})
                or (
                    set(surface) == {"status", "offset_mm"}
                    and surface["status"] == "forward_relief_candidate"
                    and number(surface["offset_mm"], 0.6)
                )
            )
            contact = value["contact"]
            if not isinstance(contact, dict):
                return False
            status = contact.get("status")
            valid_contact = (
                contact == {"status": status}
                if status in ("unavailable", "no_downward_samples")
                else status == "projection_only"
                and set(contact)
                == {"status", "samples", "target_samples", "near_support", "near_interface"}
                and contact["samples"] == 5000
                and all(
                    type(contact[k]) is int and 0 <= contact[k] <= 5000
                    for k in ("target_samples", "near_support", "near_interface")
                )
                and contact["near_interface"]
                <= contact["near_support"]
                <= contact["target_samples"]
            )
            return (
                value["family"] == "precision-labels"
                and value["version"] in ("3", "4")
                and value["lettering"] == "review_required"
                and valid_contact
                and valid_surface
            )

        if (
            not isinstance(qualification, dict)
            or set(qualification) - fields - {"precision"}
            or fields - set(qualification)
            or qualification["version"] != "2"
            or qualification["candidate"] not in ("standard", "tree", "snug")
            or not isinstance(qualification["settings"], dict)
            or set(qualification["settings"]) - setting_keys
            or any(
                not isinstance(v, str) or len(v) > 80 for v in qualification["settings"].values()
            )
            or any(
                type(qualification[k]) is not int or not 0 <= qualification[k] <= 10000
                for k in (
                    "layers",
                    "interface_layers",
                    "model_origin_candidates",
                    "underside_candidates",
                )
            )
            or any(
                qualification[k] is not None and not number(qualification[k], 100000)
                for k in ("min_z", "max_z")
            )
            or (
                qualification["volume_mm3"] is not None
                and not number(qualification["volume_mm3"], 1e9)
            )
            or qualification["coverage"]
            not in ("projected_review_required", "sample_limit_unverified")
            or ("precision" in qualification and not valid_precision(qualification["precision"]))
            or not isinstance(qualification["alternatives"], list)
            or len(qualification["alternatives"]) != 3
            or any(
                not isinstance(a, dict)
                or set(a) - {"name", "state", "error"}
                or a.get("name") not in ("standard", "tree", "snug")
                or a.get("state") not in ("sliced", "failed")
                or ("error" in a and (not isinstance(a["error"], str) or len(a["error"]) > 100))
                for a in qualification["alternatives"]
            )
        ):
            raise ValueError("Invalid gateway support qualification")
    support = data.get("support")
    if support is not None and (
        not isinstance(support, dict)
        or not {
            "version",
            "selected",
            "generated",
            "standard_hash",
            "autosupport_hash",
            "original_warnings",
            "standard_estimates",
        }
        <= set(support)
        or set(support)
        - {
            "version",
            "selected",
            "generated",
            "standard_hash",
            "autosupport_hash",
            "original_warnings",
            "standard_estimates",
            "path_counts",
            "verification",
            "orca_support_mm3",
        }
        or (
            "path_counts" in support
            and (
                not isinstance(support["path_counts"], dict)
                or any(
                    k
                    not in {
                        "walls",
                        "infill",
                        "support",
                        "solid",
                        "bridge",
                        "support_interface",
                        "overhang",
                        "other",
                    }
                    or type(v) is not int
                    or not 0 <= v <= 1_500_000
                    for k, v in support["path_counts"].items()
                )
            )
        )
        or (
            "verification" in support
            and support["verification"]
            not in (
                "not_requested",
                "support_paths_review_required",
                "no_support_paths_review_required",
            )
        )
        or (
            "orca_support_mm3" in support
            and support["orca_support_mm3"] is not None
            and (
                type(support["orca_support_mm3"]) not in (int, float)
                or not 0 <= support["orca_support_mm3"] <= 1e9
            )
        )
        or not isinstance(support["selected"], str)
        or support["selected"] not in {"Print Bay Standard", "Print Bay AutoSupport"}
        or support["version"] != "1"
        or type(support["generated"]) is not bool
        or any(
            not isinstance(support[k], str) or not SHA.fullmatch(support[k])
            for k in ("standard_hash", "autosupport_hash")
        )
        or not isinstance(support["original_warnings"], list)
        or len(support["original_warnings"]) > 4
        or any(not isinstance(w, str) or len(w) > 240 for w in support["original_warnings"])
        or not isinstance(support["standard_estimates"], dict)
        or not set(support["standard_estimates"]) <= {"print_time", "filament_grams", "filament_mm"}
        or any(
            not isinstance(v, str) or len(v) > 100 for v in support["standard_estimates"].values()
        )
        or data["profile_sha256"]
        != support[
            "autosupport_hash"
            if support["selected"] == "Print Bay AutoSupport"
            else "standard_hash"
        ]
    ):
        raise ValueError("Invalid gateway support strategy")
    if (
        support
        and "path_counts" in support
        and support["generated"]
        != bool(
            (
                support["path_counts"].get("support", 0)
                + support["path_counts"].get("support_interface", 0)
            )
            and ("orca_support_mm3" not in support or (support["orca_support_mm3"] or 0) > 0)
        )
    ):
        raise ValueError("Inconsistent gateway support evidence")
    if any(
        not isinstance(data[k], str) or not SHA.fullmatch(data[k])
        for k in ("source_sha256", "gcode_sha256", "profile_sha256")
    ):
        raise ValueError("Invalid gateway digest")
    if data["gcode_sha256"] != executable or data["source_sha256"] == executable:
        raise ValueError("Gateway executable identity mismatch")
    if (
        not isinstance(data["profiles"], dict)
        or set(data["profiles"]) != {"machine", "process", "filament"}
        or any(not isinstance(v, str) or not 0 < len(v) <= 160 for v in data["profiles"].values())
        or not isinstance(data["estimates"], dict)
        or not set(data["estimates"]) <= {"print_time", "filament_grams", "filament_mm"}
        or any(not isinstance(v, str) or len(v) > 100 for v in data["estimates"].values())
        or type(data["slice_seconds"]) not in (float, int)
        or not 0 <= data["slice_seconds"] <= 3600
        or not isinstance(data["orca_version"], str)
        or len(data["orca_version"]) > 100
        or any(
            not isinstance(data[k], str) or len(data[k]) > 240 or "/" in data[k] or "\\" in data[k]
            for k in ("original_filename", "gcode_filename")
        )
    ):
        raise ValueError("Invalid gateway profile or artifact metadata")
    return data


def link(archive, executable, uri, filename):
    data = decode(uri, executable)
    if data is None:
        return
    if data["gcode_filename"] != filename:
        raise ValueError("Gateway executable filename mismatch")
    source = data["source_sha256"]
    with archive.db() as db:
        # Only link a previously archived gateway source and its registered
        # candidate revisions. This is a producer claim, never approved authority.
        provenance = db.execute(
            "SELECT 1 FROM artifact_provenance WHERE sha256=? AND provider='filesystem_watcher' "
            "AND source_uri=?",
            (source, "printbay-gateway:source:" + source),
        ).fetchone()
        if not provenance:
            raise ValueError("Gateway source has not been archived")
        revisions = db.execute(
            "SELECT revision_id FROM model_representations WHERE sha256=? AND active=1 "
            "AND role='manufacturing_geometry'",
            (source,),
        ).fetchall()
        if not revisions:
            has_bodies = db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='slicer_bodies'"
            ).fetchone()
            if has_bodies:
                revisions = db.execute(
                    "SELECT DISTINCT revision_id FROM slicer_bodies "
                    "WHERE source_sha256=? AND revision_id IS NOT NULL",
                    (source,),
                ).fetchall()
                if len(revisions) > 1:
                    raise ValueError("Gateway 3MF has multiple revisions; review plate association")
        if not revisions:
            raise ValueError("Gateway source has no registered model candidate")
        db.execute(
            "INSERT OR IGNORE INTO artifact_relationships VALUES(?,?,'derived_from')",
            (executable, source),
        )
        for row in revisions:
            db.execute(
                "INSERT OR IGNORE INTO model_representations VALUES(?,?,?,1)",
                (row[0], executable, "execution_gcode"),
            )
        row = db.execute(
            "SELECT metadata FROM fabrication_artifacts WHERE sha256=?", (executable,)
        ).fetchone()
        metadata = json.loads(row[0])
        claims = metadata.setdefault("gateway_slice_claims", [])
        if data not in claims:
            if len(claims) >= 64:
                raise ValueError("Gateway provenance claim limit exceeded")
            claims.append(data)
            # Embedded settings must be compared against the current intent.
            # The next bounded reconciliation pass will rebuild the observation.
            if db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' "
                "AND name='slice_setting_observations'"
            ).fetchone():
                db.execute("DELETE FROM slice_setting_observations WHERE sha=?", (executable,))
                db.execute(
                    "DELETE FROM derivative_reconciliation WHERE sha=? AND kind='slice_settings'",
                    (executable,),
                )
        db.execute(
            "UPDATE fabrication_artifacts SET metadata=? WHERE sha256=?",
            (json.dumps(metadata), executable),
        )


def receipt(archive_metadata, uri, executable):
    data = decode(uri, executable)
    if data is None:
        return None
    return {
        "state": "linked"
        if data in archive_metadata.get("gateway_slice_claims", [])
        else "not_confirmed",
        "source_sha256": data["source_sha256"],
    }


def jobs(archive, query="", limit=100):
    """Present linked custody records, never the encoded transport envelope."""
    result = []
    with archive.db() as db:
        rows = db.execute(
            "SELECT p.sha256,p.source_uri,p.first_seen,a.metadata,a.size "
            "FROM artifact_provenance p JOIN fabrication_artifacts a ON a.sha256=p.sha256 "
            "JOIN artifact_custody c ON c.sha256=p.sha256 "
            "WHERE p.provider='filesystem_watcher' AND p.source_uri LIKE 'printbay-gateway:v1:%' "
            "AND c.archived=1 ORDER BY p.first_seen DESC,p.sha256 DESC"
        )
        for row in rows:
            try:
                claim = decode(row["source_uri"], row["sha256"])
                if claim not in json.loads(row["metadata"]).get("gateway_slice_claims", []):
                    continue
                audit = json.loads(row["metadata"]).get("manufacturing_qualification_audit")
                if audit and audit.get("source_sha256") != claim["source_sha256"]:
                    audit = None
                if query.casefold() not in claim["original_filename"].casefold():
                    continue
                source = db.execute(
                    "SELECT p.filename,a.size FROM artifact_provenance p "
                    "JOIN fabrication_artifacts a ON a.sha256=p.sha256 "
                    "JOIN artifact_custody c ON c.sha256=p.sha256 "
                    "WHERE p.sha256=? AND p.provider='filesystem_watcher' "
                    "AND p.source_uri=? AND c.archived=1 LIMIT 1",
                    (claim["source_sha256"], "printbay-gateway:source:" + claim["source_sha256"]),
                ).fetchone()
                if not source:
                    continue
                # Group revisions only when the registry establishes a unique
                # model identity. Filenames alone are not identity evidence.
                identities = db.execute(
                    "SELECT DISTINCT m.id,m.name,r.id AS revision_id,r.label "
                    "FROM model_representations p JOIN model_revisions r ON r.id=p.revision_id "
                    "JOIN models m ON m.id=r.model_id WHERE p.sha256=? AND p.active=1 "
                    "AND p.role IN ('manufacturing_geometry','slicer_configuration')",
                    (claim["source_sha256"],),
                ).fetchall()
                model_ids = {item["id"] for item in identities}
                identity = {}
                if len(model_ids) == 1:
                    identity = {
                        "model_id": identities[0]["id"],
                        "model_name": identities[0]["name"],
                    }
                    if len(identities) == 1:
                        identity.update(
                            revision_id=identities[0]["revision_id"],
                            revision_label=identities[0]["label"],
                        )
                result.append(
                    {
                        "id": row["sha256"] + ":" + claim["profile_sha256"],
                        "intake_at": row["first_seen"],
                        "source": {
                            "sha256": claim["source_sha256"],
                            "filename": claim["original_filename"],
                            "size": source["size"],
                            **identity,
                        },
                        "gcode": {
                            "sha256": row["sha256"],
                            "filename": claim["gcode_filename"],
                            "size": row["size"],
                        },
                        "profiles": claim["profiles"],
                        "orca_version": claim["orca_version"],
                        "slice_seconds": claim["slice_seconds"],
                        "estimates": claim["estimates"],
                        "warnings": claim.get("warnings", []),
                        "support": claim.get("support"),
                        "qualification": claim.get("qualification"),
                        "qualification_audit": audit,
                        "state": "stale_incorrectly_classified"
                        if audit and audit.get("status") == "incorrectly_classified"
                        else "archived_review_required"
                        if warnings_for_metadata({"gateway_slice_claims": [claim]})
                        else "archived_for_review",
                    }
                )
                if len(result) >= limit:
                    break
            except (ValueError, TypeError, KeyError):
                continue
    return result
