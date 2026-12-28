"""Run the installed Orca CLI with isolated settings and output directories."""

import re
import subprocess
from pathlib import Path
from zipfile import ZipFile

from profiles import fingerprint, resolve, write_settings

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


def slice_file(source, job_dir, timeout=900):
    validate_project(source)
    presets = resolve()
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
        "--ensure-on-bed",
        "--slice",
        "1",
        "--debug",
        "2",
        "--logfile",
        str(job_dir / "orca-debug.log"),
        "--outputdir",
        str(out),
        str(source),
    ]
    import time

    started = time.monotonic()
    with (job_dir / "orca.log").open("wb") as log:
        result = subprocess.run(command, stdout=log, stderr=subprocess.STDOUT, timeout=timeout)
    debug = job_dir / "orca-debug.log"
    warnings = []
    if debug.exists():
        for line in debug.read_text(errors="replace").splitlines():
            if "found NON_CRITICAL slicing warnings:" in line:
                warnings.append(
                    line.split("found NON_CRITICAL slicing warnings:", 1)[1].strip()[:240]
                )
    if result.returncode:
        raise ValueError(
            "Orca slicing failed (exit "
            + str(result.returncode)
            + ")"
            + (": " + "; ".join(warnings[:4]) if warnings else "; check the Orca model and presets")
        )
    files = list(out.rglob("*.gcode"))
    if len(files) != 1 or files[0].stat().st_size < 100:
        raise ValueError("Orca did not produce exactly one nonempty G-code file")
    return files[0], {
        "profiles": {k: {"name": v["name"], "chain": v["chain"]} for k, v in presets.items()},
        "profile_sha256": fingerprint(presets),
        "orca_version": version,
        "slice_seconds": round(time.monotonic() - started, 3),
        "estimates": estimates(files[0]),
        "warnings": warnings[:4],
    }
