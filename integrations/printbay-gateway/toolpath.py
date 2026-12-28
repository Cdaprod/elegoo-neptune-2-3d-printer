"""Bounded inspection of Orca feature annotations and actual XY extrusion moves."""

import math
import re
from collections import Counter

COMMAND = re.compile(r"^\s*(?:N\d+\s*)?([GMT])\s*(\d+)", re.I)
PARAM = re.compile(r"([XYZE])\s*([-+]?(?:\d+(?:\.\d*)?|\.\d+))", re.I)
FEATURES = (
    "walls",
    "infill",
    "support",
    "solid",
    "bridge",
    "support_interface",
    "overhang",
)


def feature(tag):
    tag = tag.upper()
    if "SUPPORT" in tag:
        return "support_interface" if "INTERFACE" in tag else "support"
    if "BRIDGE" in tag:
        return "bridge"
    if "OVERHANG" in tag:
        return "overhang"
    if any(v in tag for v in ("TOP", "BOTTOM", "SOLID", "SKIN")):
        return "solid"
    if any(v in tag for v in ("INFILL", "GAP FILL")):
        return "infill"
    if any(v in tag for v in ("WALL", "PERIMETER")):
        return "walls"
    return "other"


def inspect(path, continuity=False):
    counts, layers = Counter(), {}
    pos = dict.fromkeys("XYZE", 0.0)
    relative, extruder_relative, kind = False, False, "other"
    samples = 0
    with path.open(errors="replace") as source:
        for number, line in enumerate(source, 1):
            if number > 1_500_000:
                raise ValueError("Toolpath inspection line limit exceeded")
            code, _, comment = line.partition(";")
            if comment.strip().upper().startswith(("TYPE:", "FEATURE:")):
                kind = feature(comment)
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
            if family != "G" or op not in (0, 1, 2, 3, 92):
                continue
            args = {k.upper(): float(v) for k, v in PARAM.findall(code[match.end() :])}
            if any(not math.isfinite(v) or abs(v) > 10000 for v in args.values()):
                raise ValueError("Invalid toolpath coordinate")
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
            if de <= 0.000001 or length <= 0.00001:
                continue
            counts[kind] += 1
            if not continuity:
                continue
            z = round(pos["Z"], 3)
            if z not in layers:
                if len(layers) >= 10000:
                    raise ValueError("Toolpath layer limit exceeded")
                layers[z] = {"counts": Counter(), "cells": set(), "midpoints": []}
            layer = layers[z]
            layer["counts"][kind] += 1
            steps = max(1, math.ceil(length / 0.4))
            samples += steps
            if samples > 2_000_000:
                raise ValueError("Toolpath continuity sample limit exceeded")
            for i in range(steps + 1):
                t = i / steps
                x = old["X"] + (pos["X"] - old["X"]) * t
                y = old["Y"] + (pos["Y"] - old["Y"]) * t
                layer["cells"].add((math.floor(x / 0.75), math.floor(y / 0.75)))
                layer["midpoints"].append((x, y, kind))
    report = []
    previous = None
    for z, layer in sorted(layers.items()):
        unsupported = Counter()
        if previous is not None:
            for x, y, kind in layer["midpoints"]:
                cx, cy = math.floor(x / 0.75), math.floor(y / 0.75)
                if not any(
                    (cx + dx, cy + dy) in previous for dx in (-1, 0, 1) for dy in (-1, 0, 1)
                ):
                    unsupported[kind] += 1
        report.append(
            {
                "z": z,
                "moves": dict(layer["counts"]),
                "samples_without_nearby_prior_layer": dict(unsupported),
            }
        )
        previous = layer["cells"]
    return {
        "extrusion_moves": dict(counts),
        "layers": report,
        "note": "Prior-layer proximity is a coarse diagnostic, not proof of support adequacy.",
    }
