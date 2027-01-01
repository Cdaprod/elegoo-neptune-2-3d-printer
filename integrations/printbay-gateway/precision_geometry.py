"""Bounded source-face proximity diagnostic for precision STL jobs.

This estimates proximity of planned beads to downward source faces. It does
not certify contact, connected supports, glyph readability or printability.
"""

import math
import random
import struct
from collections import defaultdict
from pathlib import Path

from toolpath import COMMAND, PARAM, feature

CELL = 0.2
Z_CELL = 0.05
RADIUS = 0.32


def source_faces(path):
    if path.suffix.lower() != ".stl" or path.stat().st_size > 50 * 1024**2:
        raise ValueError("Source surface inspection requires a bounded binary STL")
    with path.open("rb") as stream:
        header = stream.read(84)
        if len(header) != 84:
            raise ValueError("Invalid STL header")
        count = struct.unpack_from("<I", header, 80)[0]
        if count > 500_000 or path.stat().st_size != 84 + 50 * count:
            raise ValueError("Unsupported STL encoding or facet count")
        bounds = [[math.inf] * 3, [-math.inf] * 3]
        faces, weights = [], []
        for _ in range(count):
            values = struct.unpack("<12fH", stream.read(50))
            points = [values[3:6], values[6:9], values[9:12]]
            if any(not math.isfinite(v) or abs(v) > 10000 for p in points for v in p):
                raise ValueError("Invalid STL coordinate")
            for p in points:
                for axis in range(3):
                    bounds[0][axis] = min(bounds[0][axis], p[axis])
                    bounds[1][axis] = max(bounds[1][axis], p[axis])
            a, b, c = points
            u, v = [b[i] - a[i] for i in range(3)], [c[i] - a[i] for i in range(3)]
            cross = (
                u[1] * v[2] - u[2] * v[1],
                u[2] * v[0] - u[0] * v[2],
                u[0] * v[1] - u[1] * v[0],
            )
            area2 = math.sqrt(sum(x * x for x in cross))
            if (
                area2
                and cross[2] < -0.5 * area2
                and sum(p[2] for p in points) / 3 > 0.3
            ):
                faces.append(points)
                weights.append(area2)
    return bounds, faces, weights


def front_relief(path):
    """Find possible forward relief on the negative-X face, not a glyph classifier."""
    try:
        if path.suffix.lower() != ".stl" or path.stat().st_size > 50 * 1024**2:
            raise ValueError("Unsupported source")
        with path.open("rb") as stream:
            header = stream.read(84)
            count = struct.unpack_from("<I", header, 80)[0]
            if count > 500_000 or path.stat().st_size != 84 + count * 50:
                raise ValueError("Unsupported STL")
            planes = defaultdict(float)
            xmin = math.inf
            for _ in range(count):
                values = struct.unpack("<12fH", stream.read(50))
                a, b, c = values[3:6], values[6:9], values[9:12]
                if any(
                    not math.isfinite(v) or abs(v) > 10000 for p in (a, b, c) for v in p
                ):
                    raise ValueError("Invalid coordinate")
                xmin = min(xmin, a[0], b[0], c[0])
                u, v = [b[i] - a[i] for i in range(3)], [c[i] - a[i] for i in range(3)]
                cross = (
                    u[1] * v[2] - u[2] * v[1],
                    u[2] * v[0] - u[0] * v[2],
                    u[0] * v[1] - u[1] * v[0],
                )
                area2 = math.sqrt(sum(x * x for x in cross))
                if area2 and cross[0] < -0.98 * area2:
                    planes[round((a[0] + b[0] + c[0]) / 3, 2)] += area2 / 2
        nearby = [
            (x, area) for x, area in planes.items() if xmin - 0.01 <= x <= xmin + 0.6
        ]
        if not nearby:
            return {"status": "unavailable"}
        main, area = max(nearby, key=lambda p: p[1])
        forward = [x for x, a in nearby if main - x >= 0.05 and 0.01 <= a / area <= 0.4]
        if not forward:
            return {"status": "unclassified"}
        return {
            "status": "forward_relief_candidate",
            "offset_mm": round(main - min(forward), 2),
        }
    except (ValueError, OSError, struct.error, OverflowError):
        return {"status": "unavailable"}


