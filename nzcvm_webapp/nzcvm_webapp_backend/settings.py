"""What the app is set to: its limits, the form's start values and the data."""

import os
from importlib import metadata
from pathlib import Path
from typing import Any

import yaml

# The largest model, as the engine writes it, before it is zipped.
MAX_MODEL_BYTES = 2_000_000_000
MAX_SITES = 2000
# Runs that wait for one of the places.
MAX_WAITING = 10
MAX_SCRATCH_BYTES = 50_000_000_000

# The mesh that covers the whole country. The others are basins.
TOMOGRAPHY = "ep2020.zarr"
CRS = "EPSG:2193"

# Where the standard settings expect the data. The backend's container has it
# there.
STANDARD_DATA_ROOT = Path("/nzcvm")

START: dict[str, Any] = {
    "extent_x_km": 200.0,
    "extent_y_km": 200.0,
    "rotation": 0.0,
    "basins": True,
    "min_vs": 500.0,
    "taper": True,
    "offshore": True,
    "averaging": True,
    "general": {
        "depth_km": 30.0,
        "spacing_xy_m": 400.0,
        "spacing_z_m": 400.0,
        "format": "hdf5",
    },
    "emod3d": {
        "depth_km": 30.0,
        "spacing_m": 400.0,
        "topography": "tapered",
        "format": "emod3d",
    },
    # The grid of the team's 0.5 Hz simulations.
    "sw4": {
        "depth_km": 30.0,
        "finest_spacing_m": 200.0,
        "doubling_depths_km": [3.0, 25.0],
        "vs_floor": True,
        "format": "sfile",
    },
    "profiles": {"depth_m": 1000.0, "spacing_z_m": 10.0, "format": "csv"},
}


def data_root() -> Path:
    """Return the folder that holds the engine's ``models`` and ``resources``."""
    return Path(os.environ.get("NZCVM_DATA_ROOT", STANDARD_DATA_ROOT))


def data_tag() -> str:
    """Return the release of ucgmsim/nzcvm that the data came from."""
    return os.environ.get("NZCVM_DATA_TAG", "unknown")


def engine_version() -> str:
    """Return the version of the installed engine."""
    return metadata.version("nzcvm")


def standard() -> dict[str, Any]:
    """Return the team's standard settings for the engine.

    Returns
    -------
    dict[str, Any]
        The surface, the chunks and the layers, with paths under
        ``STANDARD_DATA_ROOT``. It is a new copy, which the caller may change.
    """
    text = Path(__file__).with_name("standard_settings.yaml").read_text()
    return yaml.safe_load(text)["nzcvm"]
