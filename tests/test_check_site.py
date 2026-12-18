"""Check the tool that compares a running site with a saved one."""

import io
import json
import subprocess
import sys
import threading
import zipfile
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import h5py
import numpy as np
import pytest

TOOL = Path(__file__).parent / "live/check_site.py"
PAGE = b"""<html><head>
<link rel="stylesheet" href="https://unpkg.com/leaflet/leaflet.css">
<link rel="stylesheet" href="css/styles.css">
<script src="js/map.js" defer></script>
</head></html>"""


def outline(name: str) -> bytes:
    return json.dumps({"type": "FeatureCollection", "name": name}).encode()


def model_list(*versions: str) -> bytes:
    entries = [{"version": v, "geojson_file": f"{v}_basins.geojson"} for v in versions]
    return json.dumps({"model_versions": entries}).encode()


SETTINGS = {
    "engine": "2026.12.6",
    "data": "v2026.12.6",
    "start": {
        "extent_x_km": 200.0,
        "extent_y_km": 200.0,
        "rotation": 0.0,
        "basins": True,
        "min_vs": 500.0,
        "taper": True,
        "offshore": True,
        "averaging": True,
        "general": {"depth_km": 30.0, "spacing_xy_m": 400.0, "spacing_z_m": 400.0, "format": "hdf5"},
        "emod3d": {"depth_km": 30.0, "spacing_m": 400.0, "topography": "tapered", "format": "emod3d"},
        "sw4": {"depth_km": 30.0, "finest_spacing_m": 200.0, "doubling_depths_km": [3.0, 25.0], "vs_floor": True, "format": "sfile"},
        "profiles": {"depth_m": 1000.0, "spacing_z_m": 10.0, "format": "csv"},
    },
    "limits": {"model_bytes": 2000000000, "sites": 2000},
    "extent": [[160, -30], [185, -30], [185, -55], [160, -55], [160, -30]],
}  # fmt: skip


def zipped(*names: str) -> bytes:
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED) as archive:
        for name in names:
            archive.writestr(name, b"model")
    return stream.getvalue()


class Site:
    """A small copy of the app, served below /nzcvm_webapp/ like the real one.

    ``release`` 2 is the site with the old engine, which lists model versions.
    """

    def __init__(self, release: int = 3) -> None:
        self.files = {
            "": PAGE,
            "css/styles.css": b"body {}",
            "js/map.js": b"draw();",
        }
        if release == 2:
            self.files |= {
                "model-versions/list": model_list("2p09", "2p08"),
                "geojson/2p09_basins.geojson": outline("2p09"),
                "geojson/2p08_basins.geojson": outline("2p08"),
            }
        else:
            self.files |= {
                "api/settings": json.dumps(SETTINGS).encode(),
                "api/outlines": outline("basins"),
            }
        self.requests: list[dict] = []
        # What the checks on a run get, in order.
        self.states: list[str | int] = ["done"]
        # What a request to start a run gets.
        self.start: tuple[int, dict] = (202, {"id": "some-id"})
        self.zip_names = ["model.h5", "nzcvm.toml"]
        site = self

        class Handler(BaseHTTPRequestHandler):
            def reply(self, body: bytes | None, status: int = 200) -> None:
                # Cloudflare, in front of the real site, refuses this client.
                if self.headers["User-Agent"].startswith("Python-urllib"):
                    self.send_error(403)
                    return
                self.send_response(404 if body is None else status)
                self.end_headers()
                self.wfile.write(body or b"not found")

            def do_GET(self) -> None:
                path = self.path.removeprefix("/nzcvm_webapp/")
                if path == "api/runs/some-id":
                    answer = site.states.pop(0)
                    failed = isinstance(answer, int)
                    body = b"" if failed else json.dumps({"state": answer}).encode()
                    self.reply(body, answer if failed else 200)
                elif path == "api/runs/some-id/download":
                    self.reply(zipped(*site.zip_names))
                else:
                    self.reply(site.files.get(path))

            def do_POST(self) -> None:
                length = int(self.headers["Content-Length"])
                request = json.loads(self.rfile.read(length))
                site.requests.append({"address": self.path, **request})
                address = self.path.removeprefix("/nzcvm_webapp/")
                if address == "api/runs" and release == 3:
                    status, answer = site.start
                    self.reply(json.dumps(answer).encode(), status)
                else:
                    self.reply(None)

            def log_message(self, *args: object) -> None:
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}/nzcvm_webapp/"


