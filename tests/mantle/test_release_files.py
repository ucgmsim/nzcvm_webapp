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
