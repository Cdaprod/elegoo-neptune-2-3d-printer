"""Run the installed Orca CLI with isolated settings and output directories."""

import json
import re
import shutil
import subprocess
from pathlib import Path
from zipfile import ZipFile

from profiles import PROCESS_VERSION, fingerprint, resolve, write_settings
from toolpath import inspect

ORCA = Path("/Applications/OrcaSlicer.app/Contents/MacOS/OrcaSlicer")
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
            for match in [re.match(r"Metadata/plate_(\d+)\.", entry.filename, re.I)]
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


def slice_with_profile(source, job_dir, profile, timeout, statistics=True, overrides=None):
    job_dir.mkdir(parents=True, exist_ok=True)
    presets = resolve(process_profile=profile)
    if overrides:
        # Only the isolated qualification command supplies overrides.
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
        result = subprocess.run(command, stdout=log, stderr=subprocess.STDOUT, timeout=timeout)
    debug = job_dir / "orca-debug.log"
    warnings = []
    critical = []
    if debug.exists():
        for line in debug.read_text(errors="replace").splitlines():
            if "found NON_CRITICAL slicing warnings:" in line:
                warnings.append(
                    line.split("found NON_CRITICAL slicing warnings:", 1)[1].strip()[:240]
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
    stats = json.loads(stats_files[0].read_text()).get("summary", {}) if stats_files else {}
    volume = (
        sum(float(f.get("support", {}).get("volume", 0)) for f in stats.get("filaments", []))
        if stats.get("filaments")
        else None
    )
    return files[0], {
        "profiles": {k: {"name": v["name"], "chain": v["chain"]} for k, v in presets.items()},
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
    retry = any(re.search(r"floating|support|overhang", w, re.I) for w in first["warnings"])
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
        details["warnings"].append("Orca support statistics are unavailable; review the toolpaths.")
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
        "version": PROCESS_VERSION,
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