def serve(running: Site) -> Iterator[Site]:
    thread = threading.Thread(target=running.server.serve_forever)
    thread.start()
    yield running
    running.server.shutdown()
    thread.join()
    running.server.server_close()


@pytest.fixture
def site() -> Iterator[Site]:
    """The site of release 2, which the tool could already save and compare."""
    yield from serve(Site(release=2))


@pytest.fixture
def new_site() -> Iterator[Site]:
    yield from serve(Site())


def check(*args: object) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(TOOL), *map(str, args)],
        check=False,
        capture_output=True,
        text=True,
        timeout=60,
    )


def test_unchanged_site_is_equal(site: Site, tmp_path: Path):
    saved = check("save", site.url, tmp_path / "before")
    assert saved.returncode == 0, saved.stderr
    result = check("compare", site.url, tmp_path / "before")
    assert result.returncode == 0, result.stdout
    # Every item is named, so that a comparison of nothing cannot pass unseen.
    assert "6 items" in result.stdout


def test_json_that_differs_only_in_key_order_is_equal(site: Site, tmp_path: Path):
    assert check("save", site.url, tmp_path / "before").returncode == 0
    reordered = json.dumps({"name": "2p09", "type": "FeatureCollection"}).encode()
    assert reordered != site.files["geojson/2p09_basins.geojson"]
    site.files["geojson/2p09_basins.geojson"] = reordered
    assert check("compare", site.url, tmp_path / "before").returncode == 0


@pytest.mark.parametrize(
    "name, content",
    [
        ("js/map.js", b"draw(2);"),
        ("geojson/2p08_basins.geojson", None),
        ("geojson/2p08_basins.geojson", outline("2p07")),
        ("model-versions/list", model_list("2p08", "2p09")),
        ("css/styles.css", None),
    ],
)
def test_change_is_reported_by_name(
    site: Site, tmp_path: Path, name: str, content: bytes | None
):
    assert check("save", site.url, tmp_path / "before").returncode == 0
    if content is None:
        del site.files[name]
    else:
        site.files[name] = content
    result = check("compare", site.url, tmp_path / "before")
    assert result.returncode == 1
    differences = [line for line in result.stdout.splitlines() if name in line]
    assert len(differences) == 1


def test_new_outline_is_reported(site: Site, tmp_path: Path):
    assert check("save", site.url, tmp_path / "before").returncode == 0
    site.files["model-versions/list"] = model_list("2p09", "2p08", "2p07")
    site.files["geojson/2p07_basins.geojson"] = outline("2p07")
    result = check("compare", site.url, tmp_path / "before")
    assert result.returncode == 1
    assert "geojson/2p07_basins.geojson" in result.stdout


def test_incomplete_site_is_not_saved(site: Site, tmp_path: Path):
    del site.files["geojson/2p08_basins.geojson"]
    result = check("save", site.url, tmp_path / "before")
    assert result.returncode == 1
    assert "geojson/2p08_basins.geojson" in result.stdout
    assert not (tmp_path / "before").exists()


def test_new_site_is_saved_and_compared(new_site: Site, tmp_path: Path):
    saved = check("save", new_site.url, tmp_path / "before")
    assert saved.returncode == 0, saved.stdout + saved.stderr
    result = check("compare", new_site.url, tmp_path / "before")
    assert result.returncode == 0, result.stdout
    # The page, its two files, the settings and the outlines.
    assert "5 items" in result.stdout


@pytest.mark.parametrize("name", ["api/settings", "api/outlines"])
def test_change_of_the_new_site_is_reported_by_name(
    new_site: Site, tmp_path: Path, name: str
):
    assert check("save", new_site.url, tmp_path / "before").returncode == 0
    new_site.files[name] = json.dumps({"engine": "2026.12.7"}).encode()
    result = check("compare", new_site.url, tmp_path / "before")
    assert result.returncode == 1
    assert [line for line in result.stdout.splitlines() if name in line]


AREA = {"origin_lat", "origin_lon", "rotation", "extent_x_km", "extent_y_km"}
SHARED = {"purpose", "basins", "min_vs", "taper", "offshore", "averaging", "format"}
KEYS = {
    "general": AREA | SHARED | {"depth_km", "spacing_xy_m", "spacing_z_m"},
    "emod3d": AREA | SHARED | {"depth_km", "spacing_m", "topography"},
    "sw4": AREA | SHARED | {"depth_km", "finest_spacing_m", "doubling_depths_km", "vs_floor"},
    "profiles": SHARED | {"depth_m", "spacing_z_m", "sites"},
}  # fmt: skip


