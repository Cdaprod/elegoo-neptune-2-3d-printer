"""Package bodies/instances, provenance and idempotent canonical registration."""

import io
import json
from types import SimpleNamespace
from zipfile import ZipFile

import pytest

from mks_wifi_bridge.fabrication_archive import FabricationArchive
from mks_wifi_bridge.fabrication_ingestion import ArtifactSubmission, FabricationIngestion
from mks_wifi_bridge.model_registry import ModelRegistry
from mks_wifi_bridge.slicer_library import SlicerLibrary, extract_project


def project(path, cycle=False, layer="0.2"):
    component = "2" if cycle else "1"
    raw = f'''<model xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02"
unit="millimeter">
<resources>
<object id="1" name="Real part">
<mesh>
<vertices>
<vertex x="0" y="0" z="0"/>
<vertex x="10" y="0" z="0"/>
<vertex x="0" y="10" z="0"/>
</vertices>
<triangles>
<triangle v1="0" v2="1" v3="2"/>
</triangles>
</mesh>
</object>
<object id="2">
<components>
<component objectid="{component}" transform="1 0 0 0 1 0 0 0 1 20 0 0"/>
</components>
</object>
</resources>
<build>
<item objectid="2" transform="1 0 0 0 1 0 0 0 1 0 30 0"/>
<item objectid="1"/>
</build>
</model>'''
    with ZipFile(path, "w") as package:
        package.writestr("3D/3dmodel.model", raw)
        package.writestr(
            "Metadata/project_settings.config",
            json.dumps({"layer_height": layer, "printhost_apikey": "private"}),
        )


def test_bodies_instances_transform_and_no_required_slicer_thumbnail(tmp_path):
    source = tmp_path / "project.3mf"
    project(source)
    result = extract_project(source, tmp_path / "output")
    assert len(result["bodies"]) == 1 and len(result["build"]) == 2
    assert len(result["bodies"][0]["instances"]) == 2
    assert result["embedded_previews"] == [] and result["settings"] == {"layer_height": "0.2"}
    assert result["build"][0]["bodies"][0]["transforms"][0].endswith("0 30 0")
    assert result["build"][0]["bodies"][0]["transforms"][1].endswith("20 0 0")
    from mks_wifi_bridge.manufacturing.orca import stl_mesh

    points, _ = stl_mesh(tmp_path / "output" / result["plates"][0]["geometry_file"])
    assert (30.0, 30.0, 0.0) in points


def test_original_and_body_registration_is_atomic_idempotent_candidate_only(tmp_path):
    source = tmp_path / "project.3mf"
    project(source)
    result = extract_project(source, tmp_path / "output")
    archive = FabricationArchive(SimpleNamespace(path=str(tmp_path / "registry.sqlite")))
    registry = ModelRegistry(archive)
    service = FabricationIngestion(archive)
    sha = service.submit(
        ArtifactSubmission(source.name, "orca_slicer", "source", artifact_kind="slicer_project"),
        io.BytesIO(source.read_bytes()),
    )
    for body in result["bodies"]:
        body["sha256"] = service.submit(
            ArtifactSubmission(
                "body.stl", "orca_slicer", "derived", artifact_kind="manufacturing_geometry"
            ),
            io.BytesIO((tmp_path / "output" / body["geometry_file"]).read_bytes()),
        )
    library = SlicerLibrary(archive)
    first = library.register(sha, result)
    second = library.register(sha, result)
    assert first == second and len(registry.library()) == 1
    with archive.db() as db:
        db.execute(
            "UPDATE slicer_projects SET processor=?,manifest=? WHERE sha256=?",
            ("3mf-bodies-v1", json.dumps({**result, "processor": "3mf-bodies-v1"}), sha),
        )
    assert library.register(sha, result) == first
    assert library.detail(sha)["processor"] == result["processor"]
    assert registry.library()[0]["identity_state"] == "candidate"
    manifest = registry.manifest(first["bodies"][0]["revision_id"])
    assert manifest["authorities"] == [] and len(manifest["representations"]) == 2
    assert library.projects()[0]["body_count"] == 1
    assert archive.stages() == []
    with archive.db() as db:
        assert db.execute("SELECT COUNT(*) FROM artifact_relationships").fetchone()[0] == 1
    bad = {**result, "bodies": [{**result["bodies"][0], "object_id": "missing"}]}
    with pytest.raises(ValueError):
        library.register(sha, bad)
    assert len(registry.library()) == 1


