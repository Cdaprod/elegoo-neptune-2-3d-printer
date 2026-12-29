"""Run the installed Orca CLI with isolated settings and output directories."""

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path
from zipfile import ZipFile

from precision_geometry import front_relief, inspect_contacts
from profiles import PROCESS_VERSION, fingerprint, resolve, write_settings
from toolpath import inspect

try:
    from support_analysis import inspect_support
except ModuleNotFoundError:
    # The installed worker receives this shared module from install.py.
    sys.path.insert(
        0, str(Path(__file__).resolve().parents[1] / "mks-wifi/src/mks_wifi_bridge")
    )
    from support_analysis import inspect_support

ORCA = Path("/Applications/OrcaSlicer.app/Contents/MacOS/OrcaSlicer")
VARIANTS = (
    ("standard", "Print Bay Standard"),
    ("tree", "Print Bay Tree"),
    ("snug", "Print Bay Normal Snug"),
)
PRECISION_VARIANTS = (
    ("standard", "Print Bay Precision Bridges"),
    ("tree", "Print Bay Precision Tree"),
    ("snug", "Print Bay Precision Snug"),
)
SUPPORT_KEYS = (
    "enable_support",
    "support_type",
    "support_style",
    "support_on_build_plate_only",
    "support_threshold_angle",
    "support_critical_regions_only",
    "support_remove_small_overhang",
    "support_top_z_distance",
    "support_bottom_z_distance",
    "support_object_xy_distance",
    "support_interface_top_layers",
    "support_interface_bottom_layers",
    "independent_support_layer_height",
    "layer_height",
)
PRECISION_KEYS = (
    "wall_generator",
    "outer_wall_line_width",
    "outer_wall_speed",
    "small_perimeter_speed",
    "small_perimeter_threshold",
    "min_feature_size",
    "min_bead_width",
    "resolution",
    "xy_contour_compensation",
    "xy_hole_compensation",
    "gap_fill_target",
    "filter_out_gap_fill",
    "nozzle_diameter",
)
MESH = {".stl", ".obj", ".3mf"}
ARCHIVE_ONLY = {".step", ".stp", ".fcstd", ".gcode"}


def validate_project(path):
    if path.suffix.lower() != ".3mf":
        return
    with ZipFile(path) as archive:
        entries = archive.infolist()
        if len(entries) > 10000 or sum(e.file_size for e in entries) > 512 * 1024**2:
            raise ValueError("3MF exceeds inspection limits")
        if any(
            e.filename.startswith("/")
            or ".." in Path(e.filename).parts
            or e.filename.lower().endswith((".gcode", ".gco", ".gc"))
            for e in entries
        ):
            raise ValueError("Sliced or unsafe 3MF must be reviewed separately")
        plates = {
            match.group(1)
            for entry in entries
            for match in [
                re.match(r"Metadata/plate_(\d+)\.", entry.filename, re.IGNORECASE)
            ]
            if match
        }
        if len(plates) > 1:
            raise ValueError("Multi-plate 3MF requires explicit plate selection")


def estimates(path):
    found = {}
    patterns = {
        "print_time": r"^;\s*estimated printing time \(normal mode\)\s*=\s*(.+)",
        "filament_grams": r"^;\s*filament used \[g\]\s*=\s*(.+)",
        "filament_mm": r"^;\s*filament used \[mm\]\s*=\s*(.+)",
    }
    with path.open(errors="replace") as stream:
        for line in stream:
            for key, pattern in patterns.items():
                match = re.match(pattern, line)
                if match:
                    found[key] = match.group(1).strip()[:100]
    return found


