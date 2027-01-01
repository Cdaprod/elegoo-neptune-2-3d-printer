#!/usr/bin/env python3
"""Isolated support experiment. Never modifies presets, the queue or the printer."""

import argparse
import hashlib
import itertools
import json
import math
import re
import struct
import subprocess
from collections import Counter, defaultdict
from pathlib import Path

from slicer import slice_with_profile
from toolpath import COMMAND, PARAM, feature

GRID = 0.1
MODEL = {"walls", "infill", "solid", "bridge", "overhang"}
SUPPORT = {"support", "support_interface"}
MAX_MOVES = 350_000


def mesh_triangles(path):
    if path.stat().st_size > 100_000_000:
        raise ValueError("STL size limit exceeded")
    data = path.read_bytes()
    if len(data) >= 84 and len(data) == 84 + 50 * struct.unpack_from("<I", data, 80)[0]:
        n = struct.unpack_from("<I", data, 80)[0]
        if n > 500_000:
            raise ValueError("STL triangle limit exceeded")
        return [
            tuple(tuple(v[i : i + 3]) for i in (3, 6, 9))
            for v in struct.iter_unpack("<12fH", data[84:])
        ]
    if len(data) > 100_000_000:
        raise ValueError("STL size limit exceeded")
    vertices = [
        tuple(map(float, m))
        for m in re.findall(rb"\bvertex\s+([-+.\deE]+)\s+([-+.\deE]+)\s+([-+.\deE]+)", data)
    ]
    if len(vertices) % 3 or len(vertices) > 1_500_000:
        raise ValueError("Invalid or oversized ASCII STL")
    return [tuple(vertices[i : i + 3]) for i in range(0, len(vertices), 3)]


def section(triangles, z, include_centers=False):
    edges = []
    for tri in triangles:
        points = []
        for a, b in zip(tri, tri[1:] + tri[:1], strict=False):
            if (a[2] <= z < b[2]) or (b[2] <= z < a[2]):
                t = (z - a[2]) / (b[2] - a[2])
                points.append(tuple(round(a[i] + t * (b[i] - a[i]), 4) for i in (0, 1)))
        if len(points) == 2 and points[0] != points[1]:
            edges.append(points)
    adjacency = defaultdict(list)
    for i, (a, b) in enumerate(edges):
        adjacency[a].append(i)
        adjacency[b].append(i)
    used, loops, open_chains = set(), [], 0
    for i, (a, b) in enumerate(edges):
        if i in used:
            continue
        used.add(i)
        chain, at = [a, b], b
        while at != a:
            nxt = [j for j in adjacency[at] if j not in used]
            if len(nxt) != 1:
                break
            j = nxt[0]
            used.add(j)
            c, d = edges[j]
            at = d if at == c else c
            chain.append(at)
        if at == a and len(chain) >= 4:
            loops.append(chain)
        else:
            open_chains += 1
    areas = [
        abs(sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(c, c[1:], strict=False))) / 2
        for c in loops
    ]
    result = {
        "z": round(z, 4),
        "closed_contours": len(loops),
        "open_chains": open_chains,
        "contour_areas_mm2": [round(a, 4) for a in sorted(areas, reverse=True)],
    }
    if include_centers:
        centers = []
        for loop in loops:
            cross = [a[0] * b[1] - b[0] * a[1] for a, b in zip(loop, loop[1:], strict=False)]
            denominator = 3 * sum(cross)
            if abs(denominator) > 1e-8:
                centers.append(
                    [
                        sum(
                            (a[k] + b[k]) * c
                            for a, b, c in zip(loop, loop[1:], cross, strict=False)
                        )
                        / denominator
                        for k in (0, 1)
                    ]
                )
        result["centers"] = centers
        result["contours"] = loops
    return result


