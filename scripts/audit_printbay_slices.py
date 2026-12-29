#!/usr/bin/env python3
"""Verify and optionally annotate archived derivatives against a known job request.

Run in the Observatory container. The source and derivative hashes and requested
settings must come from the gateway's retained job history, not a filename.
"""

import argparse
import json
import re
import sqlite3
from pathlib import Path


def assess(path, height, wall):
    observed = {}
    with Path(path).open(errors="replace") as stream:
        for line in stream:
            match = re.match(r";\s*(layer_height|wall_generator)\s*=\s*([^\r\n]+)", line)
            if match:
                observed[match[1]] = match[2].strip()[:80]
    try:
        height_matches = float(observed.get("layer_height")) == float(height)
    except (TypeError, ValueError):
        height_matches = False
    wall_matches = observed.get("wall_generator", "").lower() == wall.lower()
    status = (
        "unverified"
        if len(observed) != 2
        else "matches_requested" if height_matches and wall_matches else "incorrectly_classified"
    )
    return {"status": status, "observed": observed}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True)
    parser.add_argument("--sha", action="append", required=True)
    parser.add_argument("--height", choices=("0.08", "0.12"), required=True)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    for sha in [args.source, *args.sha]:
        if not re.fullmatch(r"[a-f0-9]{64}", sha):
            parser.error("Expected SHA-256 identities")
    root = Path("/data/fabrication-archive")
    database = Path("/data/neptune-observatory.db")
    results = []
    # Read-only by default; never alter the original gateway claim or bytes.
    uri = database.as_uri() + ("?mode=rw" if args.apply else "?mode=ro")
    with sqlite3.connect(uri, uri=True) as db:
        for sha in args.sha:
            row = db.execute(
                "SELECT metadata FROM fabrication_artifacts WHERE sha256=?", (sha,)
            ).fetchone()
            if not row:
                raise ValueError("Derivative not archived: " + sha)
            metadata = json.loads(row[0])
            claims = metadata.get("gateway_slice_claims", [])
            if not any(c.get("source_sha256") == args.source and c.get("gcode_sha256") == sha
                       for c in claims):
                raise ValueError("Gateway lineage not confirmed: " + sha)
            path = root / (sha + ".gcode")
            if not path.exists():
                path = root / (sha + ".blob")
            import hashlib

            with path.open("rb") as stream:
                if hashlib.file_digest(stream, "sha256").hexdigest() != sha:
                    raise ValueError("Archived derivative checksum mismatch: " + sha)
            result = assess(path, args.height, "arachne")
            audit = {
                "version": 1,
                "source_sha256": args.source,
                "requested_family": "precision-labels",
                "requested_height": args.height,
                "requested_wall_generator": "arachne",
                "intent_evidence": "gateway retained job request",
                **result,
            }
            if args.apply and result["status"] == "incorrectly_classified":
                metadata["manufacturing_qualification_audit"] = audit
                db.execute(
                    "UPDATE fabrication_artifacts SET metadata=? WHERE sha256=?",
                    (json.dumps(metadata), sha),
                )
            results.append({"sha256": sha, **audit})
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
