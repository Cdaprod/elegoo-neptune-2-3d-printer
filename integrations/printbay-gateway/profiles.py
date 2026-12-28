"""Resolve the installed Elegoo preset inheritance without changing Orca settings."""

import hashlib
import json
from pathlib import Path

ROOT = Path.home() / "Library/Application Support/OrcaSlicer"
NAMES = {
    "machine": "Neptune Observatory",
    "process": "Elegoo Neptune 2 0.20 mm Balanced",
    "filament": "Panchroma PLA Matte - Neptune 2",
}


def resolve(root=ROOT, names=NAMES):
    result = {}
    for kind, name in names.items():
        index = {}
        # User presets override vendor presets. Limit system resolution to Elegoo.
        for path in sorted(root.glob("system/Elegoo/" + kind + "/**/*.json")):
            data = json.loads(path.read_text())
            key = data.get("name", path.stem)
            if key in index:
                raise ValueError("Ambiguous vendor preset: " + key)
            index[key] = data
        user_keys = set()
        for path in sorted(root.glob("user/*/" + kind + "/*.json")):
            data = json.loads(path.read_text())
            key = data.get("name", path.stem)
            if key in user_keys:
                raise ValueError("Ambiguous user preset: " + key)
            index[key] = data
            user_keys.add(key)
        chain, seen, current = [], set(), name
        while current:
            if current in seen or current not in index:
                raise ValueError("Missing or cyclic preset: " + str(current))
            seen.add(current)
            data = index[current]
            chain.append((current, data))
            current = data.get("inherits")
        merged = {}
        for _, data in reversed(chain):
            merged.update(data)
        merged.pop("inherits", None)
        merged["name"] = name
        result[kind] = {
            "name": name,
            "chain": [n for n, _ in chain],
            "settings": merged,
        }
    return result


def fingerprint(profiles):
    raw = json.dumps(profiles, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(raw).hexdigest()


def write_settings(profiles, directory):
    paths = {}
    for kind, entry in profiles.items():
        path = directory / (kind + ".json")
        path.write_text(json.dumps(entry["settings"], sort_keys=True))
        paths[kind] = path
    return paths