def test_cycle_and_unsafe_package_are_rejected(tmp_path):
    source = tmp_path / "cycle.3mf"
    project(source, cycle=True)
    with pytest.raises(ValueError, match="Cyclic"):
        extract_project(source, tmp_path / "cycle")
    with ZipFile(source, "w") as package:
        package.writestr("../escape.model", "<model/>")
    with pytest.raises(ValueError, match="Unsafe"):
        extract_project(source, tmp_path / "unsafe")


def test_registered_project_refresh_preserves_manifest_and_rejects_changed_identity(tmp_path):
    from mks_wifi_bridge.slicer_library import ingest_sliced_project, refresh_registered_project

    source = tmp_path / "project.3mf"
    project(source)
    archive = FabricationArchive(SimpleNamespace(path=str(tmp_path / "registry.sqlite")))
    ModelRegistry(archive)
    sha = FabricationIngestion(archive).submit_path(
        source, ArtifactSubmission(source.name, "orca_slicer", "source", "slicer_project")
    )
    assert ingest_sliced_project(archive, sha)["state"] == "complete"
    library = SlicerLibrary(archive)
    old = {**library.detail(sha), "processor": "3mf-bodies-v1"}
    with archive.db() as db:
        db.execute(
            "UPDATE slicer_projects SET processor=?,manifest=? WHERE sha256=?",
            (old["processor"], json.dumps(old), sha),
        )
    refresh_registered_project(archive, sha)
    assert library.detail(sha)["processor"] != old["processor"]
    with archive.db() as db:
        retained = db.execute(
            "SELECT manifest FROM slicer_project_manifest_history WHERE sha=?", (sha,)
        ).fetchone()[0]
        assert json.loads(retained) == old
        bad = {**old, "bodies": [{**old["bodies"][0], "sha256": "f" * 64}]}
        db.execute(
            "UPDATE slicer_projects SET processor=?,manifest=? WHERE sha256=?",
            (bad["processor"], json.dumps(bad), sha),
        )
    with pytest.raises(ValueError, match="identities changed"):
        refresh_registered_project(archive, sha)
    assert library.detail(sha) == bad


def test_shared_geometry_keeps_each_projects_configuration_context(tmp_path):
    archive = FabricationArchive(SimpleNamespace(path=str(tmp_path / "shared.sqlite")))
    registry = ModelRegistry(archive)
    library = SlicerLibrary(archive)
    service = FabricationIngestion(archive)
    expected = set()
    mesh_sha = None
    for index, layer in enumerate(["0.2", "0.3"]):
        source = tmp_path / f"project{index}.3mf"
        project(source, layer=layer)
        manifest = extract_project(source, tmp_path / f"out{index}")
        sha = service.submit(
            ArtifactSubmission(
                source.name, "orca_slicer", str(source), artifact_kind="slicer_project"
            ),
            io.BytesIO(source.read_bytes()),
        )
        for body in manifest["bodies"]:
            body["sha256"] = service.submit(
                ArtifactSubmission(
                    "body.stl",
                    "orca_slicer",
                    "derived:" + sha,
                    artifact_kind="manufacturing_geometry",
                ),
                io.BytesIO((tmp_path / f"out{index}" / body["geometry_file"]).read_bytes()),
            )
            mesh_sha = body["sha256"]
        library.register(sha, manifest)
        expected.add(sha)
    rows = registry.library()
    assert len(rows) == 2
    assert {row["preview"]["source_project_sha"] for row in rows} == expected
    assert len({row["preview"]["sha256"] for row in rows}) == 1
    metadata = registry.artifact_metadata(mesh_sha)["metadata"]
    assert set(metadata["source_3mf_candidates"]) == expected
    assert "source_3mf" not in metadata


