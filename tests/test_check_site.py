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


def zipped(compression: int) -> bytes:
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w", compression) as archive:
        archive.writestr("velocity_model.h5", b"model")
    return stream.getvalue()


class Site:
    """A small copy of the app, served below /nzcvm_webapp/ like the real one."""

    def __init__(self) -> None:
        self.files = {
            "": PAGE,
            "css/styles.css": b"body {}",
            "js/map.js": b"draw();",
            "model-versions/list": model_list("2p09", "2p08"),
            "geojson/2p09_basins.geojson": outline("2p09"),
            "geojson/2p08_basins.geojson": outline("2p08"),
        }
        self.requests: list[dict] = []
        # What the checks on a run get, in order. None: the release of before,
        # which answers the request itself with the model.
        self.states: list[str | int] | None = None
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
                if path == "run-nzcvm/some-id":
                    answer = site.states.pop(0)
                    failed = isinstance(answer, int)
                    body = b"" if failed else json.dumps({"state": answer}).encode()
                    self.reply(body, answer if failed else 200)
                elif path == "run-nzcvm/some-id/download":
                    self.reply(zipped(zipfile.ZIP_DEFLATED))
                else:
                    self.reply(site.files.get(path))

            def do_POST(self) -> None:
                length = int(self.headers["Content-Length"])
                request = json.loads(self.rfile.read(length))
                site.requests.append({"address": self.path, **request})
                address = self.path.removeprefix("/nzcvm_webapp/")
                if address == "run-nzcvm/start" and site.states is not None:
                    self.reply(b'{"id": "some-id"}', 202)
                elif address == "run-nzcvm":
                    # Both releases answer here with the zip.
                    self.reply(zipped(zipfile.ZIP_LZMA))
                else:
                    self.reply(None)

            def log_message(self, *args: object) -> None:
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}/nzcvm_webapp/"


@pytest.fixture
def site() -> Iterator[Site]:
    running = Site()
    thread = threading.Thread(target=running.server.serve_forever)
    thread.start()
    yield running
    running.server.shutdown()
    thread.join()
    running.server.server_close()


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


def test_model_is_requested_and_extracted(site: Site, tmp_path: Path):
    result = check("model", site.url, tmp_path / "model")
    assert result.returncode == 0, result.stderr
    assert (tmp_path / "model/velocity_model.h5").read_bytes() == b"model"
    # Release 20261218 does not know the first address.
    assert [r["address"] for r in site.requests] == [
        "/nzcvm_webapp/run-nzcvm/start",
        "/nzcvm_webapp/run-nzcvm",
    ]
    assert site.requests[1]["MODEL_VERSION"] == "2.09"


def test_model_of_a_background_run_is_followed_to_its_zip(site: Site, tmp_path: Path):
    site.states = ["queued", 524, "running", "done"]
    size = ["--version", "3p01_EP2020", "--extent", "90", "--depth", "30"]
    result = check("model", site.url, tmp_path / "model", "--every", "0", *size)
    assert result.returncode == 0, result.stdout + result.stderr
    assert (tmp_path / "model/velocity_model.h5").read_bytes() == b"model"
    (request,) = site.requests
    assert request["MODEL_VERSION"] == "3.01_EP2020"
    assert (request["EXTENT_X"], request["EXTENT_Y"]) == (90, 90)
    assert request["EXTENT_ZMAX"] == 30
    assert site.states == [], "every check was made"


def test_failed_run_is_reported(site: Site, tmp_path: Path):
    site.states = ["running", "failed"]
    result = check("model", site.url, tmp_path / "model", "--every", "0")
    assert result.returncode == 1
    assert "failed" in result.stdout
    assert not (tmp_path / "model").exists()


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
