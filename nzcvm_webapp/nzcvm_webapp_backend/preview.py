"""What a request's model will be: its grids, size, footprint and configuration.

The numbers come from the engine itself, which builds a grid without
generating anything, so the page never shows a grid that the engine would not
write.
"""

import copy
import dataclasses
import functools
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import pyproj
import shapely
import tomli_w
import zarr
from nzcvm.config.velocity_model import VelocityModelConfig
from nzcvm.velocity_model import VelocityModel

from nzcvm_webapp.nzcvm_webapp_backend import settings
from nzcvm_webapp.nzcvm_webapp_backend.model_request import (
    ENGINE_FORMATS,
    OUTPUT_NAMES,
    ModelRequest,
    Refused,
    build_config,
)

# The size of an output, measured on models of 4 thousand to 9 million points.
# HDF5 and Zarr hold ten 4-byte numbers for each point; the Zarr store is
# compressed, by an amount that depends on the model, so its size here is the
# most it can be. An sfile's size varies with the shape of its blocks.
BYTES_PER_POINT = {"hdf5": 40, "zarr": 40, "emod3d": 12, "sfile": 28, "csv": 120}
BYTES_BESIDES = {
    "hdf5": 30_000,
    "zarr": 30_000,
    "emod3d": 0,
    "sfile": 64_000,
    "csv": 200,
}

# How long a run takes, from the request until its zip is ready. The engine
# loads its models before it generates anything, and most of a large run is the
# zipping. Measured in the backend's container on a workstation, with 8 threads:
# 13 s for 2.6 million points, 35 s for 19 million, 71 s for 46 million, which
# is 9.8 s and 1.35e-6 s a point. Mantle is about half as fast again.
START_UP_SECONDS = 15
SECONDS_PER_POINT = 2e-6

# A straight side in the grid's projection is a curve on a map. The footprint
# has this many points along each side.
PARTS_OF_A_SIDE = 8
TO_DEGREES = pyproj.Transformer.from_crs(settings.CRS, "EPSG:4326", always_xy=True)
TO_METRES = pyproj.Transformer.from_crs("EPSG:4326", settings.CRS, always_xy=True)


@dataclass(frozen=True)
class Preview:
    """What a request's model will be.

    ``grids`` has a name and the points along x, y and z for each grid.
    ``bytes`` is the size of the engine's output before it is zipped.
    ``footprint`` is a closed ring of [longitude, latitude], or None for
    profiles. ``config`` is the configuration for the user, as TOML.
    """

    grids: list[dict[str, Any]]
    points: int
    bytes: int
    seconds: int
    footprint: list[list[float]] | None
    config: str


def preview(request: ModelRequest) -> Preview:
    """Tell what the engine will write for a request.

    Parameters
    ----------
    request : ModelRequest
        The request.

    Returns
    -------
    Preview
        The model's grids, size, time, footprint and configuration.

    Raises
    ------
    Refused
        If the model would lie outside the tomography's extent or be larger
        than the site generates.
    """
    root = settings.data_root()
    # The engine must not be asked about a grid of 10^15 points. This count is
    # arithmetic, and can be well under the engine's own for an SW4 grid under
    # high ground; the engine's count decides, below.
    _check_size(request, _rough_points(request), 2 * settings.MAX_MODEL_BYTES)
    _check_place(request, root)
    config = build_config(request, root)
    try:
        model = VelocityModel.from_config(
            VelocityModelConfig.from_dict(copy.deepcopy(config))
        )
        grids = [
            {
                "name": name,
                "nx": node.dataset.sizes["i"],
                "ny": node.dataset.sizes["j"],
                "nz": node.dataset.sizes["k"],
            }
            for name, node in model.to_datatree()["grids"].children.items()
        ]
        footprint = None if request.purpose == "profiles" else model.geometry
    except (ValueError, KeyError, IndexError, ArithmeticError) as error:
        raise Refused(f"The engine cannot build this grid: {error}") from error

    if footprint is not None and not footprint.within(_tomography(root)):
        raise Refused(
            "The area reaches beyond the extent of the tomography model. "
            "Move it or make it smaller.",
            "origin_lat",
        )
    points = sum(grid["nx"] * grid["ny"] * grid["nz"] for grid in grids)
    return Preview(
        grids=grids,
        points=points,
        bytes=_check_size(request, points, settings.MAX_MODEL_BYTES),
        seconds=run_seconds(points),
        footprint=None if footprint is None else _ring(footprint),
        config=download_config(config, root, request.format),
    )


