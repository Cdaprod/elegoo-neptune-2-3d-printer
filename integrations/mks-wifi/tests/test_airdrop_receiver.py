"""Exercise native handoff and guards without a radio or printer."""

import gzip
import hashlib
import importlib
import io
import json
import os
import stat
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from zipfile import ZipFile

import pytest


@pytest.fixture
def modules(monkeypatch):
    root = Path(__file__).parents[3] / "integrations/native-airdrop"
    monkeypatch.syspath_prepend(str(root))
    package = "neptune_native_airdrop"
    return tuple(
        importlib.import_module(f"{package}.{name}")
        for name in ("spool", "receiver", "radio_guard")
    )


def cpio(entries, newc=False):
    result = bytearray()
    for name, mode, data in [*entries, ("TRAILER!!!", 0, b"")]:
        encoded = name.encode() + b"\0"
        if newc:
            fields = [1, mode, 0, 0, 1, 0, len(data), 0, 0, 0, 0, len(encoded), 0]
            header = b"070701" + "".join(f"{x:08x}" for x in fields).encode()
            align = 4
        else:
            header = (
                "070707"
                + f"{0:06o}{1:06o}{mode:06o}{0:06o}{0:06o}"
                + f"{1:06o}{0:06o}{0:011o}{len(encoded):06o}{len(data):011o}"
            ).encode()
            align = 1
        result.extend(header + encoded)
        result.extend(b"\0" * (-(len(header) + len(encoded)) % align))
        result.extend(data)
        result.extend(b"\0" * (-len(data) % align))
    return bytes(result)


@pytest.mark.parametrize("newc", [False, True])
@pytest.mark.parametrize("compressed", [False, True])
def test_cpio_accepts_only_one_regular_model(modules, newc, compressed):
    spool, _, _ = modules
    raw = b"ISO-10303-21;\nEND-ISO-10303-21;"
    out = io.BytesIO()
    wire = cpio([("./part.step", stat.S_IFREG, raw)], newc)
    if compressed:
        wire = gzip.compress(wire)
    assert spool.unpack_one(io.BytesIO(wire), out) == "part.step"
    assert out.getvalue() == raw
    for entries in (
        [("../part.step", stat.S_IFREG, raw)],
        [("part.step", stat.S_IFLNK, raw)],
        [("part.gcode", stat.S_IFREG, raw)],
        [("a.step", stat.S_IFREG, raw), ("b.step", stat.S_IFREG, raw)],
    ):
        with pytest.raises(ValueError):
            spool.unpack_one(io.BytesIO(cpio(entries, newc)), io.BytesIO())
    with pytest.raises(ValueError):
        spool.unpack_one(io.BytesIO(cpio([("a.step", stat.S_IFREG, raw)], newc)[:-8]), io.BytesIO())


def test_queue_retry_and_verified_receipt(modules, tmp_path, monkeypatch):
    spool, _, _ = modules
    monkeypatch.setattr(spool.shutil, "disk_usage", lambda _: SimpleNamespace(free=10**12))
    root = tmp_path / "queue"
    raw = b"ISO-10303-21;\nEND-ISO-10303-21;"
    identity = spool.enqueue(root, io.BytesIO(cpio([("part.step", stat.S_IFREG, raw)])))
    assert (root / "pending" / identity / "part.step").read_bytes() == raw

    def unavailable(*_args, **_kwargs):
        raise OSError("offline")

    monkeypatch.setattr(spool, "submit", unavailable)
    for i in range(5):
        assert spool.drain(root, tmp_path / "token", clock=lambda i=i: 10**10 + i * 10000)
    assert (root / "failed" / identity).is_dir()
    spool.retry(root, identity)
    expected = hashlib.sha256(raw).hexdigest()

    def success(_item, _name, _token, _port, expected_sha):
        assert expected_sha == expected
        return {"sha256": expected, "canonical_archive": "verified"}

    monkeypatch.setattr(spool, "submit", success)
    assert spool.drain(root, tmp_path / "token") == ["archived"]
    assert (root / "completed" / identity / "receipt.json").is_file()
    assert not (root / "completed" / identity / "part.step").exists()