@pytest.mark.parametrize("purpose", ["general", "emod3d", "sw4", "profiles"])
def test_model_is_requested_with_the_purposes_start_values(
    new_site: Site, tmp_path: Path, purpose: str
):
    result = check(
        "model", new_site.url, tmp_path / "model", "--purpose", purpose, "--every", "0"
    )
    assert result.returncode == 0, result.stdout + result.stderr
    (request,) = new_site.requests
    assert request.pop("address") == "/nzcvm_webapp/api/runs"
    assert set(request) == KEYS[purpose]
    assert request["format"] == SETTINGS["start"][purpose]["format"]
    assert request["min_vs"] == 500.0 and request["basins"] is True
    if purpose == "profiles":
        assert len(request["sites"]) == 2
        assert request["depth_m"] == 1000.0
    else:
        # Small, unless the caller asks for more.
        assert (request["extent_x_km"], request["extent_y_km"]) == (20, 20)
        assert request["depth_km"] == 10
    assert (tmp_path / "model/model.h5").read_bytes() == b"model"
    assert (tmp_path / "model/nzcvm.toml").exists()


def test_model_of_a_run_is_followed_to_its_zip(new_site: Site, tmp_path: Path):
    new_site.states = ["queued", 524, "running", "done"]
    new_site.zip_names = [
        "model.zarr/zarr.json",
        "model.zarr/grids/grid/x/c/0",
        "nzcvm.toml",
    ]
    size = ["--format", "zarr", "--extent", "90", "--depth", "30"]
    result = check("model", new_site.url, tmp_path / "model", "--every", "0", *size)
    assert result.returncode == 0, result.stdout + result.stderr
    (request,) = new_site.requests
    assert request["format"] == "zarr"
    assert (request["extent_x_km"], request["extent_y_km"]) == (90, 90)
    assert request["depth_km"] == 30
    assert new_site.states == [], "every check was made"
    assert (tmp_path / "model/model.zarr/grids/grid/x/c/0").read_bytes() == b"model"
    assert "3 files" in result.stdout


def test_failed_run_is_reported(new_site: Site, tmp_path: Path):
    new_site.states = ["running", "failed"]
    result = check("model", new_site.url, tmp_path / "model", "--every", "0")
    assert result.returncode == 1
    assert "failed" in result.stdout
    assert not (tmp_path / "model").exists()


@pytest.mark.parametrize(
    "status, answer",
    [
        (
            400,
            {
                "error": "Depth must be a number from 0.1 to 1000 km.",
                "field": "depth_km",
            },
        ),
        (503, {"error": "The site is busy. Try again in a few minutes."}),
        (410, {"error": "This page is out of date. Reload it."}),
    ],
)
def test_run_that_is_not_started_is_reported_with_the_servers_sentence(
    new_site: Site, tmp_path: Path, status: int, answer: dict
):
    new_site.start = (status, answer)
    result = check("model", new_site.url, tmp_path / "model", "--every", "0")
    assert result.returncode == 1
    assert answer["error"] in result.stdout
    assert str(status) in result.stdout
    assert not (tmp_path / "model").exists()


def test_site_of_release_2_is_told_apart(site: Site, tmp_path: Path):
    result = check("model", site.url, tmp_path / "model", "--every", "0")
    assert result.returncode == 1
    assert "api/settings" in result.stdout
    assert site.requests == []


def test_file_that_would_land_outside_is_not_extracted(new_site: Site, tmp_path: Path):
    new_site.zip_names = ["model.h5", "../outside.txt"]
    result = check("model", new_site.url, tmp_path / "model", "--every", "0")
    assert result.returncode == 1
    assert "outside.txt" in result.stdout
    assert not (tmp_path / "outside.txt").exists()


def write_emod3d(folder: Path, vs: float = 500.0) -> Path:
    (folder / "emod3d").mkdir(parents=True)
    for name, value in (
        ("rho3dfile.d", 1800.0),
        ("vp3dfile.p", 1800.0),
        ("vs3dfile.s", vs),
    ):
        np.full(24, value, dtype="f4").tofile(folder / "emod3d" / name)
    return folder


