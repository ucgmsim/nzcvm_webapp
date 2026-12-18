"""The check of what the engine wrote, on outputs made by hand."""

from pathlib import Path

import h5py
import numpy as np
import pytest

from nzcvm_webapp.nzcvm_webapp_backend import run_model


def write_model(folder: Path, shape: tuple[int, int, int]) -> Path:
    """Write as much of a general model as the check reads."""
    output = folder / "model.h5"
    with h5py.File(output, "w") as model:
        model["qualities/grid/vs"] = np.full(shape, 500.0, dtype="f4")
    return output


def expected(grids: list[list[int]], size: int) -> dict:
    points = sum(nx * ny * nz for nx, ny, nz in grids)
    return {"format": "hdf5", "grids": grids, "points": points, "bytes": size}


def test_model_as_previewed_passes(tmp_path: Path):
    output = write_model(tmp_path, (21, 17, 11))
    run_model.check(output, expected([[21, 17, 11]], output.stat().st_size))


def test_model_with_the_same_points_in_another_shape_fails(tmp_path: Path):
    output = write_model(tmp_path, (17, 21, 11))
    with pytest.raises(RuntimeError) as failure:
        run_model.check(output, expected([[21, 17, 11]], output.stat().st_size))
    assert "grids" in str(failure.value)
    assert "[[17, 21, 11]]" in str(failure.value)


def test_model_with_fewer_points_fails(tmp_path: Path):
    output = write_model(tmp_path, (21, 17, 10))
    with pytest.raises(RuntimeError) as failure:
        run_model.check(output, expected([[21, 17, 11]], output.stat().st_size))
    assert "points" in str(failure.value)


def test_file_that_is_no_model_fails(tmp_path: Path):
    output = tmp_path / "model.h5"
    output.write_bytes(b"not a model")
    with pytest.raises(RuntimeError) as failure:
        run_model.check(output, expected([[21, 17, 11]], 11))
    assert "whole model" in str(failure.value)