def test_chunk_limits_and_link_scope(modules):
    _, receiver, _ = modules
    output = io.BytesIO()
    receiver.read_chunks(io.BytesIO(b"3\r\nabc\r\n0\r\n\r\n"), output, float("inf"))
    assert output.read() == b"abc"
    for raw in (b"ffffffff\r\n", b"3\r\nabcXX", b"0\r\nTrailer: x\r\n"):
        with pytest.raises(ValueError):
            receiver.read_chunks(io.BytesIO(raw), io.BytesIO(), float("inf"))
    assert receiver.peer_allowed(("fe80::1", 1, 0, 7), 7)
    assert not receiver.peer_allowed(("192.168.0.1", 1), 7)
    assert not receiver.peer_allowed(("fe80::1", 1, 0, 8), 7)


def test_guard_preserves_management_route(modules, tmp_path):
    _, _, guard = modules
    net = tmp_path / "net"
    (net / "wlan1").mkdir(parents=True)
    device = tmp_path / "usb"
    device.mkdir()
    (device / "idVendor").write_text("0bda")
    (device / "idProduct").write_text("0811")
    (net / "wlan1/device").symlink_to(device, target_is_directory=True)

    def query(*args):
        if args[:2] == ("address", "show"):
            return (
                [{"addr_info": []}]
                if args[-1] == "wlan1"
                else [{"addr_info": [{"family": "inet", "local": "192.168.0.20"}]}]
            )
        return [{"dev": "wlan0"}] if args[0] == "-4" else []

    assert guard.check(net, query)["management_address_preserved"]

    def unsafe(*args):
        return [{"dev": "wlan1"}] if args[0] == "-4" else query(*args)

    with pytest.raises(ValueError):
        guard.check(net, unsafe)
    (device / "idProduct").write_text("0000")
    with pytest.raises(ValueError):
        guard.check(net, query)


def test_owner_configuration_is_private_and_explicit(modules, tmp_path):
    _, receiver, _ = modules
    config = tmp_path / "config.json"
    config.write_text(
        '{"enabled":true,"allow_unverified_peers":true,"radio":"wlan1","interface":"awdl0"}'
    )
    config.chmod(0o600)
    assert receiver.configuration(config)["enabled"]
    config.chmod(0o644)
    with pytest.raises(ValueError):
        receiver.configuration(config)


def test_supervisor_stops_child_when_management_guard_fails(modules, monkeypatch):
    _, _, guard = modules
    events = []

    class Child:
        def poll(self):
            return None

        def terminate(self):
            events.append("terminated")

        def wait(self, timeout):
            return 0

    checks = iter([True, False])

    def check():
        if not next(checks):
            raise ValueError("management route changed")

    monkeypatch.setattr(guard, "check", check)
    monkeypatch.setattr(guard.subprocess, "Popen", lambda *_a, **_kw: Child())
    monkeypatch.setattr(guard.signal, "signal", lambda *_a: None)
    monkeypatch.setattr(guard.time, "sleep", lambda *_a: None)
    with pytest.raises(ValueError, match="management route"):
        guard.supervise()
    assert events == ["terminated"]


def test_checksum_mismatch_never_reaches_ingestion(modules, tmp_path, monkeypatch):
    submit = importlib.import_module("neptune_native_airdrop.submit")
    directory = tmp_path / "spool"
    directory.mkdir(mode=0o700)
    (directory / "part.step").write_bytes(b"ISO-10303-21;\nEND-ISO-10303-21;")
    token = tmp_path / "token"
    token.write_text("x" * 40)
    token.chmod(0o600)
    monkeypatch.setattr(submit, "forward", lambda *_a, **_kw: pytest.fail("Unexpected upload"))
    with pytest.raises(ValueError, match="checksum"):
        submit.submit(directory, "part.step", token, expected_sha="0" * 64)


