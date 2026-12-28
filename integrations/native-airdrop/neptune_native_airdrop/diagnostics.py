"""Private, bounded progress counters; never record peer names or file content."""

import json
import time

from .spool import write_json

EVENTS = {"discovered", "negotiated", "upload_started", "quarantined", "upload_failed"}


def record(state, event):
    if event not in EVENTS:
        raise ValueError("Unknown AirDrop event")
    path = state / "progress.json"
    try:
        data = json.loads(path.read_text())
    except (FileNotFoundError, ValueError):
        data = {"counts": {}}
    counts = data.get("counts", {})
    data = {
        "counts": {
            key: min(2**31 - 1, max(0, value))
            for key, value in counts.items()
            if key in EVENTS and type(value) is int
        },
        "last_event": event,
        "updated_at": time.time(),
    }
    data["counts"][event] = min(2**31 - 1, data["counts"].get(event, 0) + 1)
    try:
        write_json(path, data)
    except OSError:
        pass  # Progress reporting must not turn a full disk into a successful upload.


def progress(state):
    path = state / "progress.json"
    return json.loads(path.read_text()) if path.is_file() else {"counts": {}}