def inspect_contacts(source: Path, gcode: Path):
    """Return deterministic projected proximity counts, or an explicit unavailable state."""
    try:
        bounds, faces, weights = source_faces(source)
        if not faces:
            return {"status": "no_downward_samples"}
        if gcode.stat().st_size > 50 * 1024**2:
            raise ValueError("G-code exceeds inspection limit")
        model, support, interface = set(), set(), set()
        low, high = [math.inf, math.inf], [-math.inf, -math.inf]
        pos = dict.fromkeys("XYZE", 0.0)
        relative = erel = False
        kind, width, samples = "other", 0.4, 0
        with gcode.open(errors="replace") as stream:
            for line_number, line in enumerate(stream):
                if line_number > 1_500_000:
                    raise ValueError("G-code line limit exceeded")
                code, _, comment = line.partition(";")
                comment = comment.strip()
                if comment.upper().startswith(("TYPE:", "FEATURE:")):
                    kind = feature(comment)
                if comment.startswith("WIDTH:"):
                    width = float(comment[6:])
                    if not 0 < width <= 2:
                        raise ValueError("Invalid extrusion width")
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
                if family != "G" or op not in (0, 1, 92):
                    continue
                args = {
                    k.upper(): float(v) for k, v in PARAM.findall(code[match.end() :])
                }
                if any(not math.isfinite(v) or abs(v) > 10000 for v in args.values()):
                    raise ValueError("Invalid G-code coordinate")
                old = pos.copy()
                for axis, value in args.items():
                    if op == 92:
                        pos[axis] = value
                    elif erel if axis == "E" else relative:
                        pos[axis] += value
                    else:
                        pos[axis] = value
                de = args.get("E", 0) if erel else pos["E"] - old["E"]
                if op == 92 or de <= 1e-6 or kind == "other":
                    continue
                length = math.hypot(pos["X"] - old["X"], pos["Y"] - old["Y"])
                if length <= 1e-5:
                    continue
                is_support = kind in ("support", "support_interface")
                if not is_support:
                    for i, axis in enumerate("XY"):
                        low[i] = min(
                            low[i], old[axis] - width / 2, pos[axis] - width / 2
                        )
                        high[i] = max(
                            high[i], old[axis] + width / 2, pos[axis] + width / 2
                        )
                grid = (
                    interface
                    if kind == "support_interface"
                    else support
                    if is_support
                    else model
                )
                steps = max(1, math.ceil(length / 0.1))
                samples += steps + 1
                if samples > 2_000_000:
                    raise ValueError("Contact sample limit exceeded")
                z = round(pos["Z"] / Z_CELL)
                for j in range(steps + 1):
                    x = old["X"] + (pos["X"] - old["X"]) * j / steps
                    y = old["Y"] + (pos["Y"] - old["Y"]) * j / steps
                    grid.add((math.floor(x / CELL), math.floor(y / CELL), z))
        if not model or any(
            abs((high[i] - low[i]) - (bounds[1][i] - bounds[0][i])) > 1
            for i in range(2)
        ):
            raise ValueError("Source and extrusion extents do not align")
        if abs(bounds[0][2]) > 0.1:
            raise ValueError("Source is not on the bed")
        shift = [(low[i] + high[i] - bounds[0][i] - bounds[1][i]) / 2 for i in range(2)]

        def near(grid, x, y, z, below_min, below_max):
            cx, cy = math.floor(x / CELL), math.floor(y / CELL)
            zlo = math.ceil((z - below_max) / Z_CELL)
            zhi = math.floor((z - below_min) / Z_CELL)
            for ix in range(cx - 2, cx + 3):
                for iy in range(cy - 2, cy + 3):
                    if (
                        math.hypot((ix + 0.5) * CELL - x, (iy + 0.5) * CELL - y)
                        > RADIUS
                    ):
                        continue
                    for iz in range(zlo, zhi + 1):
                        if (ix, iy, iz) in grid:
                            return True
            return False

        rng = random.Random(123)
        needed = supported = interfaces = 0
        for face in rng.choices(faces, weights=weights, k=5000):
            u, v = rng.random(), rng.random()
            if u + v > 1:
                u, v = 1 - u, 1 - v
            a, b, c = face
            x, y, z = [a[i] + u * (b[i] - a[i]) + v * (c[i] - a[i]) for i in range(3)]
            x, y = x + shift[0], y + shift[1]
            if near(model, x, y, z, 0.08, 0.30):
                continue
            needed += 1
            supported += near(support, x, y, z, 0.10, 0.50) or near(
                interface, x, y, z, 0.10, 0.50
            )
            interfaces += near(interface, x, y, z, 0.10, 0.50)
        return {
            "status": "projection_only",
            "samples": 5000,
            "target_samples": needed,
            "near_support": supported,
            "near_interface": interfaces,
        }
    except (ValueError, OSError, struct.error, OverflowError):
        return {"status": "unavailable"}