def test_emod3d_files_are_compared_as_numbers(tmp_path: Path):
    one, two = write_emod3d(tmp_path / "one"), write_emod3d(tmp_path / "two")
    result = check("compare-models", one, two)
    assert result.returncode == 0, result.stdout
    assert "3 datasets" in result.stdout and "bit-identical" in result.stdout
    other = write_emod3d(tmp_path / "three", vs=501.0)
    result = check("compare-models", one, other)
    assert result.returncode == 1
    assert "vs3dfile.s" in result.stdout


def test_profiles_are_compared(tmp_path: Path):
    for name, vs in (("one", "500"), ("two", "500"), ("three", "510")):
        (tmp_path / name).mkdir()
        table = f"grid,site,k,vs\nboreholes,AAA,0,{vs}\nboreholes,AAA,1,600\n"
        (tmp_path / name / "profiles.csv").write_text(table)
    assert check("compare-models", tmp_path / "one", tmp_path / "two").returncode == 0
    result = check("compare-models", tmp_path / "one", tmp_path / "three")
    assert result.returncode == 1
    assert "profiles.csv" in result.stdout


def test_models_of_different_kinds_are_not_equal(tmp_path: Path):
    one, two = write_model(tmp_path / "one"), write_emod3d(tmp_path / "two")
    result = check("compare-models", one, two)
    assert result.returncode == 1


def write_model(folder: Path, **changes: np.ndarray | None) -> Path:
    """Write a small model, with some datasets replaced or left out."""
    datasets = {
        "vs": np.full((2, 3, 4), 0.5, dtype="f4"),
        "vp": np.full((2, 3, 4), 1.8, dtype="f4"),
        "inbasin": np.zeros((2, 3, 4), dtype="i1"),
    } | changes
    folder.mkdir()
    with h5py.File(folder / "velocity_model.h5", "w") as model:
        # The app writes the time and a random folder into the attributes.
        model.attrs["creation_date"] = folder.name
        for name, values in datasets.items():
            if values is not None:
                model[f"properties/{name}"] = values
    return folder


def test_identical_models_are_said_to_be_identical(tmp_path: Path):
    one, two = write_model(tmp_path / "one"), write_model(tmp_path / "two")
    result = check("compare-models", one, two)
    assert result.returncode == 0, result.stdout
    assert "3 datasets" in result.stdout
    assert "bit-identical" in result.stdout


def test_matching_gaps_are_equal(tmp_path: Path):
    gap = np.full((2, 3, 4), np.nan, dtype="f4")
    one = write_model(tmp_path / "one", vs=gap)
    two = write_model(tmp_path / "two", vs=gap)
    result = check("compare-models", one, two)
    assert result.returncode == 0, result.stdout


def one_cell_changed() -> np.ndarray:
    values = np.zeros((2, 3, 4), dtype="i1")
    values[1, 2, 3] = 1
    return values


@pytest.mark.parametrize(
    "changes",
    [
        {"vp": None},
        {"vs": np.full((2, 3, 5), 0.5, dtype="f4")},
        {"inbasin": one_cell_changed()},
        {"vs": np.full((2, 3, 4), 0.5 * (1 + 1e-4), dtype="f4")},
        {"vs": np.full((2, 3, 4), np.nan, dtype="f4")},
        {"qp": np.zeros(3)},
    ],
    ids=["missing", "shape", "inbasin_cell", "vs_relative_1e-4", "vs_nan", "extra"],
)
def test_model_difference_is_reported_by_dataset(tmp_path: Path, changes: dict):
    one, two = write_model(tmp_path / "one"), write_model(tmp_path / "two", **changes)
    result = check("compare-models", one, two)
    assert result.returncode == 1
    (name,) = changes
    assert f"properties/{name}" in result.stdout
    assert "bit-identical" not in result.stdout


def test_rounding_difference_is_equal_but_not_identical(tmp_path: Path):
    # One step of a 32-bit float near 0.5, a relative 1.2e-7.
    near = np.nextafter(np.full((2, 3, 4), 0.5, dtype="f4"), np.float32(1))
    one, two = write_model(tmp_path / "one"), write_model(tmp_path / "two", vs=near)
    result = check("compare-models", one, two)
    assert result.returncode == 0, result.stdout
    assert "bit-identical" not in result.stdout


@pytest.mark.parametrize("missing", ["one", "both"])
def test_missing_model_is_an_error(tmp_path: Path, missing: str):
    one, two = tmp_path / "one", tmp_path / "two"
    two.mkdir()
    write_model(one) if missing == "one" else one.mkdir()
    assert check("compare-models", one, two).returncode == 1
