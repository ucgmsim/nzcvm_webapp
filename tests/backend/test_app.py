"""The backend's addresses, as the page and old pages use them."""

import io
import json
import time
import zipfile
from pathlib import Path

import pytest
from flask.testing import FlaskClient

from nzcvm_webapp.nzcvm_webapp_backend import app as backend
from nzcvm_webapp.nzcvm_webapp_backend import outlines, settings
from tests.backend.requests_for_tests import small_general, small_profiles

RELOAD = "This page is out of date. Reload it."
BUSY = "The site is busy. Try again in a few minutes."


@pytest.fixture
def client(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, data_root: Path
) -> FlaskClient:
    monkeypatch.setenv("NZCVM_DATA_ROOT", str(data_root))
    monkeypatch.setenv("NZCVM_DATA_TAG", "v0.test")
    monkeypatch.setenv("NZCVM_SCRATCH_DIR", str(tmp_path / "scratch"))
    monkeypatch.setenv("NZCVM_OUTLINES_DIR", str(tmp_path / "outlines"))
    monkeypatch.setenv("NZCVM_THREADS", "2")
    return backend.app.test_client()


def test_settings_give_start_values_limits_and_versions(client: FlaskClient):
    response = client.get("/api/settings")
    assert response.status_code == 200
    answer = response.get_json()
    assert set(answer) == {"engine", "data", "start", "limits", "extent"}
    assert answer["engine"] == settings.engine_version()
    assert answer["data"] == "v0.test"
    assert answer["start"] == json.loads(json.dumps(settings.START))
    assert answer["limits"] == {"model_bytes": 2_000_000_000, "sites": 2000}
    assert answer["extent"][0] == answer["extent"][-1]
    assert len(answer["extent"]) > 4


def test_preview_answers_with_grids_and_config(client: FlaskClient):
    response = client.post("/api/preview", json=small_general())
    assert response.status_code == 200
    answer = response.get_json()
    assert answer["grids"] == [{"name": "grid", "nx": 21, "ny": 17, "nz": 11}]
    assert answer["points"] == 3927
    assert answer["bytes"] > 0 and answer["seconds"] >= 10
    assert len(answer["footprint"]) > 4
    assert 'type = "regular"' in answer["config"]
    assert response.headers["Cache-Control"] == "no-store"


@pytest.mark.parametrize("address", ["/api/preview", "/api/runs"])
def test_refused_request_names_its_field(client: FlaskClient, address: str):
    response = client.post(address, json=small_general(depth_km="deep"))
    assert response.status_code == 400
    answer = response.get_json()
    assert answer["field"] == "depth_km"
    assert answer["error"].startswith("Depth must be a number") and answer[
        "error"
    ].endswith(".")


@pytest.mark.parametrize("address", ["/api/preview", "/api/runs"])
def test_request_outside_the_extent_is_refused_at_both_addresses(
    client: FlaskClient, address: str
):
    response = client.post(address, json=small_general(origin_lat=0.0, origin_lon=0.0))
    assert response.status_code == 400
    assert response.get_json()["field"] == "origin_lat"


@pytest.mark.parametrize("address", ["/api/preview", "/api/runs"])
@pytest.mark.parametrize(
    "data, content_type",
    [
        (b"{", "application/json"),
        (b"[1, 2]", "application/json"),
        (b"NaN", "application/json"),
        (b"x=1", "application/x-www-form-urlencoded"),
        (b"", None),
        (b"\xff\xfe", "application/json"),
    ],
)
def test_body_that_is_not_a_json_object_is_refused_not_an_error(
    client: FlaskClient, address: str, data: bytes, content_type: str | None
):
    response = client.post(address, data=data, content_type=content_type)
    assert response.status_code == 400
    assert response.get_json()["field"] is None


@pytest.mark.parametrize("address", ["/api/preview", "/api/runs"])
def test_huge_body_is_refused_before_it_is_read(client: FlaskClient, address: str):
    sites = [{"longitude": 172.3, "latitude": -43.6, "site": "A" * 40}] * 40000
    response = client.post(address, json=small_profiles(sites=sites))
    assert response.status_code == 413


@pytest.mark.parametrize("number", ["NaN", "Infinity", "-Infinity", "1e400"])
def test_number_that_json_should_not_have_is_refused(client: FlaskClient, number: str):
    body = json.dumps(small_general()).replace(
        '"depth_km": 2.0', f'"depth_km": {number}'
    )
    assert number in body
    response = client.post("/api/preview", data=body, content_type="application/json")
    assert response.status_code == 400
    assert response.get_json()["field"] == "depth_km"


