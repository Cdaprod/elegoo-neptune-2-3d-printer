"""Bounded inspection of planned Orca extrusion, not physical support verification."""

import math
import re
from bisect import bisect_left, bisect_right
from collections import defaultdict
from pathlib import Path

COMMAND = re.compile(r"^\s*(?:N\d+\s*)?([GMT])(\d+)", re.I)
WORDS = re.compile(r"([XYZE])\s*([-+]?(?:\d+(?:\.\d*)?|\.\d+))", re.I)
GRID = 0.25
MAX_SAMPLES = 2_000_000


def category(tag):
    tag = tag.lower()
    if "support" in tag:
        if "brim" in tag:
            return "support_brim"
        if "interface" in tag:
            return "support_interface"
        if "base" in tag:
            return "support_base"
        return "support_body"
    if "bridge" in tag:
        return "bridge"
    if "brim" in tag or "skirt" in tag or "custom" in tag:
        return "other"
    if any(word in tag for word in ("wall", "infill", "solid", "overhang", "surface")):
        return "model"
    return "other"


def inspect_support(path: Path, top_gap=None, bottom_gap=None):
    """Read positive XY extrusion. XY contact projections use a coarse grid.

    A projected overlap is a candidate for review, not proof of adhesion,
    connected support, removability, or a particular label's underside.
    """
    if path.stat().st_size > 50 * 1024**2:
        raise ValueError("G-code exceeds support inspection limit")
    diameter = None
    with path.open(errors="replace") as stream:
        for line in stream:
            match = re.match(r";\s*filament_diameter\s*=\s*([\d.]+)", line)
            if match:
                diameter = float(match[1])
            gap = re.match(r";\s*support_(top|bottom)_z_distance\s*=\s*([\d.]+)", line)
            if gap:
                value = float(gap[2])
                if not 0 <= value <= 20:
                    raise ValueError("Invalid support clearance")
                if gap[1] == "top" and top_gap is None:
                    top_gap = value
                if gap[1] == "bottom" and bottom_gap is None:
                    bottom_gap = value
    top_gap = 0.2 if top_gap is None else top_gap
    bottom_gap = 0.2 if bottom_gap is None else bottom_gap
    if diameter is not None and not 0.5 <= diameter <= 4:
        diameter = None
    area = math.pi * (diameter / 2) ** 2 if diameter else None
    pos = dict.fromkeys("XYZE", 0.0)
    relative = extruder_relative = False
    kind, height = "other", 0.2
    layers = defaultdict(lambda: {"volumes": defaultdict(float), "cells": set(), "height": 0.2})
    model = defaultdict(set)
    model_heights = {}
    samples = 0
    coverage_available = True
    with path.open(errors="replace") as stream:
        for line in stream:
            code, _, comment = line.partition(";")
            tag = re.match(r"\s*(?:TYPE|FEATURE):\s*(.*)", comment, re.I)
            if tag:
                kind = category(tag[1])
            h = re.match(r"\s*HEIGHT:\s*([\d.]+)", comment, re.I)
            if h:
                height = float(h[1])
                if not 0 < height <= 2:
                    raise ValueError("Invalid extrusion height")
            match = COMMAND.match(code)
            if not match:
                continue
            family, op = match[1].upper(), int(match[2])
            if family == "G" and op in (90, 91):
                relative = op == 91
                continue
            if family == "M" and op in (82, 83):
                extruder_relative = op == 83
                continue
            if family != "G" or op not in (0, 1, 92):
                continue
            args = {k.upper(): float(v) for k, v in WORDS.findall(code[match.end() :])}
            if any(not math.isfinite(v) or abs(v) > 100000 for v in args.values()):
                raise ValueError("Invalid G-code coordinate")
            old = pos.copy()
            for axis, value in args.items():
                if op == 92:
                    pos[axis] = value
                elif extruder_relative if axis == "E" else relative:
                    pos[axis] += value
                else:
                    pos[axis] = value
            if op == 92:
                continue
            de = args.get("E", 0) if extruder_relative else pos["E"] - old["E"]
            length = math.hypot(pos["X"] - old["X"], pos["Y"] - old["Y"])
            if de <= 1e-6 or length <= 1e-5:
                continue
            z = round(pos["Z"], 3)
            is_support = kind.startswith("support_")
            if is_support:
                layer = layers[z]
                layer["height"] = height
                layer["volumes"][kind] += de * area if area else 0
                cells = layer["cells"]
            elif kind in ("model", "bridge"):
                cells = model[z]
                model_heights[z] = height
            else:
                continue
            if len(layers) > 10000 or len(model) > 10000:
                raise ValueError("G-code exceeds support layer inspection limit")
            steps = max(1, math.ceil(length / GRID))
            samples += steps + 1
            if samples > MAX_SAMPLES:
                coverage_available = False
                continue
            for i in range(steps + 1):
                t = i / steps
                cells.add(
                    (
                        math.floor((old["X"] + t * (pos["X"] - old["X"])) / GRID),
                        math.floor((old["Y"] + t * (pos["Y"] - old["Y"])) / GRID),
                    )
                )

    def overlap(a, b):
        return sum(
            any((x + dx, y + dy) in b for dx, dy in ((0, 0), (1, 0), (-1, 0), (0, 1), (0, -1)))
            for x, y in a
        )

    model_z = sorted(model)
    support_z = sorted(layers)
    rows = []
    for z, layer in sorted(layers.items()):
        cells, h = layer["cells"], layer["height"]
        below = set()
        above = set()
        prior_support = set()
        if coverage_available:
            start = bisect_left(model_z, z - h - bottom_gap - 0.06)
            end = bisect_right(model_z, z + top_gap + 2)
            for mz in model_z[start:end]:
                footprint = model[mz]
                if 0 <= z - h - mz <= bottom_gap + 0.06:
                    below.update(footprint)
                gap = mz - model_heights[mz] - z
                if -0.01 <= gap <= top_gap + 0.06:
                    above.update(footprint)
            start = bisect_left(support_z, z - h - 0.06)
            end = bisect_left(support_z, z)
            for pz in support_z[start:end]:
                prior = layers[pz]
                if 0 < z - pz <= h + 0.06:
                    prior_support.update(prior["cells"])
        lower = overlap(cells, below) if coverage_available else None
        upper = overlap(cells, above) if coverage_available else None
        prior = overlap(cells, prior_support) if coverage_available else None
        origin = (
            "bed"
            if z <= h + 0.06
            else "model_surface_candidate"
            if lower and not prior
            else "continuation_or_unknown"
        )
        rows.append(
            {
                "z": z,
                "volume_mm3": round(sum(layer["volumes"].values()), 4) if area else None,
                "features_mm3": {k: round(v, 4) for k, v in layer["volumes"].items()}
                if area
                else {},
                "origin": origin if coverage_available else "unverified",
                "model_below_projection_mm2": round(lower * GRID**2, 3)
                if lower is not None
                else None,
                "model_above_projection_mm2": round(upper * GRID**2, 3)
                if upper is not None
                else None,
            }
        )
    return {
        "layer_count": len(rows),
        "interface_layer_count": sum("support_interface" in r["features_mm3"] for r in rows),
        "min_z": rows[0]["z"] if rows else None,
        "max_z": rows[-1]["z"] if rows else None,
        "volume_mm3": round(sum(r["volume_mm3"] for r in rows), 4) if area else None,
        "coverage": "projected_review_required"
        if coverage_available
        else "sample_limit_unverified",
        "layers": rows,
        "note": "Volumes use positive XY extrusion and declared filament diameter. XY projections "
        "are coarse candidates, not proof of contact, connectivity or removability. "
        "Unlabelled support brim and body cannot be distinguished.",
    }
