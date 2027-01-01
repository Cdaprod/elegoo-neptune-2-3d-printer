#!/usr/bin/env python3
"""Explicitly submit a fixed, non-printable OBJ fixture and verify its archive receipt."""
import argparse
import hashlib
import http.client
import json
from pathlib import Path
import ssl
from urllib.parse import quote, urlsplit

from manage import private_token

FIXTURE = b"v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n"
NAME = "neptune-ingestion-qualification.obj"


def response(connection, method, path, body=None, headers=None):
    try:
        connection.request(method, path, body=body, headers=headers or {})
        r = connection.getresponse()
        data = r.read(65537)
        if len(data) > 65536:
            raise ValueError("Response exceeds limit")
        return r.status, json.loads(data) if data else {}
    finally:
        connection.close()


def qualify(receiver_token, ingestion_token, url=None, ca_file=None):
    if url:
        target = urlsplit(url)
        if target.scheme != "https" or not target.hostname or target.username or target.password \
                or target.path not in ("", "/share") or target.query or target.fragment:
            raise ValueError("Gateway must be an HTTPS origin or /share URL")
        context = ssl.create_default_context(cafile=ca_file)
        connect = lambda: http.client.HTTPSConnection(target.hostname, target.port or 443,
                                                       context=context, timeout=330)
    else:
        connect = lambda: http.client.HTTPConnection("127.0.0.1", 8092, timeout=330)
    path = "/share?filename=" + quote(NAME)
    status, _ = response(connect(), "POST", path, b"")
    if status != 401:
        raise ValueError("Unauthenticated upload was not rejected")
    headers = {"Authorization": "Bearer " + receiver_token,
               "Content-Type": "application/octet-stream"}
    status, receipt = response(connect(), "POST", path, FIXTURE, headers)
    digest = hashlib.sha256(FIXTURE).hexdigest()
    if (status != 201 or receipt.get("sha256") != digest or receipt.get("status") != "archived"
            or receipt.get("canonical_archive") != "verified" or receipt.get("printing") is not False
            or receipt.get("staged") is not False or not receipt.get("receipt_id")):
        raise ValueError("Canonical archive receipt not verified")
    status, lookup = response(http.client.HTTPConnection("127.0.0.1", 8000, timeout=10),
                              "GET", "/api/fabrication/ingestion/receipts/" +
                              quote(receipt["receipt_id"], safe=""),
                              headers={"X-Api-Key": ingestion_token})
    if status != 200 or lookup.get("sha256") != digest:
        raise ValueError("Canonical receipt lookup failed")
    return {"status": "verified", "sha256": digest, "transport": "https" if url else "loopback",
            "printing": False, "staged": False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--submit-fixture", action="store_true", required=True)
    parser.add_argument("--token-dir", type=Path, default=Path.home() / ".config/lilbitdrop")
    parser.add_argument("--https-url")
    parser.add_argument("--ca-file")
    args = parser.parse_args()
    print(json.dumps(qualify(private_token(args.token_dir / "receiver-token"),
                             private_token(args.token_dir / "ingestion-token"),
                             args.https_url, args.ca_file)))


if __name__ == "__main__":
    main()
