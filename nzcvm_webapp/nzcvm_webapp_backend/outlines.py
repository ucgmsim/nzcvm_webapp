"""The basins' outlines, for the page's map.

Each basin mesh of the engine stores its own outline. They are far more
detailed than a map of the country can show, so they are simplified until all
of them fit in a file that a page can load quickly.
"""

import json
import os
import sys
from pathlib import Path

import pyproj
import shapely
from nzcvm.models.mesh import read_mesh_crs, read_mesh_geometry

from nzcvm_webapp.nzcvm_webapp_backend import settings

MAX_BYTES = 1_000_000
# How far, in metres, a simplified outline may lie from the real one. It is
# doubled until the file fits.
FIRST_TOLERANCE = 50.0
# About a metre, in degrees.
DECIMALS = 5


def write(models: Path, destination: Path) -> int:
    """Write the outlines of the meshes in a folder as one GeoJSON file.

    Parameters
    ----------
    models : Path
        The folder with the engine's meshes.
    destination : Path
        The file to write. Its folder is made if it is missing.

    Returns
    -------
    int
        The number of outlines. A mesh without one, like the tomography, is
        left out.
    """
    outlines = {}
    for mesh in sorted(models.glob("*.zarr")):
        outline = read_mesh_geometry(mesh)
        if outline is not None:
            outlines[mesh.stem] = (outline, read_mesh_crs(mesh))

    tolerance = FIRST_TOLERANCE
    while True:
        text = json.dumps(_collection(outlines, tolerance), separators=(",", ":"))
        if len(text.encode()) < MAX_BYTES:
            break
        tolerance *= 2

    destination.parent.mkdir(parents=True, exist_ok=True)
    partial = destination.with_name(f".{destination.name}.partial")
    partial.write_text(text)
    # In one step, so that a reader never gets half a file.
    os.replace(partial, destination)
    return len(outlines)


def _collection(
    outlines: dict[str, tuple[shapely.Geometry, str]], tolerance: float
) -> dict:
    """Return the outlines as GeoJSON, in degrees, simplified in metres."""
    features = []
    for name, (outline, crs) in outlines.items():
        to_degrees = pyproj.Transformer.from_crs(crs, "EPSG:4326", always_xy=True)
        simple = outline.simplify(tolerance, preserve_topology=True)
        in_degrees = shapely.transform(
            simple,
            lambda points, to_degrees=to_degrees: list(
                zip(*to_degrees.transform(points[:, 0], points[:, 1]), strict=True)
            ),
        )
        features.append(
            {
                "type": "Feature",
                "properties": {"name": name},
                "geometry": json.loads(
                    shapely.to_geojson(shapely.set_precision(in_degrees, 10**-DECIMALS))
                ),
            }
        )
    return {"type": "FeatureCollection", "features": features}


if __name__ == "__main__":
    written = write(settings.data_root() / "models", Path(sys.argv[1]))
    print(f"Wrote {written} outlines to {sys.argv[1]}")
