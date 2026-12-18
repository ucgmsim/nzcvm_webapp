"""Requests: which are refused, and the engine's config for the others."""

import copy
import itertools
from pathlib import Path
from typing import Any

import pytest
from nzcvm.config.velocity_model import VelocityModelConfig
from nzcvm.velocity_model import VelocityModel

from nzcvm_webapp.nzcvm_webapp_backend import settings
from nzcvm_webapp.nzcvm_webapp_backend.model_request import (
    Refused,
    build_config,
    parse,
)
from tests.backend.requests_for_tests import emod3d, general, profiles, sw4


def config_of(body: dict[str, Any], root: Path) -> dict[str, Any]:
    return build_config(parse(body), root)


def layer_types(config: dict[str, Any]) -> list[str]:
    return [layer["type"] for layer in config["layers"]]


def without_none(value: Any) -> Any:  # any YAML value
    if isinstance(value, dict):
        return {k: without_none(v) for k, v in value.items() if v is not None}
    if isinstance(value, list):
        return [without_none(v) for v in value]
    return value


def strings(value: Any) -> list[str]:  # any config value
    if isinstance(value, dict):
        return [s for v in value.values() for s in strings(v)]
    if isinstance(value, list):
        return [s for v in value for s in strings(v)]
    return [value] if isinstance(value, str) else []


@pytest.mark.parametrize("body", [general(), emod3d(), sw4(), profiles()])
def test_start_values_are_accepted_and_the_engine_accepts_the_config(
    body: dict, data_root: Path
):
    config = config_of(body, data_root)
    VelocityModelConfig.from_dict(copy.deepcopy(config))


def test_sw4_start_values_give_the_teams_layers(data_root: Path):
    layers = config_of(sw4(), data_root)["layers"]
    as_the_team_writes_them = [
        {
            key: value.replace(str(data_root), "/nzcvm")
            if isinstance(value, str)
            else value
            for key, value in layer.items()
        }
        for layer in layers
    ]
    assert as_the_team_writes_them == without_none(settings.standard()["layers"])


def test_sw4_start_values_give_the_teams_half_hertz_grid(data_root: Path):
    grid = config_of(sw4(), data_root)["grid"]
    assert grid["type"] == "sw4"
    assert "decay" not in grid
    assert grid["refinements"] == {
        "fine": {"resolution": 200.0, "bottom": 3000.0},
        "medium": {"resolution": 400.0, "bottom": 25000.0},
        "coarse": {"resolution": 800.0, "bottom": 30000.0},
    }


def test_shallow_sw4_model_has_one_block(data_root: Path):
    grid = config_of(sw4(depth_km=2.0), data_root)["grid"]
    assert grid["refinements"] == {"fine": {"resolution": 200.0, "bottom": 2000.0}}


def test_sw4_model_that_ends_at_a_doubling_depth_has_no_empty_block(data_root: Path):
    grid = config_of(sw4(depth_km=25.0), data_root)["grid"]
    assert list(grid["refinements"]) == ["fine", "medium"]
    assert grid["refinements"]["medium"]["bottom"] == 25000.0


@pytest.mark.parametrize("body", [general(), emod3d(), profiles(), sw4(vs_floor=False)])
def test_floor_is_only_there_for_sw4_with_its_switch(body: dict, data_root: Path):
    clamp = config_of(body, data_root)["layers"][0]
    assert clamp["type"] == "clamp"
    assert "floors" not in clamp["clamps"]["vs"]


def test_floor_moves_with_the_first_doubling_depth(data_root: Path):
    config = config_of(sw4(doubling_depths_km=[5.0, 25.0]), data_root)
    assert config["layers"][0]["clamps"]["vs"]["floors"] == [
        {"elevation": 5000.0, "min": 1600.0}
    ]


def test_minimum_vs_is_the_requests(data_root: Path):
    config = config_of(general(min_vs=350.0), data_root)
    assert config["layers"][0]["clamps"]["vs"]["min"] == 350.0


def test_switched_off_steps_leave_their_layers_out(data_root: Path):
    config = config_of(general(taper=False, offshore=False, averaging=False), data_root)
    assert layer_types(config) == ["clamp", "query"]


def test_coastline_stays_while_a_step_needs_it(data_root: Path):
    config = config_of(general(offshore=False, averaging=False), data_root)
    assert layer_types(config) == ["clamp", "coastline", "ely", "query"]


def test_without_basins_only_the_tomography_is_queried(data_root: Path):
    assert config_of(general(), data_root)["layers"][-1]["model_globs"] == ["*.zarr"]
    config = config_of(general(basins=False), data_root)
    assert config["layers"][-1]["model_globs"] == ["ep2020.zarr"]


