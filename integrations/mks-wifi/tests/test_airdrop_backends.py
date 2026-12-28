"""Isolated transport qualification: no radio, service, or printer actions."""

import hashlib
import http.client
import http.server
import importlib
import io
import ipaddress
import stat
import sys
import threading
import time
import zlib
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest
from test_airdrop_receiver import cpio


@pytest.fixture
def native(monkeypatch):
    root = Path(__file__).parents[3] / "integrations/native-airdrop"
    monkeypatch.syspath_prepend(str(root))
    return lambda name: importlib.import_module("neptune_native_airdrop." + name)


def dvzip(data):
    frames = []
    for part in (data[:17], data[17:]):
        compressed = zlib.compress(part, level=0)
        frames.append(len(compressed).to_bytes(4, "big") + compressed)
    return b"".join(frames)


def test_modern_wire_is_bounded_and_exact(native, monkeypatch):
    wire = native("wire")
    payload = cpio([("part.step", stat.S_IFREG, b"ISO-10303-21;\nEND-ISO-10303-21;")])
    encoded = dvzip(payload)
    output = io.BytesIO()
    wire.decode_dvzip(io.BytesIO(encoded), output)
    assert output.read() == payload
    for invalid in (encoded[:-1], encoded + b"x", b"\0\0\0\0", b"\0\0\0\x03bad"):
        with pytest.raises(ValueError):
            wire.decode_dvzip(io.BytesIO(invalid), io.BytesIO())
    bomb = zlib.compress(b"x" * 4096)
    monkeypatch.setattr(wire, "MAX_WIRE", 1024)
    with pytest.raises(ValueError):
        wire.decode_dvzip(io.BytesIO(len(bomb).to_bytes(4, "big") + bomb), io.BytesIO())


def test_quarantine_review_requires_exact_digest_and_queues_once(native, tmp_path, monkeypatch):
    quarantine, review, spool = (native(name) for name in ("quarantine", "review", "spool"))
    monkeypatch.setattr(spool.shutil, "disk_usage", lambda _: SimpleNamespace(free=10**12))
    data = b"ISO-10303-21;\nEND-ISO-10303-21;"
    root, queue = tmp_path / "quarantine", tmp_path / "queue"
    identity = quarantine.retain(root, io.BytesIO(cpio([("part.step", stat.S_IFREG, data)])))
    expected = hashlib.sha256(data).hexdigest()
    assert review.inspect(root, identity)["sha256"] == expected
    assert not queue.exists()
    with pytest.raises(ValueError, match="checksum"):
        review.approve(root, queue, identity, "0" * 64)
    result = review.approve(root, queue, identity, expected)
    assert result["status"] == "queued_for_archive"
    assert review.approve(root, queue, identity, expected) == result
    assert len(list((queue / "pending").iterdir())) == 1
    (root / identity / "transfer.cpio").write_bytes(b"changed")
    with pytest.raises(ValueError, match="checksum"):
        review.inspect(root, identity)


def test_review_recovers_after_queue_publication(native, tmp_path, monkeypatch):
    quarantine, review, spool = (native(name) for name in ("quarantine", "review", "spool"))
    monkeypatch.setattr(spool.shutil, "disk_usage", lambda _: SimpleNamespace(free=10**12))
    data = b"ISO-10303-21;\nEND-ISO-10303-21;"
    root, queue = tmp_path / "quarantine", tmp_path / "queue"
    identity = quarantine.retain(root, io.BytesIO(cpio([("part.step", stat.S_IFREG, data)])))
    expected = hashlib.sha256(data).hexdigest()
    write = review.write_json

    def interrupted(*_args):
        raise OSError("interrupted")

    monkeypatch.setattr(review, "write_json", interrupted)
    with pytest.raises(OSError):
        review.approve(root, queue, identity, expected)
    monkeypatch.setattr(review, "write_json", write)
    assert review.approve(root, queue, identity, expected)["queue_id"] == identity
    assert len(list((queue / "pending").iterdir())) == 1


def test_backend_selection_and_window_are_allowlisted(native, tmp_path, monkeypatch):
    backends, window, guard = (native(name) for name in ("backends", "window", "radio_guard"))
    assert backends.backend("rust-tplink").usb_id == "2357:0120"
    assert backends.backend("rust-alfa").unit != backends.backend("owl").unit
    with pytest.raises(ValueError):
        backends.backend("wlan0")
    with pytest.raises(ValueError):
        guard.supervise("wlan0")
    boot = tmp_path / "boot"
    boot.write_text("boot")
    monkeypatch.setattr(window, "BOOT_ID", boot)
    monkeypatch.setattr(window, "time", SimpleNamespace(monotonic=lambda: 1000.0))
    calls = []
    monkeypatch.setattr(
        window.subprocess,
        "run",
        lambda cmd, **kw: calls.append(cmd) or SimpleNamespace(stdout="990000000"),
    )
    config = tmp_path / "window.json"
    window.create(config, "rust-tplink")
    assert window.deadline(config) == 1290
    assert "neptune-awdl-rust@tplink.service" in calls[0]
    assert window.selection(config) == backends.backend("rust-tplink")