def run_seconds(points: int) -> int:
    """Return about how long a run of so many points takes, on Mantle."""
    return math.ceil(START_UP_SECONDS + SECONDS_PER_POINT * points)


def as_json(seen: Preview) -> dict[str, Any]:
    """Return a preview as the page gets it."""
    return dataclasses.asdict(seen)


def extent() -> list[list[float]]:
    """Return the tomography's extent as a closed ring of [longitude, latitude]."""
    return _ring(_tomography(settings.data_root()))


def download_config(
    config: dict[str, Any], root: Path, output_format: str | None = None
) -> str:
    """Write a configuration for a user to run.

    Parameters
    ----------
    config : dict[str, Any]
        A configuration with paths under ``root``.
    root : Path
        The data folder that the configuration was built for.
    output_format : str | None
        The request's format, to say how the output is named.

    Returns
    -------
    str
        TOML with paths that start at the folder which holds a release's
        ``models`` and ``resources``, under a comment that names the release.
    """
    output = OUTPUT_NAMES.get(output_format, "OUTPUT")
    form = f" --format {ENGINE_FORMATS[output_format]}" if output_format else ""
    lines = [
        f"# Made by the NZCVM web app for nzcvm {settings.engine_version()},",
        f"# with the data of release {settings.data_tag()} of ucgmsim/nzcvm.",
        "# To generate the same model, run this in a folder that holds that",
        "# release's `models` and `resources`:",
        f"#   nzcvm generate nzcvm.toml {output}{form}",
        "",
    ]
    return "\n".join(lines) + tomli_w.dumps(_relative(config, f"{root}/"))


def _relative(value: Any, prefix: str) -> Any:  # any config value
    """Return a configuration with the paths under a folder written from it."""
    if isinstance(value, dict):
        return {key: _relative(item, prefix) for key, item in value.items()}
    if isinstance(value, list):
        return [_relative(item, prefix) for item in value]
    if isinstance(value, str) and value.startswith(prefix):
        return f"./{value.removeprefix(prefix)}"
    return value


def _rough_points(request: ModelRequest) -> float:
    """Return about how many points a request's grids have, by arithmetic."""
    if request.purpose == "profiles":
        return len(request.sites) * (request.depth_m / request.spacing_z_m + 1)
    extent_x, extent_y = 1000 * request.extent_x_km, 1000 * request.extent_y_km
    depth = 1000 * request.depth_km

    def block(spacing_xy: float, thickness: float, spacing_z: float) -> float:
        across = (extent_x / spacing_xy + 1) * (extent_y / spacing_xy + 1)
        return across * (thickness / spacing_z + 1)

    if request.purpose == "general":
        return block(request.spacing_xy_m, depth, request.spacing_z_m)
    if request.purpose == "emod3d":
        return block(request.spacing_m, depth, request.spacing_m)
    points, top, spacing = 0.0, 0.0, request.finest_spacing_m
    for doubling in (*request.doubling_depths_km, math.inf):
        bottom = min(1000 * doubling, depth)
        if bottom > top:
            points += block(spacing, bottom - top, spacing)
        top, spacing = bottom, 2 * spacing
    return points


def _check_size(request: ModelRequest, points: float, most: int) -> int:
    """Return the size of a model with so many points, if it is not too large."""
    per_point = BYTES_PER_POINT[request.format]
    if request.format == "csv":
        # Each row repeats its site's name.
        per_point += max(len(name) for _, _, name in request.sites)
    size = points * per_point + BYTES_BESIDES[request.format]
    if size > most:
        raise Refused(
            f"The model would be about {_size_text(size)}. The largest that this "
            f"site generates is {_size_text(settings.MAX_MODEL_BYTES)}. Use a "
            "smaller area or a larger spacing."
        )
    return int(size)


def _size_text(size: float) -> str:
    """Return a size in the unit that suits it."""
    if size >= 1e15:
        return f"{size / 1e9:.1e} GB"
    if size >= 1e9:
        return f"{size / 1e9:.3g} GB"
    return f"{size / 1e6:.3g} MB"