def test_general_grid_has_the_requests_extents_in_metres(data_root: Path):
    grid = config_of(general(), data_root)["grid"]
    assert grid["type"] == "regular"
    assert (grid["extent_x"], grid["extent_y"], grid["thickness"]) == (
        200000.0,
        200000.0,
        30000.0,
    )
    assert (grid["resolution_x"], grid["resolution_y"], grid["resolution_z"]) == (
        400.0,
        400.0,
        400.0,
    )
    assert grid["orientation"]["origin_lat"] == -43.6
    assert grid["orientation"]["crs"] == "EPSG:2193"


def test_emod3d_counts_come_from_extents_and_spacing(data_root: Path):
    grid = config_of(emod3d(), data_root)["grid"]
    assert (grid["nx"], grid["ny"], grid["nz"]) == (500, 500, 75)
    assert grid["resolution"] == 400.0
    assert grid["decay"] == {"type": "tapered"}


def test_profiles_have_the_sites_and_no_box(data_root: Path):
    grid = config_of(profiles(), data_root)["grid"]
    assert grid["type"] == "borehole"
    assert (grid["depth"], grid["resolution_z"]) == (1000.0, 10.0)
    assert grid["sites"][0] == {"longitude": 172.3, "latitude": -43.6, "site": "AAA"}
    assert "orientation" not in grid
    assert grid["projection"] == {"crs": "EPSG:2193"}


@pytest.mark.parametrize("body", [general(), emod3d(), sw4(), profiles()])
def test_every_path_is_under_the_data_root(body: dict, data_root: Path):
    paths = [s for s in strings(config_of(body, data_root)) if "/" in s]
    assert len(paths) >= 2
    assert all(path.startswith(f"{data_root}/") for path in paths)
    assert "/nzcvm/" not in str(paths) or str(data_root).startswith("/nzcvm")


def test_config_has_no_empty_value(data_root: Path):
    # TOML has no way to write one.
    def empty_values(value: Any) -> int:  # any config value
        if isinstance(value, dict):
            return sum(empty_values(v) for v in value.values())
        if isinstance(value, list):
            return sum(empty_values(v) for v in value)
        return value is None

    assert empty_values(config_of(sw4(), data_root)) == 0


@pytest.mark.parametrize(
    "key", ["surface", "model_path", "layers", "grid", "type", "OUTPUT_DIR"]
)
def test_unknown_key_is_refused(key: str):
    with pytest.raises(Refused) as refusal:
        parse(general(**{key: "/etc/passwd"}))
    assert refusal.value.field == key


@pytest.mark.parametrize(
    "key, value",
    [
        ("depth_km", "30"),
        ("depth_km", True),
        ("depth_km", None),
        ("depth_km", [30]),
        ("depth_km", {"a": 1}),
        ("depth_km", float("nan")),
        ("depth_km", float("inf")),
        ("depth_km", 1e400),
        # Python reads a long row of digits as a whole number of any size.
        ("depth_km", 10**400),
        ("depth_km", -(10**400)),
        ("depth_km", 0),
        ("depth_km", 1001),
        ("basins", "yes"),
        ("basins", 1),
        ("purpose", "everything"),
        ("purpose", ["general"]),
        ("format", "sfile"),
        ("format", 3),
        ("extent_x_km", 0),
        ("extent_y_km", 3001),
        ("origin_lat", 91),
        ("origin_lon", -181),
        ("rotation", 361),
        ("min_vs", -1),
        ("min_vs", 49),
        ("spacing_xy_m", 0.5),
    ],
)
def test_value_of_the_wrong_kind_is_refused(key: str, value: Any):
    with pytest.raises(Refused) as refusal:
        parse(general(**{key: value}))
    assert refusal.value.field == key
    assert str(refusal.value).endswith(".")


@pytest.mark.parametrize(
    "body, key",
    [
        (emod3d(topography="bulldozed"), "topography"),
        (emod3d(format="hdf5"), "format"),
        (sw4(doubling_depths_km=[25.0, 3.0]), "doubling_depths_km"),
        (sw4(doubling_depths_km=[3.0]), "doubling_depths_km"),
        (sw4(doubling_depths_km=[0.0, 3.0]), "doubling_depths_km"),
        (sw4(doubling_depths_km=[3.0, "x"]), "doubling_depths_km"),
        (sw4(doubling_depths_km=[3.0, 10**400]), "doubling_depths_km"),
        (sw4(doubling_depths_km=[10**400, 10**401]), "doubling_depths_km"),
        (
            profiles(sites=[{"longitude": 10**400, "latitude": -43.6, "site": "A"}]),
            "sites",
        ),
        (sw4(doubling_depths_km="3, 25"), "doubling_depths_km"),
        (sw4(vs_floor="on"), "vs_floor"),
        (profiles(depth_m=0), "depth_m"),
        (profiles(sites=[]), "sites"),
        (profiles(sites="AAA"), "sites"),
        (profiles(sites=[["AAA", 172.3, -43.6]]), "sites"),
        (profiles(sites=[{"longitude": 172.3, "latitude": -43.6}]), "sites"),
        (profiles(sites=[{"longitude": "x", "latitude": -43.6, "site": "A"}]), "sites"),
        (profiles(sites=[{"longitude": 172.3, "latitude": -91, "site": "A"}]), "sites"),
        (
            profiles(
                sites=[{"longitude": 172.3, "latitude": -43.6, "site": "A", "z": 1}]
            ),
            "sites",
        ),
    ],
)
def test_value_that_does_not_suit_its_purpose_is_refused(body: dict, key: str):
    with pytest.raises(Refused) as refusal:
        parse(body)
    assert refusal.value.field == key


