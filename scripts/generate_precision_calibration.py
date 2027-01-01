#!/usr/bin/env python3
"""Generate a revisioned, parametric precision coupon. No printer access."""

import argparse
import hashlib
import json
import math
from pathlib import Path

import cadquery as cq
import trimesh
from trimesh.exchange.threemf import export_3MF


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def coupon():
    # All dimensions are nominal millimetres. Features share a 2.4 mm base.
    body = cq.Workplane("XY").box(80, 50, 2.4, centered=(False, False, False)).val()
    top = 2.4

    def box(x, y, z, dx, dy, dz):
        return cq.Solid.makeBox(dx, dy, dz, cq.Vector(x, y, z))

    # Recessed short and long strings at three character sizes.
    for y, size in ((43, 1.6), (36, 2.2), (28, 3.0)):
        for x, text in ((3, "F01"), (26, "AC-L1"), (51, "SIG8")):
            plane = cq.Plane(origin=(x, y, top - 0.4), xDir=(1, 0, 0), normal=(0, 0, 1))
            letters = cq.Workplane(plane).text(
                text,
                size,
                0.44,
                font="Liberation Sans",
                kind="bold",
                halign="left",
                valign="center",
                combine=False,
            )
            body = body.cut(*letters.solids().vals())
    # Thin walls and open slots; adjacent features are independently measurable.
    for i, thickness in enumerate((0.4, 0.6, 0.8, 1.2)):
        body = body.fuse(box(3 + 5 * i, 15, top, thickness, 7, 3))
    for i, gap in enumerate((0.2, 0.3, 0.4, 0.5)):
        x = 29 + 10 * i
        body = body.fuse(box(x, 15, top, 2, 7, 3), box(x + 2 + gap, 15, top, 2, 7, 3))
    # Angled reference ramps, 10/20/30 degrees relative to the bed.
    for i, angle in enumerate((10, 20, 30)):
        x = 3 + i * 10
        h = 6 * math.tan(math.radians(angle))
        ramp = (
            cq.Workplane("XZ", origin=(0, 10, 0))
            .polyline([(x, top), (x + 6, top), (x + 6, top + h)])
            .close()
            .extrude(5)
            .val()
        )
        body = body.fuse(ramp)
    # Cantilever and mating slot pairs: geometry references, not certified fits.
    for i, clearance in enumerate((0.2, 0.3, 0.4)):
        x = 36 + i * 14
        arm = box(x, 3, top, 1.2, 3, 4)
        hook = box(x + 1.2, 3, top + 3, 0.8, 3, 1)
        wall = box(x + 5 + clearance, 3, top, 1.2, 3, 4)
        body = body.fuse(arm, hook, wall)
    body = body.clean()
    if not body.isValid() or len(body.Solids()) != 1:
        raise ValueError("Calibration coupon must be one valid solid")
    return body


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--output", type=Path, required=True, help="New output directory")
    a = p.parse_args()
    a.output.mkdir(parents=True, exist_ok=False)
    shape = coupon()
    step, stl = (
        a.output / "Precision-Calibration.step",
        a.output / "Precision-Calibration.stl",
    )
    cq.exporters.export(shape, str(step))
    cq.exporters.export(shape, str(stl), tolerance=0.01, angularTolerance=0.1)
    restored = cq.importers.importStep(str(step)).val()
    if not restored.isValid() or abs(restored.Volume() - shape.Volume()) > 0.01:
        raise ValueError("STEP round-trip failed")
    mesh = trimesh.load_mesh(stl)
    if not mesh.is_watertight or not mesh.is_winding_consistent:
        raise ValueError("STL must be watertight with consistent winding")
    three_mf = a.output / "Precision-Calibration.3mf"
    three_mf.write_bytes(export_3MF(trimesh.Scene(mesh)))
    if not trimesh.load_scene(three_mf).to_geometry().is_watertight:
        raise ValueError("3MF round-trip failed")
    b = shape.BoundingBox()
    report = {
        "schema": 1,
        "units": "mm",
        "nominal_base": [80, 50, 2.4],
        "bounds": [b.xlen, b.ylen, b.zlen],
        "engraving_depth": 0.4,
        "text_sizes": [1.6, 2.2, 3.0],
        "wall_widths": [0.4, 0.6, 0.8, 1.2],
        "slot_gaps": [0.2, 0.3, 0.4, 0.5],
        "ramp_degrees": [10, 20, 30],
        "snap_reference_clearances": [0.2, 0.3, 0.4],
        "files": {f.name: digest(f) for f in (step, stl, three_mf)},
        "physical_fit_verified": False,
    }
    (a.output / "manifest.json").write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    main()
