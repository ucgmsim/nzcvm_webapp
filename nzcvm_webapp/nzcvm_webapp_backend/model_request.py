"""A request for a model: checked, and turned into the engine's configuration.

The engine opens every path that its configuration names, and a layer's type
can name a plugin. So nothing of a request goes into a configuration as it
came: a request has a fixed set of keys, each with a kind and a range, and the
configuration is built here from the team's standard settings.
"""

import copy
import math
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from mashumaro.exceptions import (
    ExtraKeysError,
    InvalidFieldValue,
    MissingDiscriminatorError,
    MissingField,
)
from nzcvm.config.velocity_model import VelocityModelConfig

from nzcvm_webapp.nzcvm_webapp_backend import settings

# The name of the engine's output inside a run's output folder.
OUTPUT_NAMES = {
    "hdf5": "model.h5",
    "zarr": "model.zarr",
    "emod3d": "emod3d",
    "sfile": "model.sfile",
    "csv": "profiles.csv",
}
# What the engine calls each output.
ENGINE_FORMATS = {
    "hdf5": "netcdf",
    "zarr": "zarr",
    "emod3d": "emod3d",
    "sfile": "sfile",
    "csv": "csv",
}
FORMATS = {
    "general": ("hdf5", "zarr"),
    "emod3d": ("emod3d",),
    "sw4": ("sfile",),
    "profiles": ("csv",),
}
TOPOGRAPHIES = ("tapered", "squashed")
SITE_NAME = re.compile(r"[A-Za-z0-9_.-]{1,40}")
# The team's floor for SW4: with it, a grid twice as coarse still has eight
# points per wavelength below the first doubling depth.
FLOOR_VS = 1600.0

# For each number: what the form calls it, its unit, and its range.
NUMBERS: dict[str, tuple[str, str, float, float]] = {
    "origin_lat": ("Origin latitude", "°", -90.0, 90.0),
    "origin_lon": ("Origin longitude", "°", -180.0, 180.0),
    "rotation": ("Rotation", "°", -360.0, 360.0),
    "extent_x_km": ("Extent X", "km", 1.0, 3000.0),
    "extent_y_km": ("Extent Y", "km", 1.0, 3000.0),
    "depth_km": ("Depth", "km", 0.1, 1000.0),
    "spacing_xy_m": ("X-Y spacing", "m", 1.0, 100000.0),
    "spacing_z_m": ("Z spacing", "m", 1.0, 100000.0),
    "spacing_m": ("Spacing", "m", 1.0, 100000.0),
    "finest_spacing_m": ("Finest spacing", "m", 1.0, 100000.0),
    "depth_m": ("Depth", "m", 1.0, 100000.0),
    "min_vs": ("Minimum Vs", "m/s", 50.0, 5000.0),
}
SWITCHES = {
    "basins": "Basins",
    "taper": "Near-surface taper",
    "offshore": "Offshore profile",
    "averaging": "Depth averaging",
    "vs_floor": "The Vs floor",
}
AREA_KEYS = ("origin_lat", "origin_lon", "rotation", "extent_x_km", "extent_y_km")
SHARED_KEYS = ("basins", "min_vs", "taper", "offshore", "averaging", "format")
KEYS = {
    "general": (*AREA_KEYS, "depth_km", "spacing_xy_m", "spacing_z_m"),
    "emod3d": (*AREA_KEYS, "depth_km", "spacing_m", "topography"),
    "sw4": (
        *AREA_KEYS,
        "depth_km",
        "finest_spacing_m",
        "doubling_depths_km",
        "vs_floor",
    ),
    "profiles": ("depth_m", "spacing_z_m", "sites"),
}
PURPOSE_NAMES = {
    "general": "a general grid",
    "emod3d": "an EMOD3D model",
    "sw4": "an SW4 model",
    "profiles": "profiles at sites",
}


