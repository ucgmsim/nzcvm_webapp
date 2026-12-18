"""Check the facts pinned in every release folder against each other."""

import itertools
import re
from pathlib import Path

import pytest
from conftest import DEPLOY, settings

RELEASES = sorted((DEPLOY / "releases").iterdir())


@pytest.mark.parametrize("release", RELEASES, ids=lambda path: path.name)
def test_release_names_itself_and_pins_its_images(release: Path):
    unit = (release / "nzcvm_webapp.service").read_text()
    folders = re.findall(r"/releases/([^/]+)/container-service\.sh", unit)
    assert folders == [release.name] * 5
    values = settings(release)
    assert values["NZCVM_WEBAPP_RELEASE_ID"] == release.name
    for part in ("BACKEND", "FRONTEND"):
        image = values[f"NZCVM_WEBAPP_{part}_IMAGE_ID"]
        assert re.fullmatch(r"sha256:[0-9a-f]{64}", image)


def test_release_can_return_to_the_one_before_it():
    for earlier, later in itertools.pairwise(RELEASES):
        previous = settings(later)["NZCVM_WEBAPP_PREVIOUS_RELEASE_ID"]
        assert previous == earlier.name


def test_no_deployed_file_names_the_failing_raid():
    naming_it = [
        path
        for path in DEPLOY.rglob("*")
        if path.is_file()
        and path.name != "README.md"
        and "/mnt/mantle_data" in path.read_text()
    ]
    assert naming_it == []


def test_release_20261220_names_one_engine_and_its_data():
    values = settings(DEPLOY / "releases" / "20261220")
    tag = values["NZCVM_WEBAPP_DATA_TAG"]
    engine = values["NZCVM_WEBAPP_ENGINE_VERSION"]
    # A release of ucgmsim/nzcvm has the engine's version as its tag.
    assert tag == f"v{engine}"
    assert values["NZCVM_WEBAPP_DATA_NAME"] == f"nzcvm-{tag}"
    lock = DEPLOY.parents[1] / "nzcvm_webapp/nzcvm_webapp_backend/requirements.lock"
    assert f"nzcvm=={engine} " in lock.read_text()
    manifest = (DEPLOY / "releases/20261220/data.sha256").read_text()
    assert f"  ./{values['NZCVM_WEBAPP_DATA_MARKER']}\n" in manifest
    assert values["NZCVM_WEBAPP_CHECK_PATH"] == "api/settings"
    assert "NZCVM_WEBAPP_MODEL_VERSIONS" not in values


def test_page_server_passes_the_api_and_the_old_addresses_to_the_backend():
    nginx = DEPLOY.parents[1] / "nzcvm_webapp/nzcvm_webapp_frontend/nginx.conf"
    locations = re.findall(r"location (\S+) \{", nginx.read_text())
    assert "/api/" in locations
    # So that the backend can tell an old page to reload.
    assert "/run-nzcvm" in locations
    assert "/geojson/" not in locations and "/model-versions/" not in locations
