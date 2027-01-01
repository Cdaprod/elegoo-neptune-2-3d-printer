"""Slice a synthetic overhang and a supplied STL; never contacts a printer."""

import argparse
import json
import re
import subprocess
import tempfile
from pathlib import Path

from slicer import slice_with_profile
from toolpath import inspect


def control_stl(path):
    # A connected pillar and cantilever, in millimetres. No external CAD tools.
    cells = {
        (x, y, z)
        for z in range(12)
        for y in range(6)
        for x in range(16 if z >= 10 else 6)
    }
    faces = [
        ((1, 0, 0), [(1, 0, 0), (1, 1, 0), (1, 1, 1), (1, 0, 1)]),
        ((-1, 0, 0), [(0, 0, 0), (0, 0, 1), (0, 1, 1), (0, 1, 0)]),
        ((0, 1, 0), [(0, 1, 0), (0, 1, 1), (1, 1, 1), (1, 1, 0)]),
        ((0, -1, 0), [(0, 0, 0), (1, 0, 0), (1, 0, 1), (0, 0, 1)]),
        ((0, 0, 1), [(0, 0, 1), (1, 0, 1), (1, 1, 1), (0, 1, 1)]),
        ((0, 0, -1), [(0, 0, 0), (0, 1, 0), (1, 1, 0), (1, 0, 0)]),
    ]
    with path.open("w") as out:
        out.write("solid cantilever\n")
        for x, y, z in sorted(cells):
            for (dx, dy, dz), corners in faces:
                if (x + dx, y + dy, z + dz) in cells:
                    continue
                points = [
                    (2 * (x + a), 2 * (y + b), 2 * (z + c)) for a, b, c in corners
                ]
                for indices in ((0, 1, 2), (0, 2, 3)):
                    out.write("facet normal 0 0 0\nouter loop\n")
                    for i in indices:
                        out.write("vertex {} {} {}\n".format(*points[i]))
                    out.write("endloop\nendfacet\n")
        out.write("endsolid cantilever\n")


def cavity_stl(path):
    """A roof over a floor: supports must start on the model inside the cavity."""
    cells = {
        (x, y, z)
        for x in range(14)
        for y in range(8)
        for z in range(7)
        if z in (0, 6) or x < 2
    }
    faces = [
        ((1, 0, 0), [(1, 0, 0), (1, 1, 0), (1, 1, 1), (1, 0, 1)]),
        ((-1, 0, 0), [(0, 0, 0), (0, 0, 1), (0, 1, 1), (0, 1, 0)]),
        ((0, 1, 0), [(0, 1, 0), (0, 1, 1), (1, 1, 1), (1, 1, 0)]),
        ((0, -1, 0), [(0, 0, 0), (1, 0, 0), (1, 0, 1), (0, 0, 1)]),
        ((0, 0, 1), [(0, 0, 1), (1, 0, 1), (1, 1, 1), (0, 1, 1)]),
        ((0, 0, -1), [(0, 0, 0), (0, 1, 0), (1, 1, 0), (1, 0, 0)]),
    ]
    with path.open("w") as out:
        out.write("solid cavity\n")
        for x, y, z in sorted(cells):
            for (dx, dy, dz), corners in faces:
                if (x + dx, y + dy, z + dz) in cells:
                    continue
                points = [(x + a, y + b, z + c) for a, b, c in corners]
                for triangle in ((0, 1, 2), (0, 2, 3)):
                    out.write("facet normal 0 0 0\nouter loop\n")
                    for i in triangle:
                        out.write("vertex {} {} {}\n".format(*points[i]))
                    out.write("endloop\nendfacet\n")
        out.write("endsolid cavity\n")


def qualify(source, root, walls=False):
    results = {}
    profiles = [
        "Print Bay Standard",
        "Print Bay AutoSupport",
        "Print Bay NormalSupport",
    ]
    if walls:
        profiles += [
            "Diagnostic Arachne",
            "Diagnostic ThinWall",
            "Diagnostic TreeSmallOverhang",
            "Diagnostic TreeClearance",
            "Diagnostic TreeThreshold",
            "Diagnostic ArachneMin",
        ]
    for profile in profiles:
        try:
            gcode, meta = slice_with_profile(
                source, root / profile.replace(" ", "-"), profile, 900, statistics=True
            )
        except (ValueError, OSError, TimeoutError, subprocess.TimeoutExpired) as error:
            results[profile] = {"error": str(error)[:400], "state": "failed"}
            continue
        report = inspect(gcode, continuity=True)
        stats = list(gcode.parent.glob("*.statistics.json"))
        if stats:
            raw = json.loads(stats[0].read_text())
            summary = raw.get("summary", {})
            report["orca_features"] = summary.get("features", {})
            report["orca_support_mm3"] = meta["orca_support_mm3"]
        relevant = {
            "enable_support",
            "support_type",
            "support_style",
            "support_threshold_angle",
            "support_object_xy_distance",
            "support_top_z_distance",
            "support_bottom_z_distance",
            "support_remove_small_overhang",
            "wall_generator",
            "detect_thin_wall",
            "min_feature_size",
        }
        with gcode.open(errors="replace") as stream:
            report["applied_settings"] = {
                m[1]: m[2]
                for line in stream
                for m in [re.match(r"; ([a-z_]+) = (.*)", line)]
                if m and m[1] in relevant
            }
        results[profile] = {
            "warnings": meta["warnings"],
            "estimates": meta["estimates"],
            "profile_sha256": meta["profile_sha256"],
            **report,
        }
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument(
        "--output", type=Path, help="New private directory for G-code and layer reports"
    )
    parser.add_argument(
        "--layers", action="store_true", help="Include layer details on stdout"
    )
    args = parser.parse_args()
    if args.output:
        args.output.mkdir(mode=0o700, parents=True, exist_ok=False)
        root = args.output
        run(root, args)
    else:
        with tempfile.TemporaryDirectory(prefix="printbay-support-") as tmp:
            run(Path(tmp), args)


def run(root, args):
    control = root / "cantilever.stl"
    control_stl(control)
    results = {
        "positive_control": qualify(control, root / "control"),
        "source": qualify(args.source, root / "source", walls=True),
    }
    if args.output:
        (root / "qualification.json").write_text(json.dumps(results, indent=2))
    if not args.layers:
        for group in results.values():
            for result in group.values():
                if "layers" not in result:
                    continue
                layers = result.pop("layers")
                result["layer_count"] = len(layers)
                result["layers_with_prior_gap_samples"] = sum(
                    bool(x["samples_without_nearby_prior_layer"]) for x in layers
                )
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
