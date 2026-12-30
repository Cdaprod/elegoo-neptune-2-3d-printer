from __future__ import annotations

import io

import pytest

from mks_wifi_bridge.gcode_fabrication import (
    MAX_SEGMENTS,
    FabricationPreviewService,
    ModelPreviewError,
    reconstruct,
    render_svg,
)


def fixture_gcode() -> str:
    return (
        ";TYPE:WALL-OUTER\nG90\nM82\n"
        "G1 X0 Y0 Z0.2 E0\nG1 X20 E1\nG1 Y20 E2\n"
        "G1 X0 E3\nG1 Y0 E4\n"
        "G92 E0\nM83\nG91\n;TYPE:SUPPORT\n"
        "G1 X4 Y0 Z0.2 E0.5\nG1 X-4 Y0 E-0.2\n"
        "G90\nG2 X20 Y0 I10 J0 E1.2\n"
    )


def test_reconstruction_is_geometry_not_embedded_tft_thumbnail() -> None:
    model = reconstruct(io.StringIO(fixture_gcode()))
    assert model["source"] == "reconstructed_gcode_extrusion"
    assert model["stats"]["extrusion_segments"] > 5
    assert model["stats"]["arcs_represented_as_chords"] == 0
    assert model["bounds"][1][0] >= 20
    assert any(segment[7] == 2 for segment in model["segments"])
    for view in ("iso", "top", "front"):
        image = render_svg(model, view)
        assert image.startswith(b'<svg xmlns="http://www.w3.org/2000/svg"')
        assert b"G-CODE / DEPOSITED GEOMETRY" in image
        assert b"<path" in image
    with pytest.raises(ModelPreviewError):
        render_svg(model, "side")


def test_relative_extrusion_and_retraction_never_draw_travel() -> None:
    text = "G90\nM83\nG1 X5 E1\nG1 X15 E-0.4\nG0 X25 Y25\nG1 X35 E0.3\n"
    model = reconstruct(io.StringIO(text))
    assert model["stats"]["extrusion_segments"] == 1
    assert model["bounds"][0][0] == 0
    assert model["bounds"][1][0] == 5  # unretraction has not restored the debt
    with pytest.raises(ModelPreviewError, match="No deposited"):
        reconstruct(io.StringIO("G90\nG0 X20 Y20\nG1 X35 F1800\n"))


def test_connected_simplification_covers_entire_large_gcode() -> None:
    commands = ["G90", "M83"]
    commands.extend(f"G1 X{n % 200} Y{n // 200} E0.1" for n in range(16000))
    model = reconstruct(io.StringIO("\n".join(commands)))
    assert model["stats"]["extrusion_segments"] == 15999
    assert model["stats"]["rendered_segments"] <= MAX_SEGMENTS
    assert model["stats"]["sampling_stride"] == 1
    assert model["stats"]["rendered_segments"] < 1000
    for run in model["path_ranges"]:
        spans = model["segments"][run["start"] : run["start"] + run["count"]]
        assert all(a[3:6] == b[:3] for a, b in zip(spans, spans[1:], strict=False))
    assert model["bounds"][1][1] == 79


def test_cached_source_is_read_only_and_invalidated_after_change(tmp_path) -> None:
    source = tmp_path / "models"
    source.mkdir()
    path = source / "bracket.gcode"
    path.write_text(fixture_gcode())
    original = path.read_bytes()
    preview = FabricationPreviewService(source, tmp_path / "cache")
    first = preview.geometry("bracket.gcode")
    assert first["cache_key"] == preview.geometry("bracket.gcode")["cache_key"]
    assert preview.preview("bracket.gcode", "iso").startswith(b"<svg")
    assert path.read_bytes() == original
    assert list((tmp_path / "cache").glob("*.json"))

    with path.open("a") as target:
        target.write("\nM83\nG1 X30 E0.5\n")
    changed = preview.geometry("bracket.gcode")
    assert changed["cache_key"] != first["cache_key"]
    assert changed["bounds"][1][0] >= 30


def test_rejects_traversal_symlinks_and_oversized_input(tmp_path) -> None:
    source = tmp_path / "models"
    source.mkdir()
    outside = tmp_path / "outside.gcode"
    outside.write_text(fixture_gcode())
    (source / "sample.gcode").write_text(fixture_gcode())
    preview = FabricationPreviewService(source, tmp_path / "cache")
    for path in ("../outside.gcode", "/tmp/outside.gcode", "folder//sample.gcode", "x.txt"):
        with pytest.raises(ModelPreviewError):
            preview.geometry(path)
    (source / "link.gcode").symlink_to(outside)
    with pytest.raises(ModelPreviewError):
        preview.geometry("link.gcode")
    (source / "huge.gcode").write_bytes(b"G" * (50 * 1024 * 1024 + 1))
    with pytest.raises(ModelPreviewError):
        preview.geometry("huge.gcode")


def test_unsupported_arc_encoding_is_exposed_not_claimed_exact() -> None:
    code = "M83\nG1 X0 Y0 Z0.2\nG2 X10 Y0 R4 E0.5\n"
    model = reconstruct(io.StringIO(code))
    assert model["stats"]["arcs_represented_as_chords"] == 1
    assert model["stats"]["approximate"] is True


