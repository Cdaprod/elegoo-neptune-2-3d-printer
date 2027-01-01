"""Loopback client for an archive-only Observatory API (no printer interface)."""

import http.client
import json
from urllib.parse import quote, urlencode


def forward(
    path,
    filename,
    kind,
    digest,
    size,
    transport,
    token,
    port=8000,
    provider="lilbitdrop",
    source_uri=None,
):
    query = urlencode({"filename": filename, "artifact_kind": kind})
    source = source_uri or provider + ":" + transport + ":" + quote(filename, safe="")
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=310)
    try:
        with open(path, "rb") as stream:
            connection.request(
                "POST",
                "/api/fabrication/ingest?" + query,
                body=stream,
                headers={
                    "X-Api-Key": token,
                    "Content-Type": "application/octet-stream",
                    "Content-Length": str(size),
                    "X-Content-SHA256": digest,
                    "X-Artifact-Provider": provider,
                    "X-Artifact-Source": source,
                },
            )
            response = connection.getresponse()
            raw = response.read(65537)
            if response.status != 200 or len(raw) > 65536:
                raise ValueError(f"Canonical ingestion rejected transfer (HTTP {response.status})")
            result = json.loads(raw)
            if (
                result.get("sha256") != digest
                or result.get("size") != size
                or result.get("filename") != filename
                or result.get("artifact_kind") != kind
                or result.get("archived") is not True
                or result.get("canonical_archive") != "verified"
                or not result.get("receipt_id")
                or any(
                    result.get(key) is not False
                    for key in (
                        "printer_command_sent",
                        "printing",
                        "selected",
                        "staged",
                    )
                )
            ):
                raise ValueError("Unverified canonical receipt")
            return result
    finally:
        connection.close()
