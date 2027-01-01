"""Native receiver handoff uses canonical archive only, with no radio or printer."""

import hashlib
import importlib.util
import io
import json
import socket
import stat
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
import uvicorn
from test_observatory import make_service

from mks_wifi_bridge.motion_timeline import MotionTimeline
from mks_wifi_bridge.observatory import create_app


def adapter():
    path = Path(__file__).parents[3] / "integrations/native-airdrop/submit.py"
    spec = importlib.util.spec_from_file_location("native_airdrop_submit", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_native_archive_only_and_spool_boundaries(tmp_path, monkeypatch):
    token = "scoped-test-" + "x" * 32
    monkeypatch.setenv("NEPTUNE_INGESTION_TOKEN", token)
    token_file = tmp_path / "token"
    token_file.write_text(token)
    token_file.chmod(0o600)
    spool = tmp_path / "spool"
    spool.mkdir(mode=0o700)
    data = b"v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n"
    (spool / "mesh.obj").write_bytes(data)
    (spool / "link.obj").symlink_to(spool / "mesh.obj")
    app = create_app(make_service(), timeline=MotionTimeline(tmp_path / "ledger.sqlite"))
    module = adapter()
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(16)
        api = uvicorn.Server(uvicorn.Config(app, lifespan="off", log_level="error"))
        thread = threading.Thread(target=api.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 10
            while not api.started and time.monotonic() < deadline:
                time.sleep(0.02)
            assert api.started
            receipt = module.submit(spool, "mesh.obj", token_file, listener.getsockname()[1])
            assert receipt["sha256"] == hashlib.sha256(data).hexdigest()
            assert receipt["canonical_archive"] == "verified" and receipt["archived"]
            assert receipt["printing"] is False and receipt["staged"] is False
            native_dir = Path(__file__).parents[3] / "integrations/native-airdrop"
            monkeypatch.syspath_prepend(str(native_dir))
            from neptune_native_airdrop import quarantine, review
            from neptune_native_airdrop import spool as native_spool
            from test_airdrop_receiver import cpio

            monkeypatch.setattr(
                native_spool.shutil, "disk_usage", lambda _: SimpleNamespace(free=10**12)
            )
            step = b"ISO-10303-21;\nEND-ISO-10303-21;"
            queue = tmp_path / "queue"
            quarantine_root = tmp_path / "quarantine"
            received = quarantine.retain(
                quarantine_root, io.BytesIO(cpio([("part.step", stat.S_IFREG, step)]))
            )
            assert not queue.exists()
            approved = review.approve(
                quarantine_root, queue, received, hashlib.sha256(step).hexdigest()
            )
            identity = approved["queue_id"]
            assert native_spool.drain(queue, token_file, listener.getsockname()[1]) == ["archived"]
            saved = json.loads((queue / "completed" / identity / "receipt.json").read_text())
            assert saved["sha256"] == hashlib.sha256(step).hexdigest()
            assert saved["canonical_archive"] == "verified"
            assert saved["gallery"] == "models_registered"
            assert saved["printing"] is False and saved["staged"] is False
            with pytest.raises(OSError):
                module.submit(spool, "link.obj", token_file)
            with pytest.raises(ValueError):
                module.submit(spool, "../mesh.obj", token_file)
            token_file.chmod(0o644)
            with pytest.raises(ValueError):
                module.submit(spool, "mesh.obj", token_file)
        finally:
            api.should_exit = True
            thread.join(timeout=5)
