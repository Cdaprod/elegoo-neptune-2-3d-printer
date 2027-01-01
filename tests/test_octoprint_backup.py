import importlib.util
import io
import json
from pathlib import Path
import sqlite3
import tarfile

import pytest


def module():
    path = Path(__file__).parents[1] / "deploy/raspberry-pi/octoprint/prepare.py"
    spec = importlib.util.spec_from_file_location("octoprint_prepare", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_snapshot_copies_consistent_sqlite_and_configuration(tmp_path):
    source = tmp_path / "volume"
    source.mkdir()
    (source / "config.yaml").write_text("setting: value\n")
    with sqlite3.connect(source / "history.db") as db:
        db.execute("create table history (id integer)")
        db.execute("insert into history values (1)")
    output = io.BytesIO()
    module().stream_snapshot(source, output)
    output.seek(0)
    with tarfile.open(fileobj=output) as archive:
        assert archive.extractfile("config.yaml").read() == b"setting: value\n"
        assert "history.db" in json.load(archive.extractfile("backup-manifest.json"))
        restored = tmp_path / "restored.db"
        restored.write_bytes(archive.extractfile("history.db").read())
    with sqlite3.connect(restored) as db:
        assert db.execute("select id from history").fetchone() == (1,)


def test_snapshot_rejects_symlinks(tmp_path):
    (tmp_path / "link").symlink_to("/etc/passwd")
    with pytest.raises(ValueError, match="unsupported"):
        module().stream_snapshot(tmp_path, io.BytesIO())


def test_reuse_requires_a_scoped_rollback_tag_and_image():
    with pytest.raises(ValueError, match="rollback tag and image"):
        module().prepare("a" * 40, reuse_rollback_tag="unscoped:tag")