@pytest.mark.parametrize("address", ["/api/preview", "/api/runs"])
def test_number_with_hundreds_of_digits_is_refused_not_an_error(
    client: FlaskClient, address: str
):
    body = json.dumps(small_general()).replace(
        '"depth_km": 2.0', '"depth_km": 1' + "0" * 400
    )
    response = client.post(address, data=body, content_type="application/json")
    assert response.status_code == 400
    assert response.get_json()["field"] == "depth_km"


@pytest.mark.parametrize("address", ["/api/preview", "/api/runs"])
def test_json_nested_too_deeply_to_read_is_refused_not_an_error(
    client: FlaskClient, address: str
):
    body = "[" * 100_000 + "]" * 100_000
    response = client.post(address, data=body, content_type="application/json")
    assert response.status_code == 400
    assert response.get_json()["field"] is None


def test_download_of_a_run_that_is_removed_at_that_moment_is_not_found(
    client: FlaskClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    run_id = "5c0b3f0e-6a52-4a0c-9d3e-1f2a3b4c5d6e"
    folder = tmp_path / "scratch" / run_id
    folder.mkdir(parents=True)
    # The zip is there, but what names it has just been removed with the run.
    (folder / "nzcvm_output.zip").write_bytes(b"PK")
    response = client.get(f"/api/runs/{run_id}/download")
    assert response.status_code == 404


def test_run_follows_a_request(client: FlaskClient):
    started = client.post("/api/runs", json=small_general())
    assert started.status_code == 202
    run_id = started.get_json()["id"]
    deadline = time.monotonic() + 120
    while (state := client.get(f"/api/runs/{run_id}").get_json()["state"]) != "done":
        assert state in ("queued", "running"), state
        assert time.monotonic() < deadline
        time.sleep(0.2)
    download = client.get(f"/api/runs/{run_id}/download")
    assert download.status_code == 200
    with zipfile.ZipFile(io.BytesIO(download.data)) as archive:
        assert sorted(archive.namelist()) == ["model.h5", "nzcvm.toml"]


def test_busy_site_says_so(client: FlaskClient, monkeypatch: pytest.MonkeyPatch):
    # No place to work in and none to wait in.
    monkeypatch.setenv("NZCVM_MAX_RUNS", "0")
    monkeypatch.setattr(settings, "MAX_WAITING", 0)
    response = client.post("/api/runs", json=small_general())
    assert response.status_code == 503
    assert response.get_json() == {"error": BUSY}


@pytest.mark.parametrize("address", ["/run-nzcvm", "/run-nzcvm/start"])
def test_old_addresses_ask_for_a_reload(client: FlaskClient, address: str):
    # What release 2's page sent.
    old_request = {"CALL_TYPE": "GENERATE_VELOCITY_MOD", "MODEL_VERSION": "2.09"}
    response = client.post(address, json=old_request)
    assert response.status_code == 410
    assert response.get_json()["error"] == RELOAD


@pytest.mark.parametrize(
    "address",
    ["/run-nzcvm/5c0b3f0e-6a52-4a0c-9d3e-1f2a3b4c5d6e", "/model-versions/list"],
)
def test_other_old_addresses_are_gone(client: FlaskClient, address: str):
    response = client.get(address)
    assert response.status_code in (404, 410)


def test_outlines_are_served(client: FlaskClient, tmp_path: Path, data_root: Path):
    assert client.get("/api/outlines").status_code == 404
    outlines.write(data_root / "models", tmp_path / "outlines" / "outlines.geojson")
    response = client.get("/api/outlines")
    assert response.status_code == 200
    names = [f["properties"]["name"] for f in response.get_json()["features"]]
    assert names == ["gully", "terrace"]


@pytest.mark.parametrize("address", ["/api/settings", "/api/outlines"])
def test_no_cors_header_is_sent(client: FlaskClient, address: str):
    response = client.get(address, headers={"Origin": "https://example.org"})
    assert "Access-Control-Allow-Origin" not in response.headers


@pytest.mark.parametrize(
    "method, address",
    [("get", "/api/preview"), ("get", "/api/runs"), ("post", "/api/settings")],
)
def test_wrong_method_is_not_an_error(client: FlaskClient, method: str, address: str):
    assert getattr(client, method)(address).status_code == 405