def _check_place(request: ModelRequest, root: Path) -> None:
    """Refuse a request that leaves the tomography, at its centre, sites or bottom."""
    _check_depth(request, root)
    tomography = _tomography(root)
    if request.purpose == "profiles":
        outside = [
            name
            for longitude, latitude, name in request.sites
            if not _contains(tomography, longitude, latitude)
        ]
        if outside:
            shown = ", ".join(outside[:5]) + (" and others" if outside[5:] else "")
            raise Refused(
                f"These sites lie outside the extent of the tomography model: {shown}.",
                "sites",
            )
    elif not _contains(tomography, request.origin_lon, request.origin_lat):
        raise Refused(
            "The area lies outside the extent of the tomography model.", "origin_lat"
        )


def _check_depth(request: ModelRequest, root: Path) -> None:
    """Refuse a model that reaches below the tomography.

    The engine has nothing below it, and would fill those levels with the
    lowest Vs that it may. The deepest cell must lie above the bottom as a
    whole, because depth averaging samples all of it.
    """
    bottom = _tomography_bottom(root)
    if request.purpose == "profiles":
        key, depth, spacing = "depth_m", request.depth_m, request.spacing_z_m
    else:
        key, depth = "depth_km", 1000 * request.depth_km
        spacing = {
            "general": request.spacing_z_m,
            "emod3d": request.spacing_m,
            # The deepest of the three blocks, at most.
            "sw4": 4 * (request.finest_spacing_m or 0),
        }[request.purpose]
    # The mesh's numbers are 4-byte floats: a metre is their precision here.
    if depth + spacing > bottom + 1:
        raise Refused(
            f"The model would reach below the tomography model, which ends "
            f"{bottom / 1000:g} km down. Make it shallower, so that its deepest "
            "cell ends above that.",
            key,
        )


@functools.cache
def _tomography_bottom(root: Path) -> float:
    """Return how far down the tomography model reaches, in metres."""
    mesh = zarr.open_group(root / "models" / settings.TOMOGRAPHY, mode="r")
    # The mesh's box in the projection: west, south, top, east, north, bottom.
    return float(mesh.attrs["aabb"][5])


def _contains(area: shapely.Polygon, longitude: float, latitude: float) -> bool:
    """Tell whether a place on the earth is inside an area of the projection."""
    x, y = TO_METRES.transform(longitude, latitude)
    return math.isfinite(x) and math.isfinite(y) and area.contains(shapely.Point(x, y))


@functools.cache
def _tomography(root: Path) -> shapely.Polygon:
    """Return the area that the tomography model covers, in the projection.

    The mesh's vertices are in a frame of their own, in which the model is a
    box. The mesh's ``transform`` leads from the projection into that frame.
    """
    mesh = zarr.open_group(root / "models" / settings.TOMOGRAPHY, mode="r")
    x, y = mesh["x"][:], mesh["y"][:]
    corners = np.array(
        [
            [x.min(), y.min(), 0.0, 1.0],
            [x.max(), y.min(), 0.0, 1.0],
            [x.max(), y.max(), 0.0, 1.0],
            [x.min(), y.max(), 0.0, 1.0],
        ]
    )
    transform = mesh.attrs.get("transform")
    if transform is not None:
        # The engine multiplies a row [x, y, z, 1] by the transform.
        corners = corners @ np.linalg.inv(np.array(transform, dtype=float))
    return shapely.Polygon(corners[:, :2])


def _ring(area: shapely.Polygon) -> list[list[float]]:
    """Return an area's outline as a closed ring of [longitude, latitude]."""
    longest = max(
        math.dist(start, end)
        for start, end in zip(
            area.exterior.coords, area.exterior.coords[1:], strict=False
        )
    )
    outline = area.exterior.segmentize(longest / PARTS_OF_A_SIDE)
    ring = [TO_DEGREES.transform(x, y) for x, y in outline.coords]
    longitudes = [longitude for longitude, _ in ring]
    if max(longitudes) - min(longitudes) > 180:
        # The area lies across 180°. A map draws it in one piece if its
        # longitudes go on past 180.
        ring = [(longitude % 360, latitude) for longitude, latitude in ring]
    return [[round(longitude, 6), round(latitude, 6)] for longitude, latitude in ring]
