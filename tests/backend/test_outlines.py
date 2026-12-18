"""The basins' outlines for the page's map."""

import json
import math
import subprocess
import sys
from pathlib import Path

import pyproj
import pytest
import shapely
import zarr

from nzcvm_webapp.nzcvm_webapp_backend import outlines

TO_METRES = pyproj.Transformer.from_crs("EPSG:4326", "EPSG:2193", always_xy=True)


def wavy_outline(centre_x: float, centre_y: float, vertices: int) -> shapely.Polygon:
    """Return an outline of about 20 km across whose edge wobbles by 300 m."""
    points = []
    for index in range(vertices):
        angle = 2 * math.pi * index / vertices
        radius = 10_000 + 300 * math.sin(40 * angle)
        points.append(
            (centre_x + radius * math.cos(angle), centre_y + radius * math.sin(angle))
        )
    return shapely.Polygon(points)


def write_mesh(models: Path, name: str, outline: shapely.Polygon | None) -> None:
    """Write as much of a mesh store as the outlines need."""
    attributes = {"crs": "EPSG:2193", "name": name}
    if outline is not None:
        attributes["geometry"] = shapely.to_wkb(outline, hex=True)
    zarr.open_group(models / f"{name}.zarr", mode="w").attrs.update(attributes)


def features(destination: Path) -> list[dict]:
    collection = json.loads(destination.read_text())
    assert collection["type"] == "FeatureCollection"
    return collection["features"]


def in_metres(feature: dict) -> shapely.Polygon:
    return shapely.transform(
        shapely.geometry.shape(feature["geometry"]),
        lambda points: list(zip(*TO_METRES.transform(points[:, 0], points[:, 1]), strict=True)),
    )  # fmt: skip


def test_each_basin_has_a_feature_with_its_name(data_root: Path, tmp_path: Path):
    destination = tmp_path / "outlines.geojson"
    assert outlines.write(data_root / "models", destination) == 2
    names = [feature["properties"]["name"] for feature in features(destination)]
    # The tomography has no outline.
    assert names == ["gully", "terrace"]


def test_outlines_are_in_degrees(data_root: Path, tmp_path: Path):
    destination = tmp_path / "outlines.geojson"
    outlines.write(data_root / "models", destination)
    for feature in features(destination):
        shape = shapely.geometry.shape(feature["geometry"])
        west, south, east, north = shape.bounds
        assert 165 < west < east < 180
        assert -48 < south < north < -34
        assert shape.is_valid


def test_file_stays_under_the_limit_with_many_vertices(tmp_path: Path):
    models = tmp_path / "models"
    for number in range(75):
        outline = wavy_outline(1_500_000 + 30_000 * (number % 10), 5_200_000 + 30_000 * (number // 10), 2000)  # fmt: skip
        write_mesh(models, f"basin{number:02d}", outline)
    destination = tmp_path / "outlines.geojson"
    assert outlines.write(models, destination) == 75
    assert destination.stat().st_size < 1_000_000
    drawn = features(destination)
    assert len(drawn) == 75
    # Simplified, but each still an outline of its basin.
    for feature in drawn:
        shape = in_metres(feature)
        assert shape.is_valid
        assert 0.9 * math.pi * 10_000**2 < shape.area < 1.1 * math.pi * 10_000**2


def test_simplified_outline_stays_close(tmp_path: Path):
    models = tmp_path / "models"
    outline = wavy_outline(1_570_000, 5_180_000, 2000)
    write_mesh(models, "basin", outline)
    destination = tmp_path / "outlines.geojson"
    outlines.write(models, destination)
    (feature,) = features(destination)
    assert shapely.hausdorff_distance(in_metres(feature), outline) < 500
    assert len(feature["geometry"]["coordinates"][0]) < 2000


def test_hole_in_an_outline_is_kept(tmp_path: Path):
    models = tmp_path / "models"
    ring = shapely.Point(1_570_000, 5_180_000).buffer(10_000)
    with_hole = ring.difference(shapely.Point(1_570_000, 5_180_000).buffer(3_000))
    write_mesh(models, "basin", with_hole)
    destination = tmp_path / "outlines.geojson"
    outlines.write(models, destination)
    (feature,) = features(destination)
    assert len(feature["geometry"]["coordinates"]) == 2


def test_mesh_without_an_outline_is_left_out(tmp_path: Path):
    models = tmp_path / "models"
    write_mesh(models, "tomography", None)
    write_mesh(models, "basin", wavy_outline(1_570_000, 5_180_000, 100))
    (models / "notes.txt").write_text("not a mesh")
    destination = tmp_path / "outlines.geojson"
    assert outlines.write(models, destination) == 1


def test_no_half_written_file_is_left_behind(tmp_path: Path):
    models = tmp_path / "models"
    write_mesh(models, "basin", wavy_outline(1_570_000, 5_180_000, 100))
    destination = tmp_path / "served" / "outlines.geojson"
    outlines.write(models, destination)
    assert [path.name for path in destination.parent.iterdir()] == ["outlines.geojson"]


def test_command_writes_for_the_data_folder(
    data_root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv("NZCVM_DATA_ROOT", str(data_root))
    destination = tmp_path / "outlines.geojson"
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "nzcvm_webapp.nzcvm_webapp_backend.outlines",
            destination,
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    assert "2 outlines" in result.stdout
    assert len(features(destination)) == 2
