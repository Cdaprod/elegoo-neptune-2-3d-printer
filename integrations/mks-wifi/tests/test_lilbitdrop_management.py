"""Exercise user-unit rollback without touching systemd or production paths."""

import importlib.util
from pathlib import Path
from types import SimpleNamespace

import pytest


def test_user_unit_install_and_rollback(tmp_path, monkeypatch):
    path = Path(__file__).parents[3] / "deploy/raspberry-pi/lilbitdrop/manage.py"
    spec = importlib.util.spec_from_file_location("lilbitdrop_manage_test", path)
    manage = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(manage)
    units_dir = tmp_path / "units"
    units_dir.mkdir()
    backups = tmp_path / "backups"
    monkeypatch.setattr(manage, "UNIT_DIR", units_dir)
    monkeypatch.setattr(manage, "BACKUPS", backups)
    monkeypatch.setattr(manage, "preflight", lambda repo: None)
    monkeypatch.setattr(manage, "health", lambda: None)
    calls = []
    monkeypatch.setattr(
        manage,
        "systemctl",
        lambda *args, **kwargs: (calls.append(args), SimpleNamespace(returncode=0))[1],
    )
    for name in manage.UNITS:
        (units_dir / name).write_bytes(b"original")
    manage.install(tmp_path, {name: b"candidate" for name in manage.UNITS})
    snapshot = next(backups.iterdir())
    assert all((units_dir / n).read_bytes() == b"candidate" for n in manage.UNITS)
    (units_dir / manage.UNITS[0]).write_bytes(b"unrelated edit")
    with pytest.raises(ValueError, match="changed"):
        manage.restore(snapshot)
    (units_dir / manage.UNITS[0]).write_bytes(b"candidate")
    manage.restore(snapshot)
    assert all((units_dir / n).read_bytes() == b"original" for n in manage.UNITS)
    assert ("daemon-reload",) in calls