@pytest.mark.parametrize("body", [None, [], "x", 3, True])
def test_body_that_is_no_object_is_refused(body: Any):
    with pytest.raises(Refused) as refusal:
        parse(body)
    assert refusal.value.field is None


@pytest.mark.parametrize(
    "key", ["purpose", "depth_km", "basins", "format", "origin_lat"]
)
def test_missing_key_is_refused(key: str):
    body = general()
    del body[key]
    with pytest.raises(Refused) as refusal:
        parse(body)
    assert refusal.value.field == key


def test_key_of_another_purpose_is_refused():
    with pytest.raises(Refused) as refusal:
        parse(general(sites=profiles()["sites"]))
    assert refusal.value.field == "sites"
    with pytest.raises(Refused) as refusal:
        parse(profiles(extent_x_km=20.0))
    assert refusal.value.field == "extent_x_km"


@pytest.mark.parametrize("name", ["a;b", "", "x" * 41, "a b", "../x", 7, None, "é"])
def test_site_name_with_other_characters_is_refused(name: Any):
    with pytest.raises(Refused) as refusal:
        parse(profiles(sites=[{"longitude": 172.3, "latitude": -43.6, "site": name}]))
    assert refusal.value.field == "sites"


def test_2000_sites_are_accepted_and_2001_are_refused():
    def sites(number: int) -> list[dict]:
        return [
            {"longitude": 172.3, "latitude": -43.6, "site": f"S{index}"}
            for index in range(number)
        ]

    assert len(parse(profiles(sites=sites(2000))).sites) == 2000
    with pytest.raises(Refused) as refusal:
        parse(profiles(sites=sites(2001)))
    assert refusal.value.field == "sites"
    assert "2000" in str(refusal.value)


@pytest.mark.parametrize(
    "body, key",
    [
        (general(depth_km=1.0, spacing_z_m=1001.0), "spacing_z_m"),
        (general(extent_x_km=1.0, spacing_xy_m=1001.0), "spacing_xy_m"),
        (emod3d(depth_km=1.0, spacing_m=1001.0), "spacing_m"),
        (sw4(depth_km=0.1, finest_spacing_m=200.0), "finest_spacing_m"),
        (profiles(depth_m=5.0, spacing_z_m=10.0), "spacing_z_m"),
    ],
)
def test_spacing_larger_than_what_it_divides_is_refused(body: dict, key: str):
    with pytest.raises(Refused) as refusal:
        parse(body)
    assert refusal.value.field == key


def test_whole_numbers_are_accepted_as_numbers():
    request = parse(general(depth_km=30, extent_x_km=200, min_vs=500))
    assert (request.depth_km, request.extent_x_km) == (30.0, 200.0)


def test_rotation_turns_the_box_clockwise(data_root: Path):
    body = general(
        extent_x_km=24.0,
        extent_y_km=12.0,
        rotation=30.0,
        depth_km=2.0,
        spacing_xy_m=1000.0,
        spacing_z_m=200.0,
    )
    config = config_of(body, data_root)
    model = VelocityModel.from_config(
        VelocityModelConfig.from_dict(copy.deepcopy(config))
    )
    assert bearing_of_the_long_side(model.geometry) == pytest.approx(120.0, abs=1.0)


def bearing_of_the_long_side(footprint: Any) -> float:  # a shapely polygon
    """Return the long side's direction, clockwise from north, from 0 to 180."""
    import math

    import pyproj

    corners = list(footprint.minimum_rotated_rectangle.exterior.coords)
    sides = list(itertools.pairwise(corners))
    start, end = max(sides, key=lambda side: math.dist(*side))
    to_degrees = pyproj.Transformer.from_crs(settings.CRS, "EPSG:4326", always_xy=True)
    (lon1, lat1), (lon2, lat2) = (
        to_degrees.transform(*point) for point in (start, end)
    )
    forward, _, _ = pyproj.Geod(ellps="WGS84").inv(lon1, lat1, lon2, lat2)
    return forward % 180