def slice_with_profile(
    source, job_dir, profile, timeout, statistics=True, overrides=None
):
    job_dir.mkdir(parents=True, exist_ok=True)
    presets = resolve(process_profile=profile)
    if overrides:
        # Overrides are limited by the caller to versioned precision layer height.
        presets["process"]["settings"].update(overrides)
    settings = write_settings(presets, job_dir)
    banner = subprocess.run(
        [str(ORCA), "--help"], capture_output=True, text=True, timeout=30, check=False
    ).stdout.splitlines()
    if not banner or not banner[0].startswith("OrcaSlicer-"):
        raise ValueError("Cannot identify the installed OrcaSlicer version")
    version = banner[0].rstrip(":")
    out = job_dir / "output"
    out.mkdir(exist_ok=True)
    command = [
        str(ORCA),
        "--datadir",
        str(job_dir / "orcasettings"),
        "--load-settings",
        str(settings["machine"]) + ";" + str(settings["process"]),
        "--load-filaments",
        str(settings["filament"]),
        "--skip-modified-gcodes",
        "--arrange",
        "1",
        "--allow-rotations=0",
        "--align-to-y-axis=0",
        "--orient",
        "0",
        "--ensure-on-bed",
        "--slice",
        "1",
        "--debug",
        "2",
        "--logfile",
        str(job_dir / "orca-debug.log"),
        "--outputdir",
        str(out),
    ]
    if statistics:
        command.append("--export-statistics")
    command.append(str(source))
    import time

    started = time.monotonic()
    with (job_dir / "orca.log").open("wb") as log:
        result = subprocess.run(
            command, stdout=log, stderr=subprocess.STDOUT, timeout=timeout, check=False
        )
    debug = job_dir / "orca-debug.log"
    warnings = []
    critical = []
    if debug.exists():
        for line in debug.read_text(errors="replace").splitlines():
            if "found NON_CRITICAL slicing warnings:" in line:
                warnings.append(
                    line.split("found NON_CRITICAL slicing warnings:", 1)[1].strip()[
                        :240
                    ]
                )
            elif "found slicing warnings:" in line:
                message = line.split("found slicing warnings:", 1)[1].strip()[:240]
                warnings.append(message)
                critical.append(message)
    if result.returncode:
        raise ValueError(
            "Orca slicing failed (exit "
            + str(result.returncode)
            + ")"
            + (
                ": " + "; ".join((critical or warnings)[:4])
                if warnings
                else "; check the Orca model and presets"
            )
        )
    files = list(out.rglob("*.gcode"))
    if len(files) != 1 or files[0].stat().st_size < 100:
        raise ValueError("Orca did not produce exactly one nonempty G-code file")
    with files[0].open(errors="replace") as stream:
        if not any(re.match(r"^G[01]\s+.*\bE[-+\d.]", line) for line in stream):
            raise ValueError("Orca output contains no extrusion moves")
    stats_files = list(out.glob("*.statistics.json"))
    stats = (
        json.loads(stats_files[0].read_text()).get("summary", {}) if stats_files else {}
    )
    volume = (
        sum(
            float(f.get("support", {}).get("volume", 0))
            for f in stats.get("filaments", [])
        )
        if stats.get("filaments")
        else None
    )
    return files[0], {
        "profiles": {
            k: {"name": v["name"], "chain": v["chain"]} for k, v in presets.items()
        },
        "profile_sha256": fingerprint(presets),
        "orca_version": version,
        "slice_seconds": round(time.monotonic() - started, 3),
        "estimates": estimates(files[0]),
        "warnings": warnings[:4],
        "orca_support_mm3": volume,
    }


def slice_file(source, job_dir, timeout=900):
    validate_project(source)
    standard, first = slice_with_profile(
        source, job_dir / "standard", "Print Bay Standard", timeout
    )
    selected, details = standard, first
    retry = any(
        re.search(r"floating|support|overhang", w, re.IGNORECASE)
        for w in first["warnings"]
    )
    if retry:
        selected, details = slice_with_profile(
            source, job_dir / "autosupport", "Print Bay AutoSupport", timeout
        )
        shutil.copyfile(standard, job_dir / "standard-review.gcode")
    standard_hash = first["profile_sha256"]
    auto_hash = fingerprint(resolve(process_profile="Print Bay AutoSupport"))
    counts = inspect(selected)["extrusion_moves"]
    path_support = counts.get("support", 0) + counts.get("support_interface", 0) > 0
    volume = details.pop("orca_support_mm3", None)
    generated = path_support and volume is not None and volume > 0
    if volume is None:
        details["warnings"].append(
            "Orca support statistics are unavailable; review the toolpaths."
        )
    if volume is not None and path_support != (volume > 0):
        details["warnings"].append(
            "Orca support statistics disagree with G-code extrusion annotations."
        )
    if retry and not generated:
        details["warnings"].append(
            "AutoSupport produced no support paths; inspect the original floating regions "
            "before printing."
        )
    elif retry:
        details["warnings"].append(
            "Support paths were generated; inspect their coverage before printing."
        )
    # Keep the operator action even if Orca emitted several diagnostics.
    if len(details["warnings"]) > 4:
        details["warnings"] = details["warnings"][:3] + details["warnings"][-1:]
    details["support"] = {
        "version": "1",
        "selected": "Print Bay AutoSupport" if retry else "Print Bay Standard",
        "generated": generated,
        "path_counts": counts,
        "orca_support_mm3": volume,
        "verification": "support_paths_review_required"
        if retry and generated
        else "no_support_paths_review_required"
        if retry
        else "not_requested",
        "standard_hash": standard_hash,
        "autosupport_hash": auto_hash,
        "original_warnings": first["warnings"],
        "standard_estimates": first["estimates"],
    }
    return selected, details


def applied_support_settings(path, precision=False):
    """Read the settings Orca embedded in the executable, not the preset label."""
    settings = {}
    with path.open(errors="replace") as stream:
        for line in stream:
            match = re.match(r";\s*([a-z_]+)\s*=\s*(.*)", line)
            if match and match[1] in SUPPORT_KEYS + (
                PRECISION_KEYS if precision else ()
            ):
                settings[match[1]] = match[2].strip()[:80]
    return settings