def test_raster_thumbnail_is_cached_geometry_and_invalidates_with_source(tmp_path):
    from PIL import Image

    source = tmp_path / "part.gcode"
    source.write_text(fixture_gcode())
    service = FabricationPreviewService(tmp_path, tmp_path / "cache")
    png = service.raster_preview("part.gcode")
    image = Image.open(io.BytesIO(png))
    assert image.size == (768, 576) and len(image.getcolors(768 * 576)) > 20
    assert service.raster_preview("part.gcode") == png
    source.write_text(fixture_gcode().replace("X20", "X40"))
    assert service.raster_preview("part.gcode") != png
    with pytest.raises(ModelPreviewError):
        service.raster_preview("part.gcode", "unsupported")


def test_explicit_slicer_features_frame_part_without_discarding_prime_paths():
    model = reconstruct(
        io.StringIO(
            "G90\nM83\nG1 X60 E2\nG0 X120 Y100 Z0.2\n"
            ";TYPE:External perimeter\nG1 X130 E1\nG1 Y110 E1\n"
            ";TYPE:Custom\nG1 X180 E2\n"
        )
    )
    assert model["bounds"] == [[0, 0, 0], [180, 110, 0.2]]
    assert model["display_bounds"] == [[120, 100, 0.2], [130, 110, 0.2]]
    assert len(model["segments"]) == 4  # All paths remain inspectable.
    unlabelled = reconstruct(io.StringIO("M83\nG1 X60 E2\n"))
    assert unlabelled["display_bounds"] == unlabelled["bounds"]


def test_closed_perimeters_and_travel_gaps_survive_simplification():
    import math

    commands = ["G90", "M83"]
    for x in (0, 20):
        commands.append(f"G0 X{x + 5} Y0 Z0.2")
        commands.extend(
            f"G1 X{x + 5 * math.cos(i * math.tau / 360):.6f} "
            f"Y{5 * math.sin(i * math.tau / 360):.6f} E0.1"
            for i in range(1, 361)
        )
    model = reconstruct(io.StringIO("\n".join(commands)))
    assert len(model["path_ranges"]) == 2
    assert all(run["closed"] for run in model["path_ranges"])
    assert model["stats"]["extrusion_segments"] == 720
    assert model["stats"]["rendered_segments"] < 150
    for run in model["path_ranges"]:
        spans = model["segments"][run["start"] : run["start"] + run["count"]]
        assert spans[0][:3] == spans[-1][3:6]
        assert all(a[3:6] == b[:3] for a, b in zip(spans, spans[1:], strict=False))


def test_feature_colors_distinguish_support_bridges_and_solid_infill() -> None:
    from mks_wifi_bridge.gcode_fabrication import _feature

    tags = [
        "Outer wall",
        "Sparse infill",
        "Support",
        "Internal solid infill",
        "Bridge",
        "Support interface",
        "Overhang wall",
    ]
    assert [_feature("TYPE:" + tag, 0) for tag in tags] == list(range(7))


def test_orca_height_annotations_drive_display_bead_height():
    model = reconstruct(
        io.StringIO("G90\nM83\n;HEIGHT:0.08\n;WIDTH:0.38\nG0 X0 Y0 Z0.2\nG1 X10 E0.3\n")
    )
    assert model["path_ranges"][0]["height"] == pytest.approx(0.08)


def test_marlin_positioning_modes_reset_extruder_override():
    model = reconstruct(
        io.StringIO("G91\nG1 X5 E1\nG1 X5 E1\nG90\nM83\nG1 X15 E1\nG90\nG1 X20 E3\nG1 X25 E4\n")
    )
    assert model["stats"]["extrusion_segments"] == 4
    assert model["bounds"][1][0] == 25
    # The repeated absolute E at X20 is travel after G90 clears M83.
    assert not any(s[0] == 15 and s[3] == 20 for s in model["segments"])


def test_arc_center_modes_and_unsupported_planes_are_disclosed():
    absolute = reconstruct(
        io.StringIO("G90\nM83\nG0 X0 Y0 Z0.2\nG90.1\nG3 X10 Y0 I5 J0 E1\nG18\nG2 X20 Z1 I5 K1 E1\n")
    )
    relative = reconstruct(io.StringIO("G90\nM83\nG0 X0 Y0 Z0.2\nG91.1\nG3 X10 Y0 I5 J0 E1\n"))
    assert absolute["stats"]["arcs_represented_as_chords"] == 1
    assert absolute["segments"][: len(relative["segments"])] == relative["segments"]


def test_fast_travel_updates_position_without_depositing():
    model = reconstruct(
        io.StringIO(
            "G90\nM83\nG1 X1 Y1 Z0.2 F1800\n"
            "G1 X2 Y1 E0.1 F1800\n"
            "G1 X20 Y20 F12000\n"
            "G1 X21 Y20 E0.1 F1800\n"
        )
    )
    assert [s[:6] for s in model["segments"]] == [
        [1, 1, 0.2, 2, 1, 0.2],
        [20, 20, 0.2, 21, 20, 0.2],
    ]


def test_radius_arcs_width_and_retraction_reset():
    model = reconstruct(
        io.StringIO(
            "G90\nM82\nG92 E0\nG1 X0 Y0 Z0.2\n"
            ";WIDTH:0.37\nG3 X10 Y0 R5 E1\n"
            "G1 E0.6\nG92 E0\nG1 X20 Y0 E0.2\n"
            "G1 X30 Y0 E0.6\n"
        )
    )
    assert model["stats"]["arcs_represented_as_chords"] == 0
    assert any(abs(s[1]) > 1 for s in model["segments"])
    assert all(abs(s[6] - 0.37) < 1e-6 for s in model["segments"])
    # The final move first repays the remaining 0.2 mm of retraction.
    assert any(s[0] >= 24.99 and s[3] == 30 for s in model["segments"])
