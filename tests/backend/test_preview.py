"""What a request's model will be, compared with what the engine then writes."""

import subprocess
import time
from pathlib import Path
from typing import Any

import h5py
import numpy as np
import pyproj
import pytest
import shapely
import tomli_w
from nzcvm.config.velocity_model import VelocityModelConfig
from nzcvm.velocity_model import VelocityModel

from nzcvm_webapp.nzcvm_webapp_backend import model_output, preview, settings
from nzcvm_webapp.nzcvm_webapp_backend.model_request import (
    ENGINE_FORMATS,
    OUTPUT_NAMES,
    Refused,
    build_config,
    parse,
)
from tests.backend.requests_for_tests import (
    small_emod3d,
    small_general,
    small_profiles,
    small_sw4,
)

TO_METRES = pyproj.Transformer.from_crs("EPSG:4326", settings.CRS, always_xy=True)


@pytest.fixture(autouse=True)
def test_data(data_root: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("NZCVM_DATA_ROOT", str(data_root))
    monkeypatch.setenv("NZCVM_DATA_TAG", "v0.test")
    return data_root


def generate(config_text: str, output: Path, output_format: str, cwd: Path) -> Path:
    """Run the engine on a config, as a run does."""
    config = output.parent / f"{output.name}.toml"
    config.write_text(config_text)
    subprocess.run(
        [
            "nzcvm",
            "generate",
            config,
            output,
            "--format",
            ENGINE_FORMATS[output_format],
        ],
        check=True,
        cwd=cwd,
        capture_output=True,
    )
    return output


def generated(body: dict[str, Any], folder: Path, root: Path) -> Path:
    config = build_config(parse(body), root)
    output = folder / OUTPUT_NAMES[body["format"]]
    return generate(tomli_w.dumps(config), output, body["format"], folder)


@pytest.mark.parametrize(
    "body",
    [
        small_general("hdf5"),
        small_general("zarr"),
        small_emod3d(),
        small_sw4(),
        small_profiles(),
    ],
    ids=["hdf5", "zarr", "emod3d", "sfile", "csv"],
)
def test_generated_model_has_the_previewed_grids_and_size(
    body: dict, tmp_path: Path, test_data: Path
):
    seen = preview.preview(parse(body))
    written = model_output.describe(
        generated(body, tmp_path, test_data), body["format"]
    )
    dimensions = [[grid["nx"], grid["ny"], grid["nz"]] for grid in seen.grids]
    assert written.points == seen.points
    assert written.points == sum(nx * ny * nz for nx, ny, nz in dimensions)
    if body["format"] in ("hdf5", "zarr", "sfile"):
        assert written.grids == dimensions
    assert 0.9 * written.bytes <= seen.bytes
    if body["format"] != "zarr":
        assert seen.bytes <= 1.5 * written.bytes


def test_small_general_grid_is_previewed_exactly():
    seen = preview.preview(parse(small_general()))
    assert seen.grids == [{"name": "grid", "nx": 21, "ny": 17, "nz": 11}]
    assert seen.points == 3927
    assert seen.seconds >= 10


def test_two_sw4_blocks_are_previewed_finest_first():
    seen = preview.preview(parse(small_sw4()))
    assert [grid["name"] for grid in seen.grids] == ["fine", "medium"]
    assert seen.grids[0]["nx"] > seen.grids[1]["nx"]


def test_downloaded_config_reproduces_the_model(tmp_path: Path, test_data: Path):
    body = small_general()
    seen = preview.preview(parse(body))
    (tmp_path / "one").mkdir()
    (tmp_path / "two").mkdir()
    ours = generated(body, tmp_path / "one", test_data)
    # A user runs it in a folder that holds the release's data.
    theirs = generate(seen.config, tmp_path / "two" / "model.h5", "hdf5", test_data)
    with h5py.File(ours) as one, h5py.File(theirs) as two:
        for name in ("vp", "vs", "rho", "qp", "qs"):
            np.testing.assert_array_equal(
                one[f"qualities/grid/{name}"][...], two[f"qualities/grid/{name}"][...]
            )
        np.testing.assert_array_equal(
            one["grids/grid/z"][...], two["grids/grid/z"][...]
        )


@pytest.mark.parametrize("body", [small_general(), small_sw4(), small_profiles()])
def test_downloaded_config_has_no_path_of_this_computer(body: dict, test_data: Path):
    config = preview.preview(parse(body)).config
    assert str(test_data) not in config
    assert 'surface = "./resources/dem.zarr"' in config
    assert 'model_path = "./models"' in config


def test_downloaded_config_names_the_engine_and_the_data():
    top = preview.preview(parse(small_general())).config.splitlines()[:6]
    assert all(line.startswith("#") for line in top[:3])
    assert f"nzcvm {settings.engine_version()}" in "\n".join(top)
    assert "v0.test" in "\n".join(top)


def engine_footprint(body: dict, root: Path) -> shapely.Polygon:
    config = build_config(parse(body), root)
    return VelocityModel.from_config(VelocityModelConfig.from_dict(config)).geometry


def test_footprint_is_the_engines(test_data: Path):
    body = small_general(rotation=30.0)
    footprint = preview.preview(parse(body)).footprint
    assert footprint[0] == footprint[-1]
    engine = engine_footprint(body, test_data)
    drawn = shapely.Polygon([TO_METRES.transform(*corner) for corner in footprint])
    # The same shape, to a metre.
    assert drawn.symmetric_difference(engine).area < engine.length * 1.0
    for corner in engine.exterior.coords:
        assert drawn.exterior.distance(shapely.Point(corner)) < 0.5


def test_generated_grid_lies_within_one_cell_of_the_footprint(
    tmp_path: Path, test_data: Path
):
    body = small_general(rotation=30.0)
    footprint = preview.preview(parse(body)).footprint
    edge = shapely.LinearRing([TO_METRES.transform(*corner) for corner in footprint])
    with h5py.File(generated(body, tmp_path, test_data)) as model:
        x, y = model["grids/grid/x"][:, :, 0], model["grids/grid/y"][:, :, 0]
    outermost = np.ones(x.shape, dtype=bool)
    outermost[1:-1, 1:-1] = False
    spacing = body["spacing_xy_m"]
    distances = [
        edge.distance(shapely.Point(px, py))
        for px, py in zip(x[outermost], y[outermost], strict=True)
    ]
    # The output's coordinates are 4-byte numbers: a metre is their precision.
    assert max(distances) <= spacing + 1.0
    inside = shapely.Polygon(edge).buffer(1.0)
    assert all(
        inside.contains(shapely.Point(px, py))
        for px, py in zip(x.ravel(), y.ravel(), strict=True)
    )


def test_profiles_have_no_footprint():
    assert preview.preview(parse(small_profiles())).footprint is None


def test_extent_is_a_closed_ring_around_the_test_data():
    ring = preview.extent()
    assert ring[0] == ring[-1]
    assert shapely.Polygon(ring).contains(shapely.Point(172.3, -43.6))
    assert not shapely.Polygon(ring).contains(shapely.Point(175.0, -41.0))


def test_ring_across_the_date_line_does_not_jump():
    # 200 km around a point east of 180°, in the projection's metres.
    east = shapely.box(2_150_000.0, 5_100_000.0, 2_350_000.0, 5_300_000.0)
    longitudes = [longitude for longitude, _ in preview._ring(east)]
    assert max(longitudes) - min(longitudes) < 5
    assert min(longitudes) > 175 and max(longitudes) > 180


def edge_of_the_extent() -> tuple[float, float]:
    """Return a point that is 3 km inside the extent's first corner."""
    ring = shapely.Polygon(
        [TO_METRES.transform(*corner) for corner in preview.extent()]
    )
    corner = shapely.Point(ring.exterior.coords[0])
    inside = shapely.shortest_line(corner, ring.centroid).interpolate(3000.0)
    to_degrees = pyproj.Transformer.from_crs(settings.CRS, "EPSG:4326", always_xy=True)
    return to_degrees.transform(inside.x, inside.y)


def test_box_with_one_corner_outside_the_extent_is_refused():
    lon, lat = edge_of_the_extent()
    small = {
        "origin_lon": lon,
        "origin_lat": lat,
        "extent_x_km": 2.0,
        "extent_y_km": 2.0,
    }
    assert preview.preview(parse(small_general(**small))).points > 0
    # The same centre, but a long box whose end leaves the extent.
    long_box = small | {"extent_x_km": 12.0, "extent_y_km": 2.0}
    refusals = 0
    for rotation in (0.0, 45.0, 90.0, 135.0):
        try:
            preview.preview(parse(small_general(**long_box, rotation=rotation)))
        except Refused as refusal:
            refusals += 1
            assert refusal.field == "origin_lat"
            assert "extent" in str(refusal)
    assert refusals >= 1


def test_box_far_from_the_data_is_refused():
    with pytest.raises(Refused) as refusal:
        preview.preview(parse(small_general(origin_lat=0.0, origin_lon=0.0)))
    assert refusal.value.field == "origin_lat"


def test_site_outside_the_extent_is_refused():
    sites = [
        {"longitude": 172.3, "latitude": -43.6, "site": "INSIDE"},
        {"longitude": 178.0, "latitude": -38.0, "site": "FAR_AWAY"},
    ]
    with pytest.raises(Refused) as refusal:
        preview.preview(parse(small_profiles(sites=sites)))
    assert refusal.value.field == "sites"
    assert "FAR_AWAY" in str(refusal.value)
    assert "INSIDE" not in str(refusal.value)


@pytest.mark.parametrize(
    "body, field",
    [
        # The test data's tomography ends 30 km down.
        (small_general(depth_km=30.0, spacing_z_m=1000.0), "depth_km"),
        (small_general(depth_km=29.5, spacing_z_m=1000.0), "depth_km"),
        (small_emod3d(depth_km=40.0, spacing_m=500.0), "depth_km"),
        (small_sw4(depth_km=30.0), "depth_km"),
        (small_profiles(depth_m=31_000.0, spacing_z_m=500.0), "depth_m"),
    ],
)
def test_model_that_reaches_below_the_tomography_is_refused(body: dict, field: str):
    """Below it the engine has nothing, and would fill in the lowest Vs it may."""
    with pytest.raises(Refused) as refusal:
        preview.preview(parse(body))
    assert refusal.value.field == field
    assert "30 km" in str(refusal.value)
    assert "tomography" in str(refusal.value)


def test_model_that_ends_a_cell_above_the_tomographys_bottom_is_accepted():
    seen = preview.preview(parse(small_general(depth_km=29.0, spacing_z_m=1000.0)))
    assert seen.grids[0]["nz"] == 30


def test_model_over_the_limit_is_refused(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "MAX_MODEL_BYTES", 100_000)
    with pytest.raises(Refused) as refusal:
        preview.preview(parse(small_general()))
    assert refusal.value.field is None
    assert "MB" in str(refusal.value) or "GB" in str(refusal.value)


def test_absurd_grid_is_refused_without_asking_the_engine():
    # 3 x 10^15 points: building this grid would not end.
    body = small_general(
        extent_x_km=3000.0, extent_y_km=3000.0, depth_km=1000.0,
        spacing_xy_m=1.0, spacing_z_m=1.0, origin_lat=-43.6, origin_lon=172.3,
    )  # fmt: skip
    started = time.monotonic()
    with pytest.raises(Refused) as refusal:
        preview.preview(parse(body))
    assert time.monotonic() - started < 1
    assert "GB" in str(refusal.value)


def test_preview_takes_under_two_seconds():
    preview.preview(parse(small_general()))
    started = time.monotonic()
    for body in (small_general(), small_emod3d(), small_sw4(), small_profiles()):
        preview.preview(parse(body))
    assert time.monotonic() - started < 2


@pytest.mark.parametrize(
    "points, measured",
    [(2_604_876, 13.3), (19_076_076, 34.7), (45_684_081, 71.5)],
)
def test_time_estimate_covers_what_was_measured(points: int, measured: float):
    """Measured on a workstation, which is faster than Mantle."""
    assert 1.2 * measured <= preview.run_seconds(points) <= 2.5 * measured


def test_preview_as_json_has_what_the_page_needs():
    answer = preview.as_json(preview.preview(parse(small_general())))
    assert set(answer) == {"grids", "points", "bytes", "seconds", "footprint", "config"}
    assert answer["grids"][0] == {"name": "grid", "nx": 21, "ny": 17, "nz": 11}