def test_unsliced_3mf_accepted_but_sliced_rejected(modules, tmp_path, monkeypatch):
    spool, _, _ = modules
    monkeypatch.setattr(spool.shutil, "disk_usage", lambda _: SimpleNamespace(free=10**12))

    def package(sliced):
        out = io.BytesIO()
        with ZipFile(out, "w") as archive:
            archive.writestr("[Content_Types].xml", "<Types/>")
            archive.writestr("3D/3dmodel.model", "<model/>")
            if sliced:
                archive.writestr("Metadata/plate_1.gcode", "G1 X0")
        return out.getvalue()

    queue = tmp_path / "queue"
    assert spool.enqueue(queue, io.BytesIO(cpio([("part.3mf", stat.S_IFREG, package(False))])))
    with pytest.raises(ValueError, match="unsliced"):
        spool.enqueue(queue, io.BytesIO(cpio([("part.3mf", stat.S_IFREG, package(True))])))
    assert len(list((queue / "pending").iterdir())) == 1


def test_quarantine_retains_only_original_envelope(modules, tmp_path, monkeypatch):
    quarantine = importlib.import_module("neptune_native_airdrop.quarantine")
    monkeypatch.setattr(quarantine.shutil, "disk_usage", lambda _: SimpleNamespace(free=10**12))
    wire = gzip.compress(cpio([("part.step", stat.S_IFREG, b"unreviewed content")]))
    root = tmp_path / "quarantine"
    identity = quarantine.retain(root, io.BytesIO(wire))
    assert sorted(p.name for p in (root / identity).iterdir()) == ["receipt.json", "transfer.cpio"]
    assert (root / identity / "transfer.cpio").read_bytes() == wire
    receipt = json.loads((root / identity / "receipt.json").read_text())
    assert receipt["wire_sha256"] == hashlib.sha256(wire).hexdigest()
    assert receipt["status"] == "quarantined" and receipt["processed"] is False
    with pytest.raises(ValueError):
        quarantine.retain(root, io.BytesIO(cpio([("part.gcode", stat.S_IFREG, b"G1 X0")])))
    monkeypatch.setattr(quarantine, "MAX_ITEMS", 1)
    with pytest.raises(ValueError, match="capacity"):
        quarantine.retain(root, io.BytesIO(wire))


def test_window_expires_at_earliest_deadline(modules, tmp_path, monkeypatch):
    window = importlib.import_module("neptune_native_airdrop.window")
    boot = tmp_path / "boot"
    boot.write_text("boot-one")
    monkeypatch.setattr(window, "BOOT_ID", boot)
    monkeypatch.setattr(window, "time", SimpleNamespace(monotonic=lambda: 1000.0))
    monkeypatch.setattr(
        window.subprocess, "run", lambda *_a, **_kw: SimpleNamespace(stdout="990000000")
    )
    config = tmp_path / "window.json"
    window.create(config)
    assert window.deadline(config) == 1290.0
    monkeypatch.setattr(window, "time", SimpleNamespace(monotonic=lambda: 1291.0))
    with pytest.raises(ValueError):
        window.deadline(config)
    monkeypatch.setattr(window, "time", SimpleNamespace(monotonic=lambda: 1000.0))
    boot.write_text("boot-two")
    with pytest.raises(ValueError):
        window.deadline(config)


