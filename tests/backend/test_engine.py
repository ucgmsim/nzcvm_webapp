"""The engine itself, on the data that the other tests use."""

import subprocess
from pathlib import Path

import h5py
import tomli_w


def test_engine_generates_a_model_from_the_test_data(data_root: Path, tmp_path: Path):
    # The grid and layers of the engine's examples/synthetic.toml.
    resources = data_root / "resources"
    config = {
        "grid": {
            "type": "regular",
            "surface": str(resources / "dem.zarr"),
            "extent_x": 40000.0,
            "extent_y": 36000.0,
            "thickness": 2000.0,
            "resolution_x": 1000.0,
            "resolution_y": 1000.0,
            "resolution_z": 200.0,
            "orientation": {
                "crs": "EPSG:2193",
                "azimuth": 0.0,
                "origin_lon": 172.3,
                "origin_lat": -43.6,
            },
        },
        "layers": [
            {"type": "clamp", "min_vp_vs_ratio": 1.73, "max_vp_vs_ratio": 4.0},
            {"type": "coastline", "coastline": str(resources / "coastline.wkb.gz")},
            {"type": "ely", "vs30": str(resources / "vs30.zarr"), "depth_t": 450.0},
            {"type": "query", "model_path": str(data_root / "models")},
        ],
    }
    (tmp_path / "config.toml").write_text(tomli_w.dumps(config))

    subprocess.run(
        ["nzcvm", "generate", tmp_path / "config.toml", tmp_path / "model.h5"],
        check=True,
    )

    with h5py.File(tmp_path / "model.h5") as model:
        assert model["qualities/grid/vs"].shape == (41, 37, 11)
