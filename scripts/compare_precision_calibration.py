#!/usr/bin/env python3
"""Compare source CAD, Orca extrusion moves and the Observatory display reconstruction."""

import argparse
import hashlib
import importlib.util
import json
import math
import re
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import trimesh
from matplotlib.collections import LineCollection, PolyCollection
from PIL import Image, ImageDraw
from scipy.spatial import cKDTree

renderer = (
    Path(__file__).resolve().parents[1]
    / "integrations/mks-wifi/src/mks_wifi_bridge/gcode_fabrication.py"
)
spec = importlib.util.spec_from_file_location("observatory_renderer", renderer)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
reconstruct = module.reconstruct


def native_records(path):
    xyz = [0.0, 0.0, 0.0]
    e = 0.0
    relative = False
    xyz_relative = False
    moves = []
    width, debt = 0.44, 0.0
    with path.open(errors="replace") as stream:
        for line in stream:
            annotation = re.match(r"\s*;WIDTH:([\d.]+)", line, re.IGNORECASE)
            if annotation:
                width = float(annotation[1])
            command = line.split(";", 1)[0].strip()
            if not command:
                continue
            op = command.split()[0].upper()
            params = {
                k: float(v)
                for k, v in re.findall(r"([XYZE])\s*([-+]?\d*\.?\d+)", command)
            }
            if op in ("M82", "M83"):
                relative = op == "M83"
            elif op in ("G90", "G91"):
                xyz_relative = op == "G91"
                relative = xyz_relative
            elif op == "G92":
                if "E" in params:
                    e = params["E"]
                for i, axis in enumerate("XYZ"):
                    if axis in params:
                        xyz[i] = params[axis]
            elif op in ("G2", "G3"):
                raise ValueError(
                    "Reference comparison requires linear Orca output; arc found"
                )
            elif op in ("G0", "G1"):
                end = [
                    xyz[i] + params[a]
                    if xyz_relative and a in params
                    else params.get(a, xyz[i])
                    for i, a in enumerate("XYZ")
                ]
                ne = e + params.get("E", 0) if relative else params.get("E", e)
                delta = ne - e
                if delta < 0:
                    debt -= delta
                repaid = min(debt, max(0.0, delta))
                debt -= repaid
                if (
                    delta > repaid + 1e-6
                    and end[:2] != xyz[:2]
                    and abs(end[2] - xyz[2]) < 1e-5
                ):
                    start = [
                        xyz[i] + (end[i] - xyz[i]) * repaid / delta for i in range(3)
                    ]
                    moves.append((start, end[:], width, delta - repaid))
                xyz, e = end, ne
    return moves


def native_moves(path):
    return [(a, b) for a, b, _, _ in native_records(path)]


def cavity_metrics(mesh, records, spans, offset, z):
    """Raster estimates of cavity preservation at the selected base-top layer."""
    result = {}
    scale, width, height = 40, 16, 6
    for label, x in (("F01", 3), ("AC-L1", 26), ("SIG8", 51)):
        lo = np.array([x - 1, 33.0])

        def pixel(p, lo=lo):
            return ((p[0] - lo[0]) * scale, (lo[1] + height - p[1]) * scale)

        cad = Image.new("1", (width * scale, height * scale))
        draw = ImageDraw.Draw(cad)
        for tri, normal in zip(mesh.triangles, mesh.face_normals):
            if normal[2] > 0.999 and np.max(np.abs(tri[:, 2] - 2.4)) < 0.0001:
                if np.all(tri[:, 0] < lo[0]) or np.all(tri[:, 0] > lo[0] + width):
                    continue
                draw.polygon([pixel(v) for v in tri], fill=1)
        expected = np.asarray(cad, dtype=bool)
        metrics = {}
        for name, lines in (
            ("orca", [(a, b, w) for a, b, w, _ in records if abs(b[2] - z) < 0.0005]),
            (
                "display",
                [(s[:3], s[3:6], s[6]) for s in spans if abs(s[5] - z) < 0.0005],
            ),
        ):
            image = Image.new("1", cad.size)
            pen = ImageDraw.Draw(image)
            for a, b, bead in lines:
                a, b = np.asarray(a[:2]) - offset, np.asarray(b[:2]) - offset
                if max(a[0], b[0]) < lo[0] or min(a[0], b[0]) > lo[0] + width:
                    continue
                pen.line(
                    [pixel(a), pixel(b)], fill=1, width=max(1, round(bead * scale))
                )
            deposited = np.asarray(image, dtype=bool)
            cavity = ~expected
            metrics[name] = {
                "cavity_open_fraction": float(
                    (cavity & ~deposited).sum() / max(1, cavity.sum())
                ),
                "material_covered_fraction": float(
                    (expected & deposited).sum() / max(1, expected.sum())
                ),
            }
        result[label] = metrics
    return result