def test_resliced_same_source_reuses_exact_geometry_revision(tmp_path):
    archive = FabricationArchive(SimpleNamespace(path=str(tmp_path / "shared.sqlite")))
    registry = ModelRegistry(archive)
    library = SlicerLibrary(archive)
    service = FabricationIngestion(archive)
    expected = set()
    identities = []
    for index, layer in enumerate(["0.2", "0.3"]):
        source = tmp_path / f"project{index}.3mf"
        project(source, layer=layer)
        manifest = extract_project(source, tmp_path / f"out{index}")
        sha = service.submit(
            ArtifactSubmission(
                source.name, "orca_slicer", "orca-host:/project.3mf", artifact_kind="slicer_project"
            ),
            io.BytesIO(source.read_bytes()),
        )
        for body in manifest["bodies"]:
            body["sha256"] = service.submit(
                ArtifactSubmission(
                    "body.stl",
                    "orca_slicer",
                    "derived:" + sha,
                    artifact_kind="manufacturing_geometry",
                ),
                io.BytesIO((tmp_path / f"out{index}" / body["geometry_file"]).read_bytes()),
            )
        identities.append(library.register(sha, manifest)["bodies"][0])
        expected.add(sha)
    assert identities[0] == identities[1]
    revision = registry.manifest(identities[0]["revision_id"])
    assert {
        r["sha256"] for r in revision["representations"] if r["role"] == "slicer_configuration"
    } == expected
    assert revision["authorities"] == []
    with archive.db() as db:
        assert db.execute("SELECT COUNT(*) FROM models").fetchone()[0] == 1
        assert db.execute("SELECT COUNT(*) FROM slicer_bodies").fetchone()[0] == 2


def test_repeated_object_plate_membership_is_instance_specific():
    from mks_wifi_bridge.slicer_library import resolve_plate_instances

    build = [{"object_id": "7", "instance": 0}, {"object_id": "7", "instance": 1}]
    plates = [
        {"id": "1", "instances": [{"object_id": "7", "instance_id": "0"}]},
        {"id": "2", "instances": [{"object_id": "7", "instance_id": "1"}]},
    ]
    assert [p["build_indices"] for p in resolve_plate_instances(build, plates)] == [[0], [1]]
    with pytest.raises(ValueError, match="Ambiguous"):
        resolve_plate_instances(build, [{"id": "1", "instances": [{"object_id": "7"}]}])
    with pytest.raises(ValueError, match="more than once"):
        resolve_plate_instances(build, [plates[0], {**plates[0], "id": "3"}])


def test_repeated_object_transforms_are_isolated_in_extracted_plate_meshes(tmp_path):
    from mks_wifi_bridge.manufacturing.orca import stl_mesh

    source = tmp_path / "base.3mf"
    project(source)
    with ZipFile(source) as package:
        entries = {name: package.read(name) for name in package.namelist()}
    entries["3D/3dmodel.model"] = entries["3D/3dmodel.model"].replace(
        b'<item objectid="1"/>', b'<item objectid="2" transform="1 0 0 0 1 0 0 0 1 100 0 0"/>'
    )
    entries["Metadata/model_settings.config"] = b"""<config>
      <plate>
      <metadata key="plater_id" value="1"/>
      <model_instance>
      <metadata key="object_id" value="2"/>
      <metadata key="instance_id" value="0"/>
      </model_instance>
      </plate>
      <plate>
      <metadata key="plater_id" value="2"/>
      <model_instance>
      <metadata key="object_id" value="2"/>
      <metadata key="instance_id" value="1"/>
      </model_instance>
      </plate>
    </config>"""
    with ZipFile(source, "w") as package:
        for name, content in entries.items():
            package.writestr(name, content)
    output = tmp_path / "output"
    result = extract_project(source, output)
    first, second = result["plates"]
    assert first["build_indices"] == [0] and second["build_indices"] == [1]
    a, faces_a = stl_mesh(output / first["geometry_file"])
    b, faces_b = stl_mesh(output / second["geometry_file"])
    assert len(faces_a) == len(faces_b) == 1
    assert set(map(tuple, a)) == {(20.0, 30.0, 0.0), (30.0, 30.0, 0.0), (20.0, 40.0, 0.0)}
    assert set(map(tuple, b)) == {(120.0, 0.0, 0.0), (130.0, 0.0, 0.0), (120.0, 10.0, 0.0)}
