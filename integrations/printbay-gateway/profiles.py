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

# Versioned overrides use Orca 2.5's installed process schema. Everything else
# is inherited from the operator's existing Neptune process.
PROCESS_VERSION = "3"
PROCESS_PROFILES = {
    "Print Bay Standard": {},
    "Print Bay AutoSupport": {
        "enable_support": "1",
        "support_type": "tree(auto)",
        "support_style": "default",
        "support_threshold_angle": "30",
        "support_on_build_plate_only": "0",
        "support_top_z_distance": "0.20",
        "support_bottom_z_distance": "0.20",
        "support_interface_top_layers": "2",
        "support_interface_spacing": "0.25",
        "support_object_xy_distance": "0.35",
    },
}
PROCESS_PROFILES["Print Bay Standard"] = {"enable_support": "0"}
PROCESS_PROFILES["Print Bay Tree"] = {
    **PROCESS_PROFILES["Print Bay AutoSupport"],
    "support_critical_regions_only": "0",
    "support_remove_small_overhang": "1",
    "support_interface_bottom_layers": "2",
}
PROCESS_PROFILES["Print Bay Normal Snug"] = {
    **PROCESS_PROFILES["Print Bay AutoSupport"],
    "support_type": "normal(auto)",
    "support_style": "snug",
    "support_critical_regions_only": "0",
    "support_remove_small_overhang": "1",
    "support_interface_bottom_layers": "2",
}
PRECISION = {
    "layer_height": "0.12",
    "wall_generator": "arachne",
    "outer_wall_line_width": "0.38",
    "outer_wall_speed": "20",
    "small_perimeter_speed": "100%",
    "small_perimeter_threshold": "6",
    "min_feature_size": "10%",
    "min_bead_width": "55%",
    "resolution": "0.012",
    "xy_contour_compensation": "0",
    "xy_hole_compensation": "0",
}
PROCESS_PROFILES["Print Bay Precision Bridges"] = {
    **PRECISION,
    "enable_support": "0",
}
PROCESS_PROFILES["Print Bay Precision Fine"] = {
    **PRECISION,
    "layer_height": "0.08",
    "enable_support": "0",
}
for name, base in (("Snug", "Print Bay Normal Snug"), ("Tree", "Print Bay Tree")):
    PROCESS_PROFILES["Print Bay Precision " + name] = {
        **PROCESS_PROFILES[base],
        **PRECISION,
    }
DIAGNOSTIC_PROFILES = {
    "Print Bay NormalSupport": {
        **PROCESS_PROFILES["Print Bay AutoSupport"],
        "support_type": "normal(auto)",
    },
    "Diagnostic Arachne": {"wall_generator": "arachne"},
    "Diagnostic ThinWall": {"wall_generator": "classic", "detect_thin_wall": "1"},
    "Diagnostic TreeSmallOverhang": {
        **PROCESS_PROFILES["Print Bay AutoSupport"],
        "support_remove_small_overhang": "0",
    },
    "Diagnostic TreeClearance": {
        **PROCESS_PROFILES["Print Bay AutoSupport"],
        "support_object_xy_distance": "0.15",
    },
    "Diagnostic TreeThreshold": {
        **PROCESS_PROFILES["Print Bay AutoSupport"],
        "support_threshold_angle": "15",
    },
    "Diagnostic ArachneMin": {"wall_generator": "arachne", "min_feature_size": "10%"},
}


def resolve(root=ROOT, names=NAMES, process_profile="Print Bay Standard"):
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
        if kind == "process":
            if (
                process_profile not in PROCESS_PROFILES
                and process_profile not in DIAGNOSTIC_PROFILES
            ):
                raise ValueError("Unknown Print Bay process profile")
            overrides = {**PROCESS_PROFILES, **DIAGNOSTIC_PROFILES}[process_profile]
            if process_profile in user_keys:
                installed = index[process_profile]
                if installed.get("inherits") != name:
                    raise ValueError(
                        "Print Bay profile must inherit the configured Neptune process"
                    )
                overrides = {k: installed[k] for k in overrides if k in installed}
            merged.update(overrides)
            merged["name"] = process_profile
        result[kind] = {
            "name": process_profile if kind == "process" else name,
            "chain": ([process_profile] if kind == "process" else [])
            + [n for n, _ in chain],
            "settings": merged,
        }
    if process_profile.startswith("Print Bay Precision "):
        nozzle = result["machine"]["settings"].get("nozzle_diameter")
        if (
            not isinstance(nozzle, list)
            or not nozzle
            or any(abs(float(value) - 0.4) > 0.001 for value in nozzle)
        ):
            raise ValueError(
                "Precision Labels requires a verified 0.4 mm nozzle preset"
            )
    return result


def fingerprint(profiles):
    raw = json.dumps(profiles, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(raw).hexdigest()


def install_process_profiles(root=ROOT):
    """Add named Orca user presets without overwriting existing settings."""
    bases = [
        p
        for p in root.glob("user/*/process/*.json")
        if json.loads(p.read_text()).get("name") == NAMES["process"]
    ]
    if len(bases) != 1:
        raise ValueError("Cannot identify the installed Neptune process directory")
    version = json.loads(bases[0].read_text()).get("version")
    for name, overrides in PROCESS_PROFILES.items():
        path = bases[0].parent / (name + ".json")
        data = {
            "name": name,
            "inherits": NAMES["process"],
            "from": "User",
            "version": version,
            **overrides,
        }
        encoded = json.dumps(data, indent=2) + "\n"
        if path.exists():
            if json.loads(path.read_text()) != data:
                raise ValueError(
                    "Existing Orca profile differs; preserve and review: " + name
                )
        else:
            with path.open("x") as out:
                out.write(encoded)


def write_settings(profiles, directory):
    paths = {}
    for kind, entry in profiles.items():
        path = directory / (kind + ".json")
        path.write_text(json.dumps(entry["settings"], sort_keys=True))
        paths[kind] = path
    return paths