def test_deployment_entrypoint_resolves_native_receiver_with_lilbitdrop_loaded(tmp_path):
    root = Path(__file__).parents[3]
    entry = root / "deploy/raspberry-pi/airdrop/start-window.py"
    lilbitdrop = root / "integrations/lilbitdrop"
    env = {**os.environ, "PYTHONPATH": str(lilbitdrop)}
    # Reproduce the conflicting generic module before executing the real entry point.
    code = (
        "import receiver, runpy, sys; "
        "assert not hasattr(receiver, 'transport_ready'); "
        "sys.argv = [sys.argv[1], '--check-imports']; "
        "runpy.run_path(sys.argv[0], run_name='__main__')"
    )
    result = subprocess.run(
        [sys.executable, "-c", code, str(entry)],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    evidence = json.loads(result.stdout)
    assert evidence["transport_module"] == "neptune_native_airdrop.receiver"
    assert (
        Path(evidence["source"]).resolve()
        == (root / "integrations/native-airdrop/neptune_native_airdrop/receiver.py").resolve()
    )


def test_failed_service_reports_invocation_scoped_radio_error(modules, monkeypatch):
    status = importlib.import_module("neptune_native_airdrop.service_status")
    calls = []

    def run(command, **_kwargs):
        calls.append(command)
        if command[0] == "systemctl":
            return SimpleNamespace(
                stdout=(
                    "LoadState=loaded\nActiveState=failed\nSubState=failed\n"
                    "Result=exit-code\nExecMainStatus=1\nInvocationID=" + "a" * 32 + "\n"
                )
            )
        return SimpleNamespace(
            returncode=0,
            stdout=(
                "Error while receiving via netlink: Operation not supported\n"
                "Could not put device in monitor mode: wlan1\n"
            ),
        )

    monkeypatch.setattr(status.subprocess, "run", run)
    report = status.service_report()
    assert report["code"] == "radio_operation_unsupported"
    assert calls[1][-1] == "_SYSTEMD_INVOCATION_ID=" + "a" * 32
    with pytest.raises(status.TransportFailure, match="active monitor mode"):
        status.require_active()


def test_unreadable_journal_does_not_invent_radio_cause(modules, monkeypatch):
    status = importlib.import_module("neptune_native_airdrop.service_status")

    def run(command, **_kwargs):
        if command[0] == "systemctl":
            return SimpleNamespace(
                stdout=(
                    "LoadState=loaded\nActiveState=failed\nSubState=failed\n"
                    "Result=exit-code\nExecMainStatus=1\nInvocationID=" + "b" * 32 + "\n"
                )
            )
        return SimpleNamespace(returncode=1, stdout="")

    monkeypatch.setattr(status.subprocess, "run", run)
    assert status.service_report()["code"] == "service_failed"


def test_readiness_retries_only_pending_and_stops_on_failure(modules, monkeypatch):
    status = importlib.import_module("neptune_native_airdrop.service_status")
    ticks = iter([0.0, 0.0, 1.0])
    sleeps = []
    monkeypatch.setattr(
        status, "time", SimpleNamespace(monotonic=lambda: next(ticks), sleep=sleeps.append)
    )
    attempts = iter(
        [status.TransportPending("waiting"), status.TransportFailure("unsupported", "stop")]
    )

    def check():
        raise next(attempts)

    with pytest.raises(status.TransportFailure, match="stop"):
        status.wait_ready(check)
    assert sleeps == [0.5]


def test_transport_readiness_requires_running_service_and_link(modules, monkeypatch):
    _, receiver, _ = modules
    status = importlib.import_module("neptune_native_airdrop.service_status")
    monkeypatch.setattr(receiver, "check", lambda: None)
    monkeypatch.setattr(receiver, "require_active", lambda: None)
    monkeypatch.setattr(receiver, "ip_json", lambda *_args: [])
    with pytest.raises(status.TransportPending, match="link-local"):
        receiver.transport_ready()
    monkeypatch.setattr(
        receiver, "ip_json", lambda *_args: [{"addr_info": [{"scope": "link", "local": "fe80::1"}]}]
    )
    assert receiver.transport_ready() is None

    def failed():
        raise status.TransportFailure("service_failed", "failed")

    monkeypatch.setattr(receiver, "require_active", failed)
    with pytest.raises(status.TransportFailure, match="failed"):
        receiver.transport_ready()
