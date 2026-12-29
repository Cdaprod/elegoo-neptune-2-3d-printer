"""Offline projected relief comparison. Requires numpy, trimesh and Pillow.

This diagnostic assumes an unrotated, globally translated plate and a negative-X
label face. It estimates bead footprints; it cannot certify glyphs or adhesion.
No printer or gateway endpoints are contacted.
"""

import argparse
import hashlib
import json
import math
import re
from pathlib import Path

import numpy as np
import trimesh
from PIL import Image, ImageDraw
from scipy.spatial import cKDTree
from toolpath import COMMAND, PARAM, feature


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def extrusions(path, support=False):
    if path.stat().st_size > 50 * 1024**2:
        raise ValueError("G-code exceeds inspection limit")
    pos = dict.fromkeys("XYZE", 0.0)
    relative = erel = False
    kind, width, height = "other", 0.4, 0.2
    rows = []
    with path.open(errors="replace") as stream:
        for i, line in enumerate(stream):
            if i > 1_500_000:
                raise ValueError("G-code line limit exceeded")
            code, _, comment = line.partition(";")
            comment = comment.strip()
            if comment.upper().startswith(("TYPE:", "FEATURE:")):
                kind = feature(comment)
            w = re.match(r"WIDTH:([\d.]+)", comment)
            h = re.match(r"HEIGHT:([\d.]+)", comment)
            if w:
                width = float(w[1])
            if h:
                height = float(h[1])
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
            args = {k.upper(): float(v) for k, v in PARAM.findall(code[match.end() :])}
            if any(not math.isfinite(v) or abs(v) > 10000 for v in args.values()):
                raise ValueError("Invalid G-code coordinate")
            old = pos.copy()
            for k, v in args.items():
                if op == 92:
                    pos[k] = v
                elif erel if k == "E" else relative:
                    pos[k] += v
                else:
                    pos[k] = v
            if op == 92:
                continue
            de = args.get("E", 0) if erel else pos["E"] - old["E"]
            kinds = (
                ("support", "support_interface")
                if support
                else ("walls", "infill", "solid", "bridge", "overhang")
            )
            if (
                de > 1e-6
                and kind in kinds
                and math.hypot(pos["X"] - old["X"], pos["Y"] - old["Y"]) > 1e-5
            ):
                if not 0 < width <= 2 or not 0 < height <= 2:
                    raise ValueError("Invalid bead dimensions")
                rows.append(
                    (old["X"], old["Y"], pos["X"], pos["Y"], pos["Z"], width, height)
                )
    if not rows and not support:
        raise ValueError("No model extrusion")
    return np.asarray(rows).reshape((-1, 7))


def contact_projection(mesh, model, support, tx, ty):
    """Sample downward faces against nearby planned beads; overlap is not adhesion."""
    from collections import defaultdict

    def index(rows):
        layers = defaultdict(list)
        count = 0
        for x0, y0, x1, y1, z, width, _ in rows:
            n = max(1, math.ceil(math.hypot(x1 - x0, y1 - y0) / 0.075))
            count += n + 1
            if count > 2_000_000:
                raise ValueError("Contact sampling limit exceeded")
            layers[round(z, 3)].extend(
                (x0 + (x1 - x0) * i / n, y0 + (y1 - y0) * i / n) for i in range(n + 1)
            )
        return {z: cKDTree(points) for z, points in layers.items()}

    def near(trees, xy, z, lower, upper):
        found = np.zeros(len(z), dtype=bool)
        for level, tree in trees.items():
            selected = np.flatnonzero((z - level >= lower) & (z - level <= upper))
            if len(selected):
                distance, _ = tree.query(xy[selected])
                found[selected] |= distance <= 0.32
        return found

    triangles, normals, areas = mesh.triangles, mesh.face_normals, mesh.area_faces
    eligible = np.flatnonzero(
        (normals[:, 2] < -0.5) & (triangles[:, :, 2].mean(axis=1) > 0.3)
    )
    if not len(eligible):
        return {"status": "no_downward_samples"}
    rng = np.random.default_rng(123)
    chosen = rng.choice(eligible, 20000, p=areas[eligible] / areas[eligible].sum())
    u, v = rng.random(20000), rng.random(20000)
    flip = u + v > 1
    u[flip], v[flip] = 1 - u[flip], 1 - v[flip]
    points = (
        triangles[chosen, 0]
        + u[:, None] * (triangles[chosen, 1] - triangles[chosen, 0])
        + v[:, None] * (triangles[chosen, 2] - triangles[chosen, 0])
    )
    xy = points[:, :2] + [tx, ty]
    z = points[:, 2]
    needs = ~near(index(model), xy, z, 0.08, 0.30)
    contacts = near(index(support), xy, z, 0.10, 0.50)
    return {
        "status": "projection_only",
        "downward_samples": len(z),
        "without_nearby_lower_model": int(needs.sum()),
        "near_support_at_target": int((needs & contacts).sum()),
        "limits": "0.32 mm XY proximity; support 0.10–0.50 mm below target; "
        "does not establish connection, contact or removability.",
    }