class Refused(ValueError):  # noqa: N818 # it is an answer to a user, not a fault
    """A request that the app does not carry out.

    Parameters
    ----------
    message : str
        A sentence for the user.
    field : str | None
        The request's key that the sentence is about, if it is about one.
    """

    def __init__(self, message: str, field: str | None = None) -> None:
        """Keep the sentence and the key that it is about."""
        super().__init__(message)
        self.field = field


@dataclass(frozen=True)
class ModelRequest:
    """A checked request. A key that the purpose does not have is None."""

    purpose: str
    basins: bool
    min_vs: float
    taper: bool
    offshore: bool
    averaging: bool
    format: str
    origin_lat: float | None = None
    origin_lon: float | None = None
    rotation: float | None = None
    extent_x_km: float | None = None
    extent_y_km: float | None = None
    depth_km: float | None = None
    spacing_xy_m: float | None = None
    spacing_z_m: float | None = None
    spacing_m: float | None = None
    topography: str | None = None
    finest_spacing_m: float | None = None
    doubling_depths_km: tuple[float, float] | None = None
    vs_floor: bool | None = None
    depth_m: float | None = None
    sites: tuple[tuple[float, float, str], ...] | None = None


def parse(body: object) -> ModelRequest:
    """Check a request.

    Parameters
    ----------
    body : object
        The request's JSON, parsed.

    Returns
    -------
    ModelRequest
        The request, with every number as a float.

    Raises
    ------
    Refused
        If the request is not an object with exactly the keys of its purpose,
        each of the right kind and in its range.
    """
    if not isinstance(body, dict):
        raise Refused("The request must be a JSON object.")
    purpose = body.get("purpose")
    if "purpose" not in body:
        raise Refused("The request does not say what the model is for.", "purpose")
    if not isinstance(purpose, str) or purpose not in KEYS:
        raise Refused(
            "The purpose must be general, emod3d, sw4 or profiles.", "purpose"
        )
    wanted = ("purpose", *KEYS[purpose], *SHARED_KEYS)
    for key in body:
        if key not in wanted:
            raise Refused(
                f"'{key}' is not a setting of {PURPOSE_NAMES[purpose]}.", str(key)
            )
    for key in wanted:
        if key not in body:
            raise Refused(f"The request has no '{key}'.", key)

    values: dict[str, Any] = {"purpose": purpose}
    for key in wanted[1:]:
        value = body[key]
        if key in NUMBERS:
            values[key] = _number(key, value)
        elif key in SWITCHES:
            if not isinstance(value, bool):
                raise Refused(f"{SWITCHES[key]} must be on or off.", key)
            values[key] = value
        elif key == "format":
            values[key] = _choice(key, value, FORMATS[purpose], "The output")
        elif key == "topography":
            values[key] = _choice(key, value, TOPOGRAPHIES, "The topography")
        elif key == "doubling_depths_km":
            values[key] = _doubling_depths(value)
        else:
            values[key] = _sites(value)
    request = ModelRequest(**values)
    _check_spacings(request)
    return request


def _in_range(value: object, lowest: float, highest: float) -> bool:
    """Tell whether a value from JSON is a number between two others.

    A boolean is an integer in Python, JSON can hold infinity, and a long row
    of digits is a whole number too large to be turned into a float.
    """
    if isinstance(value, bool) or not isinstance(value, int | float):
        return False
    if isinstance(value, float) and not math.isfinite(value):
        return False
    return lowest <= value <= highest


def _number(key: str, value: object) -> float:
    """Return a request's number, if it is one and in its range."""
    name, unit, lowest, highest = NUMBERS[key]
    if not _in_range(value, lowest, highest):
        raise Refused(
            f"{name} must be a number from {lowest:g} to {highest:g} {unit}.", key
        )
    return float(value)


def _choice(key: str, value: object, choices: tuple[str, ...], name: str) -> str:
    """Return a request's choice, if it is one of the choices."""
    if not isinstance(value, str) or value not in choices:
        raise Refused(f"{name} must be {' or '.join(choices)}.", key)
    return value


