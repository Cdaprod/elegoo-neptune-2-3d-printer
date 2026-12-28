#!/usr/bin/env python3
"""Restricted OpenDrop 0.13 receiver. Does not configure or start any radio."""

import argparse
import copy
import hashlib
import importlib.metadata
import io
import ipaddress
import json
import os
import shutil
import signal
import socket
import subprocess
import tempfile
import time
from pathlib import Path

from .backends import BACKENDS, backend
from .diagnostics import progress, record
from .quarantine import retain
from .radio_guard import check, ip_json
from .service_status import TransportFailure, TransportPending, require_active, service_report
from .spool import MAX_WIRE, drain, private_dir, retry
from .window import deadline as window_deadline
from .window import selection
from .wire import decode_dvzip

INTERFACE = "awdl0"
PORT = 8771


def configuration(path):
    info = path.lstat()
    import stat

    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError("Configuration must be a private owned regular file")
    data = json.loads(path.read_text())
    if data != {
        "enabled": True,
        "allow_unverified_peers": True,
        "radio": "wlan1",
        "interface": INTERFACE,
    }:
        raise ValueError("Explicit owner approval for the dedicated adapter is required")
    return data


def read_exact(stream, count, deadline):
    parts = []
    while count:
        if time.monotonic() > deadline:
            raise ValueError("Transfer deadline exceeded")
        read = getattr(stream, "read1", stream.read)
        block = read(min(count, 65536))
        if not block:
            raise ValueError("Incomplete request")
        parts.append(block)
        count -= len(block)
    return b"".join(parts)


def chunk_line(stream, deadline, allow_end=False):
    line = bytearray()
    if allow_end:
        if time.monotonic() > deadline:
            raise ValueError("Transfer deadline exceeded")
        try:
            first = stream.read(1)
        except TimeoutError:
            return None
        if not first:
            return None
        line.extend(first)
    while len(line) <= 128:
        line.extend(read_exact(stream, 1, deadline))
        if line.endswith(b"\r\n"):
            return bytes(line)
    raise ValueError("Chunk header exceeds limit")


def read_chunks(stream, output, deadline, limit=MAX_WIRE, allow_end=False):
    total = 0
    for _ in range(8192):
        if time.monotonic() > deadline:
            raise ValueError("Transfer deadline exceeded")
        line = chunk_line(stream, deadline, allow_end and total > 0)
        if line is None:
            # Only the caller that subsequently validates a complete CPIO may use this.
            output.seek(0)
            return
        if len(line) > 128 or not line.endswith(b"\r\n"):
            raise ValueError("Invalid chunk header")
        length = line[:-2].split(b";", 1)[0]
        if not length or any(c not in b"0123456789abcdefABCDEF" for c in length):
            raise ValueError("Invalid chunk size")
        size = int(length, 16)
        if size == 0:
            if read_exact(stream, 2, deadline) != b"\r\n":
                raise ValueError("Chunk trailers are not supported")
            output.seek(0)
            return
        total += size
        if total > limit:
            raise ValueError("Transfer exceeds limit")
        remaining = size
        while remaining:
            block = min(remaining, 65536)
            output.write(read_exact(stream, block, deadline))
            remaining -= block
        if read_exact(stream, 2, deadline) != b"\r\n":
            raise ValueError("Invalid chunk terminator")
    raise ValueError("Too many chunks")


def read_body(stream, output, length, deadline):
    if not 0 < length <= MAX_WIRE:
        raise ValueError("Transfer exceeds limit")
    while length:
        size = min(length, 65536)
        output.write(read_exact(stream, size, deadline))
        length -= size
    output.seek(0)


def peer_allowed(address, index):
    try:
        return (
            ipaddress.IPv6Address(address[0].split("%", 1)[0]).is_link_local and address[3] == index
        )
    except (ValueError, IndexError):
        return False


def transport_ready(selected="owl"):
    spec = backend(selected)
    if selected == "owl":
        check()
        require_active()
    else:
        check(expected_usb=spec.usb_id)
        require_active(spec.unit)
    try:
        addresses = ip_json("-6", "address", "show", "dev", INTERFACE)
    except subprocess.CalledProcessError as error:
        if "does not exist" in (error.stderr or "") or "Cannot find device" in (error.stderr or ""):
            raise TransportPending("Dedicated AWDL interface has not appeared") from error
        raise TransportFailure(
            "address_probe_failed", "Cannot inspect the dedicated AWDL interface"
        ) from error
    if not any(
        a.get("scope") == "link"
        and "tentative" not in a.get("flags", [])
        and ipaddress.IPv6Address(a["local"]).is_link_local
        for item in addresses
        for a in item.get("addr_info", [])
    ):
        raise TransportPending("Dedicated AWDL link-local address is unavailable")


