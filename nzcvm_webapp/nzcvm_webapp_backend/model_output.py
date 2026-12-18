"""What the engine has written, read back from its output."""

from dataclasses import dataclass
from pathlib import Path

import h5py


@dataclass(frozen=True)
class Written:
    """An output of the engine.

    ``grids`` has the points along x, y and z of each grid, in the engine's
    order. It is None for an output that does not record them.
    """

    grids: list[list[int]] | None
    points: int
    bytes: int


def describe(output: Path, output_format: str) -> Written:
    """Read an output's grids, its number of points and its size.

    Parameters
    ----------
    output : Path
        The file or folder that the engine wrote.
    output_format : str
        The request's format: hdf5, zarr, emod3d, sfile or csv.

    Returns
    -------
    Written
        What the output holds.

    Raises
    ------
    ValueError
        If the output is missing, or is not a whole output of that format.
    """
    try:
        grids, points = _READERS[output_format](output)
    except (OSError, KeyError, IndexError) as error:
        raise ValueError(f"The output cannot be read: {error}") from error
    return Written(grids, points, _size(output))


def _size(output: Path) -> int:
    """Return the bytes of a file, or of all the files in a folder."""
    if output.is_dir():
        return sum(path.stat().st_size for path in output.rglob("*") if path.is_file())
    return output.stat().st_size


def _points(grids: list[list[int]]) -> int:
    return sum(nx * ny * nz for nx, ny, nz in grids)


def _hdf5(output: Path) -> tuple[list[list[int]], int]:
    with h5py.File(output) as model:
        grids = [
            list(model[f"qualities/{name}/vs"].shape) for name in model["qualities"]
        ]
    return grids, _points(grids)


def _zarr(output: Path) -> tuple[list[list[int]], int]:
    # Only here: the process behind a run loads this module while it waits.
    import zarr

    qualities = zarr.open_group(output, mode="r")["qualities"]
    grids = [list(group["vs"].shape) for _, group in sorted(qualities.groups())]
    return grids, _points(grids)


def _sfile(output: Path) -> tuple[list[list[int]], int]:
    with h5py.File(output) as model:
        material = model["Material_model"]
        numbers = sorted(int(name.removeprefix("grid_")) for name in material)
        shapes = [material[f"grid_{number}/Cs"].shape for number in numbers]
    # SW4's first axis runs north, so the engine writes y before x.
    grids = [[nx, ny, nz] for ny, nx, nz in shapes]
    return grids, _points(grids)


def _emod3d(output: Path) -> tuple[None, int]:
    sizes = {
        (output / name).stat().st_size
        for name in ("rho3dfile.d", "vp3dfile.p", "vs3dfile.s")
    }
    if len(sizes) != 1 or sizes.pop() % 4:
        raise ValueError("The three EMOD3D files do not have one size.")
    # Each file has one 4-byte number for each point.
    return None, (output / "vs3dfile.s").stat().st_size // 4


def _csv(output: Path) -> tuple[None, int]:
    with open(output, "rb") as table:
        rows = sum(1 for _ in table)
    return None, rows - 1


_READERS = {
    "hdf5": _hdf5,
    "zarr": _zarr,
    "sfile": _sfile,
    "emod3d": _emod3d,
    "csv": _csv,
}