def _doubling_depths(value: object) -> tuple[float, float]:
    """Return the two depths at which an SW4 grid's spacing doubles."""
    key = "doubling_depths_km"
    sentence = "The doubling depths must be two rising depths over 0 km."
    if not isinstance(value, list) or len(value) != 2:
        raise Refused(sentence, key)
    deepest = NUMBERS["depth_km"][3]
    if not all(_in_range(depth, 0, deepest) for depth in value):
        raise Refused(sentence, key)
    first, second = (float(depth) for depth in value)
    if not 0 < first < second:
        raise Refused(sentence, key)
    return first, second


def _sites(value: object) -> tuple[tuple[float, float, str], ...]:
    """Return the sites of a request for profiles."""
    key = "sites"
    if not isinstance(value, list) or not value:
        raise Refused("Upload a file of sites first.", key)
    if len(value) > settings.MAX_SITES:
        raise Refused(
            f"There are {len(value)} sites. The most is {settings.MAX_SITES}.", key
        )
    sites = []
    for number, site in enumerate(value, start=1):
        if not isinstance(site, dict) or set(site) != {"longitude", "latitude", "site"}:
            raise Refused(
                f"Site {number} must have a longitude, a latitude and a name.", key
            )
        name = site["site"]
        if not isinstance(name, str) or not SITE_NAME.fullmatch(name):
            raise Refused(
                f"The name of site {number} must have 1 to 40 letters, digits, "
                "dots, hyphens or underscores.",
                key,
            )
        try:
            longitude = _number("origin_lon", site["longitude"])
            latitude = _number("origin_lat", site["latitude"])
        except Refused:
            raise Refused(
                f"Site {name} must have a longitude from -180 to 180° and a "
                "latitude from -90 to 90°.",
                key,
            ) from None
        sites.append((longitude, latitude, name))
    return tuple(sites)


def _check_spacings(request: ModelRequest) -> None:
    """Refuse a spacing that is larger than what it divides."""
    horizontal = None
    if request.extent_x_km is not None and request.extent_y_km is not None:
        horizontal = 1000 * min(request.extent_x_km, request.extent_y_km)
    depth = request.depth_m if request.depth_km is None else 1000 * request.depth_km
    limits: dict[str, float | None] = {}
    if request.purpose == "general":
        limits = {"spacing_xy_m": horizontal, "spacing_z_m": depth}
    elif request.purpose == "emod3d":
        limits = {"spacing_m": min(horizontal or math.inf, depth or math.inf)}
    elif request.purpose == "sw4":
        limits = {"finest_spacing_m": min(horizontal or math.inf, depth or math.inf)}
    else:
        limits = {"spacing_z_m": depth}
    for key, limit in limits.items():
        if limit is not None and getattr(request, key) > limit:
            raise Refused(
                f"{NUMBERS[key][0]} must be at most {limit:g} m, "
                "the size of what it divides.",
                key,
            )


def build_config(request: ModelRequest, root: Path) -> dict[str, Any]:
    """Build the engine's configuration for a request.

    Parameters
    ----------
    request : ModelRequest
        The request.
    root : Path
        The folder with the engine's ``models`` and ``resources``.

    Returns
    -------
    dict[str, Any]
        The configuration, which the engine's own classes accept. It has no
        None, so that it can be written as TOML.

    Raises
    ------
    Refused
        If the engine does not accept the configuration.
    """
    standard = _under(settings.standard(), root)
    grid: dict[str, Any] = {"surface": standard["surface"]}
    if request.purpose == "profiles":
        grid |= {
            "type": "borehole",
            "depth": request.depth_m,
            "resolution_z": request.spacing_z_m,
            "sites": [
                {"longitude": longitude, "latitude": latitude, "site": name}
                for longitude, latitude, name in request.sites
            ],
            "projection": {"crs": settings.CRS},
        }
    else:
        grid |= _volume(request)
        grid["chunks"] = standard["chunks"]
        grid["orientation"] = {
            "crs": settings.CRS,
            "origin_lon": request.origin_lon,
            "origin_lat": request.origin_lat,
            "azimuth": _azimuth(request.rotation),
        }
    config = {
        "metadata": {"title": f"NZCVM web app, {request.purpose}"},
        "grid": grid,
        "layers": _layers(request, standard["layers"]),
    }
    config = _without_none(config)
    try:
        VelocityModelConfig.from_dict(copy.deepcopy(config))
    except (
        ExtraKeysError,
        InvalidFieldValue,
        MissingDiscriminatorError,
        MissingField,
        ValueError,
    ) as error:
        raise Refused(f"The engine does not accept these settings: {error}") from error
    return config


