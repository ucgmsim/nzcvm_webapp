"""Request bodies that the backend's tests start from."""

from typing import Any

from nzcvm_webapp.nzcvm_webapp_backend import settings

SHARED = ("basins", "min_vs", "taper", "offshore", "averaging")
AREA = ("extent_x_km", "extent_y_km", "rotation")
# The middle of the test data.
ORIGIN = {"origin_lat": -43.6, "origin_lon": 172.3}


def _body(purpose: str, /, **changes: Any) -> dict[str, Any]:  # any JSON value
    start = settings.START
    body = {"purpose": purpose, **{key: start[key] for key in SHARED}, **start[purpose]}
    if purpose != "profiles":
        body |= {key: start[key] for key in AREA} | ORIGIN
    return body | changes


def general(**changes: Any) -> dict[str, Any]:  # any JSON value
    """Return a request for a general grid with the form's start values."""
    return _body("general", **changes)


def emod3d(**changes: Any) -> dict[str, Any]:  # any JSON value
    """Return a request for an EMOD3D model with the form's start values."""
    return _body("emod3d", **changes)


def sw4(**changes: Any) -> dict[str, Any]:  # any JSON value
    """Return a request for an SW4 model with the form's start values."""
    return _body("sw4", **changes)


def profiles(**changes: Any) -> dict[str, Any]:  # any JSON value
    """Return a request for profiles at two sites inside the test data."""
    sites = [
        {"longitude": 172.3, "latitude": -43.6, "site": "AAA"},
        {"longitude": 172.35, "latitude": -43.55, "site": "BBB"},
    ]
    return _body("profiles", **{"sites": sites} | changes)


# Boxes that fit inside the test data, which is about 40 km wide.
SMALL_AREA = {"extent_x_km": 20.0, "extent_y_km": 16.0}


def small_general(output_format: str = "hdf5", **changes: Any) -> dict[str, Any]:
    """Return a request for a general grid of 21 x 17 x 11 points."""
    small = {"depth_km": 2.0, "spacing_xy_m": 1000.0, "spacing_z_m": 200.0}
    return general(**SMALL_AREA | small | {"format": output_format} | changes)


def small_emod3d(**changes: Any) -> dict[str, Any]:  # any JSON value
    """Return a request for an EMOD3D model of 40 x 32 x 4 points."""
    return emod3d(**SMALL_AREA | {"depth_km": 2.0, "spacing_m": 500.0} | changes)


def small_sw4(**changes: Any) -> dict[str, Any]:  # any JSON value
    """Return a request for an SW4 model with two blocks."""
    small = {
        "depth_km": 4.0,
        "finest_spacing_m": 500.0,
        "doubling_depths_km": [1.0, 25.0],
    }
    return sw4(**SMALL_AREA | small | changes)


def small_profiles(**changes: Any) -> dict[str, Any]:  # any JSON value
    """Return a request for two profiles of 11 samples."""
    return profiles(**{"depth_m": 200.0, "spacing_z_m": 20.0} | changes)