def source_sections(source):
    triangles = mesh_triangles(source)
    if not triangles:
        raise ValueError("Empty STL")
    low = min(p[2] for t in triangles for p in t)
    high = max(p[2] for t in triangles for p in t)
    step = max(0.025, (high - low) / 400)
    sections = [
        section(triangles, low + (i + 0.5) * step) for i in range(math.ceil((high - low) / step))
    ]
    empty = []
    start = None
    for s in sections + [{"z": high + step / 2, "closed_contours": 1}]:
        if not s["closed_contours"] and start is None:
            start = s["z"] - step / 2
        elif s["closed_contours"] and start is not None:
            empty.append([round(start, 4), round(s["z"] - step / 2, 4)])
            start = None
    # Probe the middle of each sustained multi-contour interval. Contours may
    # include holes; these are inspection targets, not automatically identified bridges.
    runs, current = [], []
    for s in sections:
        if s["closed_contours"] > 1:
            current.append(s["z"])
        elif current:
            runs.append(current)
            current = []
    if current:
        runs.append(current)
    probes = [
        section(triangles, run[i], include_centers=True)
        for run in runs
        if len(run) >= 2
        for i in sorted({len(run) // 4, 3 * len(run) // 4})
    ]
    bounds = [
        [min(p[k] for t in triangles for p in t), max(p[k] for t in triangles for p in t)]
        for k in (0, 1)
    ]
    intervals = [[round(run[0] - step / 2, 4), round(run[-1] + step / 2, 4)] for run in runs]
    return {
        "step_mm": step,
        "empty_z_intervals_mm": empty,
        "sections": sections,
        "multi_contour_intervals_mm": intervals,
        "multi_contour_probes": probes,
        "xy_bounds": bounds,
        "note": "Unsigned areas exclude hole subtraction. Sections do not prove bridge strength.",
    }


def footprint(a, b, width):
    r = width / 2
    x0, y0 = a
    x1, y1 = b
    dx, dy = x1 - x0, y1 - y0
    length2 = dx * dx + dy * dy
    for ix in range(math.floor((min(x0, x1) - r) / GRID), math.ceil((max(x0, x1) + r) / GRID) + 1):
        for iy in range(
            math.floor((min(y0, y1) - r) / GRID), math.ceil((max(y0, y1) + r) / GRID) + 1
        ):
            x, y = (ix + 0.5) * GRID, (iy + 0.5) * GRID
            t = max(0, min(1, ((x - x0) * dx + (y - y0) * dy) / length2)) if length2 else 0
            if (x - x0 - t * dx) ** 2 + (y - y0 - t * dy) ** 2 <= r * r:
                yield ix, iy


def deposit_distance(x, y, segments):
    distance = math.inf
    for x0, y0, x1, y1, width, _ in segments:
        dx, dy = x1 - x0, y1 - y0
        t = max(0, min(1, ((x - x0) * dx + (y - y0) * dy) / (dx * dx + dy * dy))) if dx or dy else 0
        distance = min(distance, max(0, math.hypot(x - x0 - t * dx, y - y0 - t * dy) - width / 2))
    return distance


def polygon_samples(loop):
    # Sample each contour interior at 0.05 mm; holes need separate interpretation.
    step = 0.05
    lo = [min(p[k] for p in loop) for k in (0, 1)]
    hi = [max(p[k] for p in loop) for k in (0, 1)]
    nx, ny = (math.ceil((hi[k] - lo[k]) / step) for k in (0, 1))
    if nx * ny * len(loop) > 20_000_000:
        raise ValueError("Contour sample limit exceeded")
    points = []
    for ix in range(nx):
        for iy in range(ny):
            x, y = lo[0] + (ix + 0.5) * step, lo[1] + (iy + 0.5) * step
            inside = False
            for (ax, ay), (bx, by) in zip(loop, loop[1:], strict=False):
                if (ay > y) != (by > y) and x < (bx - ax) * (y - ay) / (by - ay) + ax:
                    inside = not inside
            if inside:
                points.append((x, y))
    return points


def toolpath_metrics(path, source_geometry):
    pos = dict.fromkeys("XYZE", 0.0)
    relative = erel = False
    kind, width, height = "other", 0.44, 0.2
    layers = defaultdict(lambda: {"model": set(), "support": set(), "interface": set()})
    counts = Counter()
    moves = 0
    probes = source_geometry["multi_contour_probes"]
    paths = defaultdict(list)
    bounds = [[math.inf, -math.inf], [math.inf, -math.inf]]
    with path.open(errors="replace") as stream:
        for line_no, line in enumerate(stream, 1):
            if line_no > 1_500_000:
                raise ValueError("G-code line limit exceeded")
            code, _, comment = line.partition(";")
            comment = comment.strip()
            if comment.upper().startswith(("TYPE:", "FEATURE:")):
                kind = feature(comment)
                width = 0.42 if kind in SUPPORT else 0.44
            if comment.upper().startswith("WIDTH:"):
                width = float(comment.split(":", 1)[1])
                if not 0 < width <= 5:
                    raise ValueError("Invalid extrusion width")
            if comment.upper().startswith("HEIGHT:"):
                height = float(comment.split(":", 1)[1])
            match = COMMAND.match(code)
            if not match:
                continue
            family, op = match[1].upper(), int(match[2])
            if family == "G" and op in (90, 91):
                relative = op == 91
                continue
            if family == "M" and op in (82, 83):
                erel = op == 83
                continue
            if family != "G" or op not in (0, 1, 2, 3, 92):
                continue
            args = {k.upper(): float(v) for k, v in PARAM.findall(code[match.end() :])}
            old = pos.copy()
            for axis, value in args.items():
                if op == 92:
                    pos[axis] = value
                elif erel if axis == "E" else relative:
                    pos[axis] += value
                else:
                    pos[axis] = value
            if op == 92 or kind not in MODEL | SUPPORT:
                continue
            de = args.get("E", 0) if erel else pos["E"] - old["E"]
            if de <= 1e-6 or math.hypot(pos["X"] - old["X"], pos["Y"] - old["Y"]) < 1e-5:
                continue
            if op in (2, 3):
                raise ValueError("Arc extrusion cannot be scored by the straight path proxy")
            moves += 1
            if moves > MAX_MOVES:
                raise ValueError("Toolpath move limit exceeded")
            z = round(pos["Z"], 4)
            if kind in MODEL:
                for k, axis in enumerate(("X", "Y")):
                    bounds[k][0] = min(bounds[k][0], old[axis] - width / 2, pos[axis] - width / 2)
                    bounds[k][1] = max(bounds[k][1], old[axis] + width / 2, pos[axis] + width / 2)
                if any(abs(z - p["z"]) <= 0.7 for p in probes):
                    paths[z].append((old["X"], old["Y"], pos["X"], pos["Y"], width, height))
            bucket = (
                "model"
                if kind in MODEL
                else ("interface" if kind == "support_interface" else "support")
            )
            layers[z][bucket].update(footprint((old["X"], old["Y"]), (pos["X"], pos["Y"]), width))
            counts[kind] += 1
    if not any(v["model"] for v in layers.values()):
        raise ValueError("No model extrusion footprints")
    zs = sorted(layers)
    missing, total, detail = 0, 0, []
    contact, near_contact = set(), set()
    contact_offsets = [
        (dx, dy) for dx in range(-5, 6) for dy in range(-5, 6) if dx * dx + dy * dy <= 20
    ]
    for i, z in enumerate(zs):
        if i == 0:
            continue
        below, support_below = set(), set()
        for prev in reversed(zs[:i]):
            dz = z - prev
            if dz > 0.65:
                break
            if dz <= 0.4:
                below.update(layers[prev]["model"])
            support_below.update(layers[prev]["support"])
            support_below.update(layers[prev]["interface"])
        below.update(support_below)
        # Expand by 0.2 mm to tolerate normal layer overlap. This is a proxy,
        # not a mechanical bridge or support-contact test.
        nearby = {
            (x + dx, y + dy)
            for x, y in below
            for dx in range(-2, 3)
            for dy in range(-2, 3)
            if dx * dx + dy * dy <= 4
        }
        model = layers[z]["model"]
        contact.update(model & support_below)
        if support_below:
            near_contact.update(
                (x, y)
                for x, y in model
                if (x, y) not in near_contact
                and any((x + dx, y + dy) in support_below for dx, dy in contact_offsets)
            )
        n = len(model - nearby)
        total += len(model)
        missing += n
        if n:
            detail.append({"z": z, "model_cells": len(model), "unbacked_cells": n})
    interface = set().union(*(v["interface"] for v in layers.values()))
    offset = [
        (bounds[k][0] + bounds[k][1] - sum(source_geometry["xy_bounds"][k])) / 2 for k in (0, 1)
    ]
    checks = []
    for probe in probes:
        matching = [
            s
            for z, segments in paths.items()
            for s in segments
            if z - s[5] - 0.001 <= probe["z"] <= z + 0.001
        ]
        model_z = [
            z
            for z, segments in paths.items()
            if any(z - s[5] - 0.001 <= probe["z"] <= z + 0.001 for s in segments)
        ]
        selected_z = min(model_z, key=lambda z: abs(z - probe["z"] - 0.1)) if model_z else None
        lower = max(
            (z for z in paths if selected_z is not None and 0 < selected_z - z <= 0.4), default=None
        )
        upper = min(
            (z for z in paths if selected_z is not None and 0 < z - selected_z <= 0.4), default=None
        )
        for (cx, cy), contour in zip(probe["centers"], probe["contours"], strict=False):
            x, y = cx + offset[0], cy + offset[1]
            distance = deposit_distance(x, y, matching)
            points = polygon_samples(contour)

            def covered(z, px, py):
                return (
                    z is not None
                    and deposit_distance(px + offset[0], py + offset[1], paths[z]) <= 0.05
                )

            coverage = {}
            masks = {}
            for label, z in (("layer", selected_z), ("below", lower), ("above", upper)):
                masks[label] = {i for i, (px, py) in enumerate(points) if covered(z, px, py)}
                coverage[label] = (
                    round(len(masks[label]) / len(points), 3) if points and z is not None else None
                )
            for label in ("below", "above"):
                coverage["overlap_" + label] = (
                    round(len(masks["layer"] & masks[label]) / len(points), 3)
                    if points
                    and selected_z is not None
                    and (lower if label == "below" else upper) is not None
                    else None
                )
            checks.append(
                {
                    "source_z": probe["z"],
                    "distance_to_model_deposit_mm": round(distance, 3)
                    if math.isfinite(distance)
                    else None,
                    "sample_coverage": coverage,
                }
            )
    misses = sum(
        c["distance_to_model_deposit_mm"] is None or c["distance_to_model_deposit_mm"] > 0.08
        for c in checks
    )
    return {
        "moves": dict(counts),
        "unbacked_model_cells": missing,
        "model_cells_above_first_layer": total,
        "unbacked_fraction": round(missing / total, 5) if total else None,
        "interface_projected_area_proxy_mm2": round(len(interface) * GRID * GRID, 3),
        "support_contact_overlap_proxy_mm2": round(len(contact) * GRID * GRID, 3),
        "support_contact_proximity_proxy_mm2": round(len(near_contact) * GRID * GRID, 3),
        "multi_contour_deposit_probes": checks,
        "probe_misses": misses,
        "alignment_note": "XY offset estimated from bounds; centroid tolerance 0.08 mm.",
        "layers_with_unbacked_proxy": detail,
        "note": (
            "Contact proxies use XY overlap or 0.45 mm proximity to support up to "
            "0.65 mm below, on a 0.1 mm grid. Neither establishes physical contact."
        ),
    }


def candidates():
    yield "baseline", "Print Bay Standard", {}
    yield "previous-tree", "Print Bay AutoSupport", {}
    for style, angle, plate, critical in itertools.product(
        ("normal", "tree"), (20, 25, 30), (0, 1), (0, 1)
    ):
        opts = {
            "enable_support": "1",
            "support_type": style + "(auto)",
            "support_style": "snug" if style == "normal" else "default",
            "support_threshold_angle": str(angle),
            "support_on_build_plate_only": str(plate),
            "support_critical_regions_only": str(critical),
            "support_remove_small_overhang": "1",
            "support_interface_top_layers": "2",
            "support_object_xy_distance": "0.35",
        }
        yield f"{style}-a{angle}-plate{plate}-critical{critical}", "Print Bay AutoSupport", opts
    for style, spacing, clearance in itertools.product(
        ("normal", "tree"), ("3.5", "5"), ("0.35", "0.45")
    ):
        opts = {
            "enable_support": "1",
            "support_type": style + "(auto)",
            "support_style": "snug" if style == "normal" else "default",
            "support_threshold_angle": "25",
            "support_on_build_plate_only": "0",
            "support_critical_regions_only": "1",
            "support_remove_small_overhang": "1",
            "support_interface_top_layers": "2",
            "support_base_pattern_spacing": spacing,
            "support_object_xy_distance": clearance,
        }
        yield f"{style}-a25-spacing{spacing}-xy{clearance}", "Print Bay AutoSupport", opts


def run(source, root, previews):
    root.mkdir(mode=0o700, parents=True, exist_ok=False)
    report = {
        "source_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
        "source_sections": source_sections(source),
        "candidates": [],
    }
    for name, profile, overrides in candidates():
        folder = root / name
        try:
            gcode, meta = slice_with_profile(source, folder, profile, 180, overrides=overrides)
            stats = json.loads(next(gcode.parent.glob("*.statistics.json")).read_text())["summary"]
            filaments = stats["filaments"]
            metrics = toolpath_metrics(gcode, report["source_sections"])
            applied = {}
            with gcode.open(errors="replace") as stream:
                for line in stream:
                    m = re.match(r"; ([a-z_]+) = (.*)", line)
                    if m and m[1] in overrides:
                        applied[m[1]] = m[2]
            result = {
                "name": name,
                "requested": overrides,
                "applied": applied,
                "warnings": meta["warnings"],
                "estimates": meta["estimates"],
                "model_mm3": round(sum(f.get("model", {}).get("volume", 0) for f in filaments), 3),
                "support_mm3": round(
                    sum(f.get("support", {}).get("volume", 0) for f in filaments), 3
                ),
                "profile_sha256": meta["profile_sha256"],
                "orca_version": meta["orca_version"],
                "slice_seconds": meta["slice_seconds"],
                "metrics": metrics,
                "state": "review_required",
            }
            if any(applied.get(k) != v for k, v in overrides.items()):
                result["state"] = "settings_mismatch"
            if previews:
                try:
                    from mks_wifi_bridge.gcode_fabrication import FabricationPreviewService

                    png = FabricationPreviewService(root, None).raster_preview(
                        gcode.relative_to(root).as_posix()
                    )
                    (folder / "preview.png").write_bytes(png)
                except (ImportError, ValueError, OSError) as error:
                    result["preview_error"] = str(error)[:200]
        except (ValueError, OSError, subprocess.TimeoutExpired, StopIteration) as error:
            result = {
                "name": name,
                "requested": overrides,
                "state": "failed",
                "error": str(error)[:300],
            }
        report["candidates"].append(result)
        (root / "report.json").write_text(json.dumps(report, indent=2))
        print(name, result["state"], flush=True)
    rank(report)
    (root / "report.json").write_text(json.dumps(report, indent=2))


def rank(report):
    eligible = [
        r
        for r in report["candidates"]
        if r["state"] == "review_required"
        and r["name"] not in ("baseline", "previous-tree")
        and r["support_mm3"] > 0
    ]

    # Ranking is for inspection only. No candidate is automatically print qualified.
    def continuity(result):
        values = [
            p["sample_coverage"][key]
            for p in result["metrics"]["multi_contour_deposit_probes"]
            for key in ("overlap_below", "overlap_above")
            if p["sample_coverage"][key] is not None
        ]
        return min(values, default=0)

    eligible.sort(
        key=lambda r: (
            r["metrics"]["probe_misses"],
            -continuity(r),
            r["metrics"]["unbacked_fraction"],
            r["support_mm3"],
            r["metrics"]["support_contact_proximity_proxy_mm2"],
        )
    )
    report["inspection_rank"] = [r["name"] for r in eligible]
    report["selected"] = None
    report["selection_blocker"] = (
        "Support contact, bridge strength and removability require review. "
        "Candidates with zero support volume are excluded from the support inspection rank."
    )
    report["ranking_note"] = (
        "Contour probes, proxy continuity, support volume, then support overlap; "
        "removal ease requires human review."
    )


def resume(source, root):
    report = json.loads((root / "report.json").read_text())
    if hashlib.sha256(source.read_bytes()).hexdigest() != report["source_sha256"]:
        raise ValueError("Source hash differs from the existing sweep")
    report["source_sections"] = source_sections(source)
    for result in report["candidates"]:
        if result["state"] != "review_required":
            continue
        files = list((root / result["name"] / "output").glob("*.gcode"))
        if len(files) != 1:
            raise ValueError("Missing or ambiguous output for " + result["name"])
        result["metrics"] = toolpath_metrics(files[0], report["source_sections"])
    rank(report)
    (root / "report.json").write_text(json.dumps(report, indent=2))


def comparison(root):
    """Create a private contact sheet from existing color coded previews."""
    from PIL import Image, ImageDraw, ImageFont

    names = (
        "baseline",
        "previous-tree",
        "normal-a25-plate0-critical1",
        "normal-a25-spacing3.5-xy0.45",
    )
    available = [n for n in names if (root / n / "preview.png").is_file()]
    if not available:
        return
    canvas = Image.new("RGB", (1024, 850), "#0b1927")
    draw = ImageDraw.Draw(canvas)
    try:
        font = ImageFont.truetype("/System/Library/Fonts/Helvetica.ttc", 15)
    except OSError:
        font = ImageFont.load_default()
    for i, name in enumerate(available):
        x, y = (i % 2) * 512, (i // 2) * 390
        with Image.open(root / name / "preview.png") as image:
            canvas.paste(image.convert("RGB").resize((512, 350)), (x, y + 25))
        draw.text((x + 12, y + 6), name, fill="white", font=font)
    colors = (
        ("Walls", "#9db5c6"),
        ("Infill", "#618eac"),
        ("Solid", "#cbd9e2"),
        ("Bridges", "#f28a60"),
        ("Support", "#dfb57e"),
        ("Interface", "#e8ce67"),
        ("Overhang", "#ab91df"),
    )
    for i, (label, color) in enumerate(colors):
        draw.text((12 + i * 143, 812), label, fill=color, font=font)
    canvas.save(root / "comparison.png")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("--output", type=Path, required=True, help="New private directory")
    parser.add_argument(
        "--previews",
        action="store_true",
        help="Render color-coded previews using Observatory dependencies",
    )
    parser.add_argument(
        "--resume", action="store_true", help="Recalculate metrics without slicing again"
    )
    args = parser.parse_args()
    if args.resume:
        resume(args.source, args.output)
    else:
        run(args.source, args.output, args.previews)
    if args.previews:
        comparison(args.output)