def sample_spans(lines):
    """Sample at <=0.025 mm for a bounded approximate display comparison."""
    points, count = [], 0
    for a, b in lines:
        a, b = np.asarray(a), np.asarray(b)
        n = max(1, int(np.linalg.norm(b - a) / 0.025) + 1)
        count += n + 1
        if count > 2_000_000:
            raise ValueError("Layer comparison sample budget exceeded")
        points.append(a + (b - a) * np.linspace(0, 1, n + 1)[:, None])
    return np.concatenate(points)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--stl", type=Path, required=True)
    p.add_argument("--gcode", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True, help="New output directory")
    a = p.parse_args()
    a.output.mkdir(parents=True, exist_ok=False)
    mesh = trimesh.load_mesh(a.stl)
    records = native_records(a.gcode)
    moves = [(u, v) for u, v, _, _ in records]
    with a.gcode.open(errors="replace") as stream:
        display = reconstruct(stream)
    levels = sorted({round(b[2], 3) for _, b in moves if b[2] <= 2.4})
    z = levels[-1]
    raw = [(u[:2], v[:2]) for u, v in moves if abs(v[2] - z) < 0.0005]
    spans = [(s[:2], s[3:5]) for s in display["segments"] if abs(s[5] - z) < 0.0005]
    raw_points = np.asarray(raw).reshape(-1, 2)
    offset = (raw_points.min(axis=0) + raw_points.max(axis=0)) / 2 - mesh.bounds[
        :, :2
    ].mean(axis=0)
    raw_local = np.asarray(raw) - offset
    spans_local = np.asarray(spans) - offset
    tri = mesh.triangles
    order = np.argsort(tri.mean(axis=1)[:, 2])
    visible = mesh.face_normals[:, 2] > 0.01
    order = [i for i in order if visible[i]]
    fig, axes = plt.subplots(1, 3, figsize=(15, 4.5))
    colors = plt.cm.Blues(
        0.25 + 0.55 * np.clip((tri[order].mean(axis=1)[:, 2] - 2.0) / 0.4, 0, 1)
    )
    axes[0].add_collection(
        PolyCollection(tri[order, :, :2], facecolors=colors, edgecolors="none")
    )
    axes[0].set_title("CAD mesh · top projection")
    for ax, lines, title in (
        (axes[1], raw_local, "Orca G-code · layer"),
        (axes[2], spans_local, "Observatory reconstruction · same layer"),
    ):
        ax.add_collection(LineCollection(lines, linewidths=0.45, colors="#17658b"))
        ax.set_title(f"{title} · Z {z:g} mm")
    for ax in axes:
        ax.set_xlim(mesh.bounds[0, 0] - 2, mesh.bounds[1, 0] + 2)
        ax.set_ylim(mesh.bounds[0, 1] - 2, mesh.bounds[1, 1] + 2)
        ax.set_aspect("equal")
        ax.set_xlabel("X (mm)")
    fig.tight_layout()
    fig.savefig(a.output / "comparison.png", dpi=150)
    plt.close(fig)
    # Align the independent CAD and slicer frames by the base perimeter center.
    # Both toolpath panels use the exact same machine coordinates before this shift.
    raw_points = np.asarray(raw).reshape(-1, 2)
    offset = (raw_points.min(axis=0) + raw_points.max(axis=0)) / 2 - mesh.bounds[
        :, :2
    ].mean(axis=0)
    raw_local = np.asarray(raw) - offset
    spans_local = np.asarray(spans) - offset
    fig, axes = plt.subplots(3, 3, figsize=(12, 8))
    for row, (label, x) in enumerate((("F01", 3), ("AC-L1", 26), ("SIG8", 51))):
        for col in range(3):
            ax = axes[row, col]
            if col == 0:
                ax.add_collection(
                    PolyCollection(
                        tri[order, :, :2], facecolors=colors, edgecolors="none"
                    )
                )
            else:
                ax.add_collection(
                    LineCollection(
                        raw_local, colors="#16709a", linewidths=0.6, alpha=0.7
                    )
                )
                if col == 2:
                    ax.add_collection(
                        LineCollection(
                            spans_local, colors="#e65a25", linewidths=0.5, alpha=0.65
                        )
                    )
            ax.set_xlim(x - 1, x + 15)
            ax.set_ylim(33, 39)
            ax.set_aspect("equal")
            ax.set_title(
                f"{label} · "
                + (
                    "CAD"
                    if col == 0
                    else "Orca"
                    if col == 1
                    else "Orca blue / display orange"
                )
            )
    fig.tight_layout()
    fig.savefig(a.output / "lettering-difference.png", dpi=150)
    plt.close(fig)
    native, rendered = sample_spans(raw), sample_spans(spans)
    distances = {}
    for name, first, second in (
        ("native_to_display", native, rendered),
        ("display_to_native", rendered, native),
    ):
        d, _ = cKDTree(second).query(first)
        distances[name] = {
            "p99_mm": float(np.quantile(d, 0.99)),
            "max_mm": float(d.max()),
        }
    header = a.gcode.open(errors="replace")
    with header:
        diameter = next(
            (
                float(m[1])
                for line in header
                if (m := re.match(r";\s*filament_diameter\s*:\s*([\d.]+)", line, re.IGNORECASE))
            ),
            None,
        )
    layer_height = {
        i: r["height"]
        for r in display["path_ranges"]
        for i in range(r["start"], r["start"] + r["count"])
    }
    display_volume = 0.0
    for i, s in enumerate(display["segments"]):
        if abs(s[5] - z) < 0.0005:
            h, w = layer_height[i], s[6]
            # Approximate a flattened bead by a rectangle with semicircular ends.
            area = h * (w - h) + math.pi * h * h / 4 if w >= h else math.pi * w * h / 4
            display_volume += math.dist(s[:3], s[3:6]) * area
    filament = sum(e for _, b, _, e in records if abs(b[2] - z) < 0.0005)
    report = {
        "source_sha256": hashlib.sha256(a.stl.read_bytes()).hexdigest(),
        "gcode_sha256": hashlib.sha256(a.gcode.read_bytes()).hexdigest(),
        "layer_z": z,
        "native_layer_moves": len(raw),
        "display_layer_spans": len(spans),
        "renderer_version": module.CACHE_VERSION,
        "display_stats": display["stats"],
        "sampled_layer_distances": distances,
        "estimated_xy_alignment_mm": offset.tolist(),
        "cavity_raster_estimates": cavity_metrics(
            mesh, records, display["segments"], offset, z
        ),
        "native_layer_extrusion_mm": sum(math.dist(u, v) for u, v in raw),
        "native_layer_filament_mm": filament,
        "filament_diameter_mm": diameter,
        "native_layer_volume_mm3": filament * math.pi * diameter**2 / 4
        if diameter
        else None,
        "display_layer_volume_estimate_mm3": display_volume,
        "note": "Lettering overlay aligns base centers; paths are centerlines, not bead footprints. Sampled distances are approximate.",
    }
    (a.output / "comparison.json").write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    main()