def _azimuth(rotation: float) -> float:
    """Return the engine's azimuth for the form's rotation.

    Both turn the box clockwise, as seen on a map with north at the top, and
    both are zero when the box's X side runs from west to east.
    """
    return rotation % 360


def _volume(request: ModelRequest) -> dict[str, Any]:
    """Return what a volumetric grid has besides its place on the earth."""
    extent_x, extent_y = 1000 * request.extent_x_km, 1000 * request.extent_y_km
    depth = 1000 * request.depth_km
    if request.purpose == "general":
        return {
            "type": "regular",
            "extent_x": extent_x,
            "extent_y": extent_y,
            "thickness": depth,
            "resolution_x": request.spacing_xy_m,
            "resolution_y": request.spacing_xy_m,
            "resolution_z": request.spacing_z_m,
        }
    if request.purpose == "emod3d":
        return {
            "type": "emod3d",
            "nx": round(extent_x / request.spacing_m),
            "ny": round(extent_y / request.spacing_m),
            "nz": round(depth / request.spacing_m),
            "resolution": request.spacing_m,
            "decay": {"type": request.topography},
        }
    # Each block is twice as coarse as the one above it. No decay: SW4 runs
    # with topography.
    refinements = {}
    top = 0.0
    bottoms = [1000 * doubling for doubling in request.doubling_depths_km] + [depth]
    for index, (name, bottom) in enumerate(
        zip(("fine", "medium", "coarse"), bottoms, strict=True)
    ):
        if top >= depth:
            break
        refinements[name] = {
            "resolution": request.finest_spacing_m * 2**index,
            "bottom": min(bottom, depth),
        }
        top = bottom
    return {
        "type": "sw4",
        "extent_x": extent_x,
        "extent_y": extent_y,
        "refinements": refinements,
    }


def _layers(request: ModelRequest, standard: list[dict]) -> list[dict]:
    """Return the standard layers that the request has switched on."""
    wanted = {
        "clamp": True,
        "backus": request.averaging,
        "coastline": request.offshore or request.taper,
        "offshore": request.offshore,
        "ely": request.taper,
        "query": True,
    }
    layers = [layer for layer in standard if wanted[layer["type"]]]
    for layer in layers:
        if layer["type"] == "clamp":
            vs = layer["clamps"]["vs"]
            vs["min"] = request.min_vs
            if request.purpose == "sw4" and request.vs_floor:
                vs["floors"] = [
                    {
                        "elevation": 1000 * request.doubling_depths_km[0],
                        "min": FLOOR_VS,
                    }
                ]
            else:
                del vs["floors"]
        elif layer["type"] == "query":
            layer["model_globs"] = (
                ["*.zarr"] if request.basins else [settings.TOMOGRAPHY]
            )
    return layers


def _under(value: Any, root: Path) -> Any:  # any YAML value
    """Return the standard settings with their paths moved to a data folder."""
    standard_root = str(settings.STANDARD_DATA_ROOT)
    if isinstance(value, dict):
        return {key: _under(item, root) for key, item in value.items()}
    if isinstance(value, list):
        return [_under(item, root) for item in value]
    if isinstance(value, str) and value.startswith(f"{standard_root}/"):
        return str(root / value.removeprefix(f"{standard_root}/"))
    return value


def _without_none(value: Any) -> Any:  # any YAML value
    """Return a configuration without the keys that have no value."""
    if isinstance(value, dict):
        return {k: _without_none(v) for k, v in value.items() if v is not None}
    if isinstance(value, list):
        return [_without_none(item) for item in value]
    return value
