"""Archive-only delivery over the existing authenticated SSH tunnel."""

import base64
import hashlib
import http.client
import json
import re
import sys
import zlib
from pathlib import Path

import keychain

HERE = Path(__file__).resolve().parent
SHARED = HERE if (HERE / "ingestion_client.py").exists() else HERE.parent / "lilbitdrop"
sys.path.insert(0, str(SHARED))
from ingestion_client import forward  # noqa: E402 - shared client lives beside the gateway

PORT = 18000


class PermanentDeliveryError(ValueError):
    """A rejected archive request needs a contract correction, not a retry."""
KINDS = {
    ".stl": "manufacturing_geometry",
    ".obj": "manufacturing_geometry",
    ".step": "manufacturing_geometry",
    ".stp": "manufacturing_geometry",
    ".3mf": "slicer_project",
    ".fcstd": "design_freecad",
    ".gcode": "execution_gcode",
}


def digest(path):
    sha = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            sha.update(block)
    return sha.hexdigest()


def capabilities():
    conn = http.client.HTTPConnection("127.0.0.1", PORT, timeout=10)
    try:
        conn.request(
            "GET",
            "/api/fabrication/ingestion/capabilities",
            headers={"X-Api-Key": keychain.get()},
        )
        response = conn.getresponse()
        raw = response.read(65537)
        if response.status != 200 or len(raw) > 65536:
            raise ValueError(
                f"Scoped Observatory ingestion is unavailable (HTTP {response.status})"
            )
        data = json.loads(raw)
        if not data.get("archive_only") or "filesystem_watcher" not in data.get(
            "providers", []
        ):
            raise ValueError(
                "Observatory does not advertise archive-only gateway support"
            )
        return data
    finally:
        conn.close()


def send(path, source_uri):
    sha = digest(path)
    try:
        return forward(
            path,
            path.name,
            KINDS[path.suffix.lower()],
            sha,
            path.stat().st_size,
            "gateway",
            keychain.get(),
            PORT,
            provider="filesystem_watcher",
            source_uri=source_uri,
        )
    except ValueError as error:
        status = re.fullmatch(r"Canonical ingestion rejected transfer \(HTTP (\d{3})\)", str(error))
        if status and 400 <= int(status[1]) < 500 and int(status[1]) not in (408, 429):
            raise PermanentDeliveryError(str(error)) from error
        raise


def slice_uri(manifest):
    # Provenance is opaque to the existing ingestion API. Preserve the source
    # association and reproducibility summary with the generated artifact.
    raw = json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode()
    # The v2 qualification adds settings and alternative outcomes. Keep the
    # existing source header limit without discarding warnings or lineage.
    prefix = "z." if "qualification" in manifest else ""
    if prefix:
        raw = zlib.compress(raw, 9)
    uri = (
        "printbay-gateway:v1:"
        + prefix
        + base64.urlsafe_b64encode(raw).decode().rstrip("=")
    )
    if len(uri) > 2048:
        raise ValueError("Gateway provenance exceeds ingestion limit")
    return uri