def slice_alternatives(
    source, directory, timeout=900, names=None, family="standard", layer_height="0.12"
):
    """Bounded independent attempts. A failed baseline cannot hide a viable support slice."""
    results = []
    if family not in ("standard", "precision-labels"):
        raise ValueError("Unknown slicing family")
    if layer_height not in ("0.12", "0.08"):
        raise ValueError("Unsupported precision layer height")
    precision = family == "precision-labels"
    for label, profile in PRECISION_VARIANTS if precision else VARIANTS:
        if names is not None and label not in names:
            continue
        folder = directory / label
        try:
            overrides = {"layer_height": layer_height} if precision else None
            output, details = (
                slice_with_profile(
                    source, folder, profile, timeout, overrides=overrides
                )
                if precision
                else (slice_with_profile(source, folder, profile, timeout))
            )
            settings = applied_support_settings(output, precision=precision)
            if precision:
                required_precision = {
                    "layer_height": layer_height,
                    "wall_generator": "arachne",
                    "outer_wall_line_width": "0.38",
                    "outer_wall_speed": "20",
                    "min_feature_size": "10%",
                    "min_bead_width": "55%",
                }
                for key, expected_value in required_precision.items():
                    actual = settings.get(key)
                    try:
                        matches = float(actual) == float(expected_value)
                    except (TypeError, ValueError):
                        matches = actual == expected_value
                    if not matches:
                        raise ValueError("Orca did not apply precision setting: " + key)
                if settings.get("nozzle_diameter") != "0.4":
                    raise ValueError("Orca did not confirm the 0.4 mm nozzle")
            expected = "0" if label == "standard" else "1"
            if settings.get("enable_support") != expected or (
                label != "standard"
                and settings.get("support_on_build_plate_only") != "0"
            ):
                raise ValueError("Orca did not apply the requested support settings")
            if label != "standard":
                expected_settings = resolve(process_profile=profile)["process"][
                    "settings"
                ]
                required = (
                    "support_type",
                    "support_style",
                    "support_threshold_angle",
                    "support_critical_regions_only",
                    "support_remove_small_overhang",
                    "support_top_z_distance",
                    "support_bottom_z_distance",
                    "support_object_xy_distance",
                    "support_interface_top_layers",
                    "support_interface_bottom_layers",
                )
                for key in required:
                    actual, requested = settings.get(key), expected_settings.get(key)
                    if actual is None or requested is None:
                        raise ValueError("Missing applied support setting: " + key)
                    try:
                        matches = float(actual) == float(requested)
                    except ValueError:
                        matches = actual == requested
                    if not matches:
                        raise ValueError("Orca did not apply support setting: " + key)
            report = inspect_support(
                output,
                float(settings.get("support_top_z_distance", 0.2)),
                float(settings.get("support_bottom_z_distance", 0.2)),
            )
            (folder / "support-report.json").write_text(json.dumps(report, indent=2))
            warnings = list(details["warnings"])
            contact = inspect_contacts(source, output) if precision else None
            surface = front_relief(source) if precision else None
            if precision:
                warnings.insert(
                    0,
                    "Precision label strokes and support contact require visual review; "
                    "inspect layer paths before printing.",
                )
                if surface["status"] == "forward_relief_candidate":
                    warnings.insert(
                        0,
                        "Source has possible forward relief on its negative-X face; "
                        "verify the intended recessed lettering against CAD.",
                    )
                if label != "standard" and (
                    contact.get("status") != "projection_only"
                    or not contact.get("near_support")
                ):
                    warnings.insert(
                        0,
                        "No support proximity to sampled target faces was verified; "
                        "inspect the inter-label gap before printing.",
                    )
            if label != "standard":
                warnings.append(
                    "Inspect support contact and removal in the layer preview."
                    if report["layer_count"]
                    else "No support extrusion detected; inspect unsupported regions."
                )
            details["warnings"] = list(dict.fromkeys(warnings))[:4]
            details["qualification"] = {
                "version": "2",
                "candidate": label,
                "settings": settings,
                "layers": report["layer_count"],
                "interface_layers": report["interface_layer_count"],
                "min_z": report["min_z"],
                "max_z": report["max_z"],
                "volume_mm3": report["volume_mm3"],
                "coverage": report["coverage"],
                "model_origin_candidates": sum(
                    r["origin"] == "model_surface_candidate" for r in report["layers"]
                ),
                "underside_candidates": sum(
                    bool(r["model_above_projection_mm2"]) for r in report["layers"]
                ),
            }
            if precision:
                details["qualification"]["precision"] = {
                    "family": "precision-labels",
                    "version": PROCESS_VERSION,
                    "lettering": "review_required",
                    "contact": contact,
                    "surface": surface,
                }
            results.append(
                {"name": label, "state": "sliced", "path": output, "details": details}
            )
        except ValueError as error:
            results.append(
                {"name": label, "state": "failed", "error": str(error)[:240]}
            )
    return results
