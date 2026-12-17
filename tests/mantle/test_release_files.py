"""Check the facts pinned in every release folder against each other."""

import re
from pathlib import Path

import pytest
from conftest import DEPLOY

RELEASES = sorted((DEPLOY / "releases").iterdir())


def settings(release: Path) -> dict[str, str]:
    lines = (release / "deployment.env").read_text().splitlines()
    return dict(
        line.split("=", 1) for line in lines if line and not line.startswith("#")
    )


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


def test_no_deployed_file_names_the_failing_raid():
    naming_it = [
        path
        for path in DEPLOY.rglob("*")
        if path.is_file()
        and path.name != "README.md"
        and "/mnt/mantle_data" in path.read_text()
    ]
    assert naming_it == []