def serve(state, expires, selected="owl"):
    if importlib.metadata.version("opendrop") != "0.13.0":
        raise ValueError("Receiver requires the reviewed OpenDrop 0.13.0")

    from opendrop.config import AirDropConfig
    from opendrop.server import AirDropServer, AirDropServerHandler, HTTPServerV6

    index = socket.if_nametoindex(INTERFACE)
    private_dir(state)
    config = AirDropConfig(
        airdrop_dir=str(state / "opendrop"),
        interface=INTERFACE,
        computer_name="Neptune Print Bay",
        computer_model="Neptune Print Bay",
    )
    asks = {}

    class Handler(AirDropServerHandler):
        def setup(self):
            self.request.settimeout(15)
            super().setup()

        def log_message(self, *_args):
            pass  # Never log peer names, paths or request bodies.

        def reply_error(self, status):
            self.send_response(status)
            self.send_header("Content-Length", "0")
            self.send_header("Connection", "close")
            self.end_headers()
            self.close_connection = True

        def handle_expect_100(self):
            # The upload handler sends 100 only after its own admission checks.
            return True

        def do_POST(self):
            if not peer_allowed(self.client_address, index):
                return self.reply_error(403)
            if self.path in ("/Discover", "/Ask"):
                lengths = self.headers.get_all("Content-Length", [])
                encodings = self.headers.get_all("Transfer-Encoding", [])
                chunked = len(encodings) == 1 and encodings[0].lower() == "chunked" and not lengths
                sized = (
                    len(lengths) == 1
                    and len(lengths[0]) <= 6
                    and lengths[0].isdigit()
                    and 0 < int(lengths[0]) <= 65536
                    and not encodings
                )
                if not (chunked or sized):
                    return self.reply_error(400)
                if self.headers.get("Expect", "").lower() == "100-continue":
                    self.send_response_only(100)
                    self.end_headers()
                try:
                    body = io.BytesIO()
                    if chunked:
                        read_chunks(self.rfile, body, expires, 65536)
                    else:
                        read_body(self.rfile, body, int(lengths[0]), expires)
                    raw = body.getvalue()
                    if not raw:
                        return self.reply_error(400)
                    original_stream, original_headers = self.rfile, self.headers
                    self.rfile, self.headers = io.BytesIO(raw), copy.copy(original_headers)
                    del self.headers["Transfer-Encoding"]
                    del self.headers["Content-Length"]
                    self.headers["Content-Length"] = str(len(raw))
                    try:
                        if self.path == "/Ask":
                            self.handle_ask()
                            if len(asks) >= 64:
                                asks.clear()
                            asks[self.client_address[0]] = time.monotonic() + 30
                        else:
                            self.handle_discover()
                    finally:
                        self.rfile, self.headers = original_stream, original_headers
                    record(state, "negotiated" if self.path == "/Ask" else "discovered")
                except (OSError, ValueError, KeyError):
                    self.close_connection = True
                return
            if self.path != "/Upload":
                return self.reply_error(404)
            key = self.client_address[0]
            if asks.pop(key, 0) < time.monotonic():
                return self.reply_error(403)
            lengths = self.headers.get_all("Content-Length", [])
            encodings = self.headers.get_all("Transfer-Encoding", [])
            chunked = len(encodings) == 1 and encodings[0].lower() == "chunked"
            sized = (
                len(lengths) == 1
                and len(lengths[0]) <= 12
                and lengths[0].isdigit()
                and not encodings
            )
            content_type = self.headers.get("Content-Type", "").lower()
            if content_type not in ("application/x-cpio", "application/x-dvzip") or not (
                (chunked and not lengths) or sized
            ):
                return self.reply_error(400)
            try:
                if self.headers.get("Expect", "").lower() == "100-continue":
                    self.send_response_only(100)
                    self.end_headers()
                if shutil.disk_usage(state).free < 1024**3 + MAX_WIRE:
                    return self.reply_error(503)
                record(state, "upload_started")
                with tempfile.TemporaryFile(dir=state) as wire:
                    deadline = expires
                    if chunked:
                        read_chunks(self.rfile, wire, deadline, allow_end=True)
                    else:
                        read_body(self.rfile, wire, int(lengths[0]), deadline)
                    wire.seek(0)
                    digest = hashlib.file_digest(wire, "sha256").hexdigest()
                    if content_type == "application/x-dvzip":
                        with tempfile.TemporaryFile(dir=state) as cpio:
                            decode_dvzip(wire, cpio)
                            retain(state / "quarantine", cpio, content_type, digest)
                    else:
                        retain(state / "quarantine", wire, content_type, digest)
                record(state, "quarantined")
                self.send_response(200)
                self.send_header("Content-Length", "0")
                self.send_header("Connection", "close")
                self.end_headers()
            except (ValueError, OSError):
                record(state, "upload_failed")
                self.reply_error(422)
            self.close_connection = True

        def do_GET(self):
            self.reply_error(405)

        def do_HEAD(self):
            self.reply_error(405)

    class GuardedHTTPServer(HTTPServerV6):
        last_check = 0

        def get_request(self):
            connection, address = super().get_request()
            try:
                if not peer_allowed(address, index):
                    raise OSError("Peer is outside the dedicated link")
                connection.settimeout(15)
                return self.tls_context.wrap_socket(connection, server_side=True), address
            except OSError:
                connection.close()
                raise

        def service_actions(self):
            if time.monotonic() - self.last_check > 10:
                transport_ready(selected)
                self.last_check = time.monotonic()

    class Server(AirDropServer):
        def _init_server(self):
            if not self.ip_addr.is_link_local:
                raise ValueError("AWDL must have an IPv6 link-local address")
            Handler.config = self.config
            address = (str(self.ip_addr), PORT, 0, index)
            server = GuardedHTTPServer(address, Handler)
            try:
                server.tls_context = self.config.get_ssl_context()
            except Exception:
                server.server_close()
                raise
            return server

    server = Server(config)

    def stop(_signal, _frame):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGALRM, stop)
    remaining = expires - time.monotonic()
    if remaining <= 0:
        server.http_server.server_close()
        server.zeroconf.close()
        raise ValueError("Acceptance window expired")
    signal.setitimer(signal.ITIMER_REAL, remaining)
    try:
        server.start_service()
        server.start_server()
    except KeyboardInterrupt:
        pass
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        server.zeroconf.unregister_all_services()
        server.zeroconf.close()
        server.http_server.server_close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "action", choices=("check", "diagnose", "serve-window", "drain", "status", "retry")
    )
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--token-file", type=Path)
    parser.add_argument("--id")
    parser.add_argument("--backend", choices=tuple(BACKENDS), default="owl")
    args = parser.parse_args()
    if args.action == "diagnose":
        checks = {}
        blockers = {}
        for name, operation in (
            ("owner_configuration", lambda: configuration(args.config)),
            ("transport", lambda: transport_ready(args.backend)),
            ("opendrop_version", lambda: importlib.metadata.version("opendrop") == "0.13.0"),
        ):
            try:
                checks[name] = operation() is not False
            except TransportFailure as error:
                checks[name] = False
                blockers[name] = {"code": error.code, "message": str(error)}
            except (
                OSError,
                ValueError,
                KeyError,
                subprocess.SubprocessError,
                importlib.metadata.PackageNotFoundError,
            ):
                checks[name] = False
                blockers[name] = {"code": "check_failed"}
        try:
            service = service_report(backend(args.backend).unit)
        except TransportFailure as error:
            service = {"code": error.code, "message": str(error)}
        print(
            json.dumps(
                {
                    "checks": checks,
                    "blockers": blockers,
                    "service": service,
                    "ready": all(checks.values()),
                    "discovery_verified": False,
                }
            )
        )
        raise SystemExit(0 if all(checks.values()) else 1)
    if args.action == "status":
        root = args.state / "queue"
        counts = {
            name: sum(1 for _ in (root / name).iterdir()) if (root / name).is_dir() else 0
            for name in ("pending", "completed", "failed")
        }
        counts["failed_ids"] = (
            sorted(p.name for p in (root / "failed").iterdir())[:32]
            if (root / "failed").is_dir()
            else []
        )
        counts["progress"] = progress(args.state)
        # Report only verification states, never filenames or peer identities.
        receipts = sorted(
            (root / "completed").glob("*/receipt.json"),
            key=lambda path: path.stat().st_mtime,
            reverse=True,
        )[:32]
        counts["recent_archive_verification"] = []
        for path in receipts:
            try:
                receipt = json.loads(path.read_text())
                counts["recent_archive_verification"].append(
                    {
                        key: receipt.get(key)
                        for key in ("canonical_archive", "gallery", "printing", "staged")
                    }
                )
            except (OSError, ValueError):
                continue
        counts["quarantined"] = (
            sum(1 for p in (args.state / "quarantine").iterdir() if p.is_dir())
            if (args.state / "quarantine").is_dir()
            else 0
        )
        print(json.dumps(counts))
        return
    if args.action == "drain":
        if not args.token_file:
            parser.error("--token-file is required")
        print(json.dumps({"outcomes": drain(args.state / "queue", args.token_file)}))
        return
    if args.action == "retry":
        if not args.id:
            parser.error("--id is required")
        retry(args.state / "queue", args.id)
        print(json.dumps({"status": "queued"}))
        return
    if args.action == "serve-window":
        expires = window_deadline(args.config)
        selected = selection(args.config)
        name = next(key for key, spec in BACKENDS.items() if spec == selected)
        transport_ready(name)
        os.umask(0o077)
        serve(private_dir(args.state), expires, name)
        return
    configuration(args.config)
    transport_ready(args.backend)
    socket.if_nametoindex(INTERFACE)
    if importlib.metadata.version("opendrop") != "0.13.0":
        raise ValueError("Receiver requires the reviewed OpenDrop 0.13.0")
    if args.action == "check":
        print(json.dumps({"awdl_interface": INTERFACE, "discovery_verified": False}))
        return


if __name__ == "__main__":
    main()