def compare(
    source, gcode, component=0, relief_depth=0.18, preview=None, skip_contact=False
):
    if source.stat().st_size > 50 * 1024**2:
        raise ValueError("STL exceeds inspection limit")
    mesh = trimesh.load_mesh(source, file_type="stl")
    parts = sorted(
        mesh.split(only_watertight=False),
        key=lambda p: (round(p.bounds[0, 1], 3), round(p.bounds[0, 0], 3)),
    )
    if not 0 <= component < len(parts) or not 0 < relief_depth <= 1:
        raise ValueError("Invalid component or relief depth")
    part = parts[component]
    from collections import Counter

    planes = Counter()
    for tri, normal, area in zip(part.triangles, part.face_normals, part.area_faces):
        x = float(tri[:, 0].mean() - part.bounds[0, 0])
        if normal[0] < -0.98 and x < 0.6:
            planes[round(x, 3)] += float(area)
    a = extrusions(gcode)
    support = extrusions(gcode, support=True)
    lo = np.array(
        [
            np.min(np.minimum(a[:, 0], a[:, 2]) - a[:, 5] / 2),
            np.min(np.minimum(a[:, 1], a[:, 3]) - a[:, 5] / 2),
        ]
    )
    hi = np.array(
        [
            np.max(np.maximum(a[:, 0], a[:, 2]) + a[:, 5] / 2),
            np.max(np.maximum(a[:, 1], a[:, 3]) + a[:, 5] / 2),
        ]
    )
    if np.max(np.abs((hi - lo) - (mesh.bounds[1, :2] - mesh.bounds[0, :2]))) > 1:
        raise ValueError(
            "Plate extent changed; translation-only alignment is unverified"
        )
    tx, ty = (lo + hi - mesh.bounds[0, :2] - mesh.bounds[1, :2]) / 2
    res = 0.025
    xmin, ymin, zmin = part.bounds[0]
    _, ymax, zmax = part.bounds[1]
    width = math.ceil((ymax - ymin) / res) + 2
    height = math.ceil((zmax - zmin) / res) + 2
    if width * height > 2_000_000:
        raise ValueError("Projection exceeds pixel limit")
    image = Image.new("1", (width, height))
    draw = ImageDraw.Draw(image)
    for tri, normal in zip(part.triangles, part.face_normals):
        if normal[0] < -0.8 and tri[:, 0].mean() < xmin + relief_depth / 2:
            draw.polygon(
                [((y - ymin) / res, (z - zmin) / res) for x, y, z in tri], fill=1
            )
    mask = np.asarray(image, dtype=bool)
    dep = np.zeros((height, width), dtype=bool)
    near = a[
        (np.minimum(a[:, 0], a[:, 2]) < xmin + tx + 1)
        & (np.maximum(a[:, 0], a[:, 2]) > xmin + tx - 1)
        & (np.minimum(a[:, 1], a[:, 3]) < ymax + ty + 1)
        & (np.maximum(a[:, 1], a[:, 3]) > ymin + ty - 1)
    ]
    for x0, y0, x1, y1, z, w, h in near:
        steps = max(1, math.ceil(math.hypot(x1 - x0, y1 - y0) / 0.02))
        for t in np.linspace(0, 1, steps + 1):
            x = x0 + (x1 - x0) * t - tx - xmin
            y = y0 + (y1 - y0) * t - ty - ymin
            if x - w / 2 >= relief_depth / 2:
                continue
            for iy in range(
                max(0, math.floor((y - w / 2) / res)),
                min(width, math.ceil((y + w / 2) / res)),
            ):
                if abs((iy + 0.5) * res - y) > w / 2:
                    continue
                z0 = max(0, math.floor((z - h - zmin) / res))
                z1 = min(height, math.ceil((z - zmin) / res))
                if z1 > z0:
                    dep[z0:z1, iy] = True
    overlap = int((dep & mask).sum())
    if preview:
        preview.mkdir(parents=True, exist_ok=True)
        for name, pixels in (("source", mask), ("deposition", dep)):
            Image.fromarray(np.flipud(pixels).astype("uint8") * 255).save(
                preview / (name + ".png")
            )
    return {
        "source_sha256": digest(source),
        "gcode_sha256": digest(gcode),
        "components": len(parts),
        "component": component,
        "pixel_mm": res,
        "alignment_xy": [round(float(tx), 4), round(float(ty), 4)],
        "source_relief_pixels": int(mask.sum()),
        "deposition_pixels": int(dep.sum()),
        "projected_recall": round(overlap / int(mask.sum()), 3) if mask.any() else None,
        "projected_precision": round(overlap / int(dep.sum()), 3)
        if dep.any()
        else None,
        "status": "review_required",
        "front_plane_area_mm2": [
            [x, round(area, 3)] for x, area in planes.most_common(5)
        ],
        "support_contact": None
        if skip_contact
        else contact_projection(mesh, a, support, tx, ty),
        "limitations": "Negative-X surface relief and estimated bead projection only; "
        "not character recognition, cavity depth, or physical verification.",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("gcode", type=Path)
    parser.add_argument("--component", type=int, default=0)
    parser.add_argument("--relief-depth", type=float, default=0.18)
    parser.add_argument("--preview", type=Path)
    parser.add_argument("--skip-contact", action="store_true")
    args = parser.parse_args()
    print(
        json.dumps(
            compare(
                args.source,
                args.gcode,
                args.component,
                args.relief_depth,
                args.preview,
                args.skip_contact,
            ),
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