def test_missing_chunk_terminator_requires_complete_valid_envelope(native):
    receiver = native("receiver")
    data = cpio([("part.step", stat.S_IFREG, b"ISO-10303-21;")])
    chunks = f"{len(data):x}\r\n".encode() + data + b"\r\n"
    out = io.BytesIO()
    receiver.read_chunks(io.BytesIO(chunks), out, float("inf"), allow_end=True)
    assert native("spool").unpack_one(out, io.BytesIO()) == "part.step"
    with pytest.raises(ValueError):
        receiver.read_chunks(io.BytesIO(chunks[:-3]), io.BytesIO(), float("inf"), allow_end=True)
    with pytest.raises(ValueError):
        receiver.read_chunks(io.BytesIO(chunks), io.BytesIO(), float("inf"))


def test_progress_contains_no_peer_or_file_data(native, tmp_path):
    diagnostics = native("diagnostics")
    diagnostics.record(tmp_path, "discovered")
    diagnostics.record(tmp_path, "negotiated")
    assert diagnostics.progress(tmp_path)["counts"] == {"discovered": 1, "negotiated": 1}
    with pytest.raises(ValueError):
        diagnostics.record(tmp_path, "private filename")


def test_awdl_neighbor_signal_redacts_addresses(native, tmp_path):
    probe = native("probe")
    assert probe.neighbor_summary(tmp_path, None) == {"available": False}
    (tmp_path / "awdl0").mkdir()

    def run(*_args, **_kwargs):
        return SimpleNamespace(
            stdout='[{"dst":"fe80::1","state":["REACHABLE"]},{"dst":"fe80::2","state":["FAILED"]}]'
        )

    assert probe.neighbor_summary(tmp_path, run) == {"available": True, "link_local_neighbors": 1}


def test_receiver_http_quarantines_modern_upload_without_processing(native, tmp_path, monkeypatch):
    receiver, review = (native(name) for name in ("receiver", "review"))
    ready = threading.Event()
    servers, errors = [], []

    class Config:
        def __init__(self, **_kwargs):
            pass

        def get_ssl_context(self):
            return SimpleNamespace(wrap_socket=lambda sock, **_kw: sock)

    class Handler(http.server.BaseHTTPRequestHandler):
        def handle_discover(self):
            assert self.rfile.read(int(self.headers["Content-Length"])) == b"plist"
            self.send_response(200)
            self.send_header("Content-Length", "0")
            self.end_headers()

        handle_ask = handle_discover

    class HTTPServer(http.server.HTTPServer):
        def __init__(self, _address, handler):
            super().__init__(("127.0.0.1", 0), handler)

    class Server:
        def __init__(self, config):
            self.config = config
            self.ip_addr = ipaddress.IPv6Address("fe80::1")
            self.http_server = self._init_server()
            self.zeroconf = SimpleNamespace(
                unregister_all_services=lambda: None, close=lambda: None
            )
            servers.append(self.http_server)

        def start_service(self):
            pass

        def start_server(self):
            ready.set()
            self.http_server.serve_forever(poll_interval=0.02)

    package, config, server = (
        ModuleType(name) for name in ("opendrop", "opendrop.config", "opendrop.server")
    )
    config.AirDropConfig = Config
    server.AirDropServer, server.AirDropServerHandler, server.HTTPServerV6 = (
        Server,
        Handler,
        HTTPServer,
    )
    for module in (package, config, server):
        monkeypatch.setitem(sys.modules, module.__name__, module)
    monkeypatch.setattr(receiver.importlib.metadata, "version", lambda _name: "0.13.0")
    monkeypatch.setattr(receiver.socket, "if_nametoindex", lambda _name: 1)
    monkeypatch.setattr(receiver, "peer_allowed", lambda *_args: True)
    monkeypatch.setattr(receiver, "transport_ready", lambda *_args: None)
    monkeypatch.setattr(receiver.signal, "signal", lambda *_args: None)
    monkeypatch.setattr(receiver.signal, "setitimer", lambda *_args: None)
    monkeypatch.setattr(receiver.shutil, "disk_usage", lambda _: SimpleNamespace(free=10**12))

    def serve():
        try:
            receiver.serve(tmp_path / "state", time.monotonic() + 20, "rust-tplink")
        except Exception as error:
            errors.append(error)
            ready.set()

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    assert ready.wait(5) and not errors
    try:
        connection = http.client.HTTPConnection(*servers[0].server_address, timeout=5)
        for path in ("/Discover", "/Ask"):
            connection.request("POST", path, iter([b"plist"]), encode_chunked=True)
            response = connection.getresponse()
            assert response.status == 200
            response.read()
        payload = b"ISO-10303-21;\nEND-ISO-10303-21;"
        encoded = dvzip(cpio([("part.step", stat.S_IFREG, payload)]))
        connection.request(
            "POST",
            "/Upload",
            iter([encoded]),
            {"Content-Type": "application/x-dvzip"},
            encode_chunked=True,
        )
        response = connection.getresponse()
        assert response.status == 200
        response.read()
        connection.close()
        root = tmp_path / "state/quarantine"
        identity = next(root.iterdir()).name
        assert review.inspect(root, identity)["sha256"] == hashlib.sha256(payload).hexdigest()
        assert not (tmp_path / "state/queue").exists()
    finally:
        servers[0].shutdown()
        thread.join(5)
    assert not thread.is_alive() and not errors
