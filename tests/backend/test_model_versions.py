"""Check which model versions are offered, and how they are named and ordered."""

import json
from collections.abc import Callable
from pathlib import Path

import pytest
import yaml
from flask.testing import FlaskClient

from nzcvm_webapp.nzcvm_webapp_backend import app as backend
from nzcvm_webapp.nzcvm_webapp_backend import generate_model_outlines
from nzcvm_webapp.nzcvm_webapp_backend.model_versions import (
    display_name,
    in_list_order,
)
from velocity_modelling.constants import MODEL_VERSIONS_ROOT

NINE = [
    "3p01_EP2020",
    "3p01_EP2010",
    "2p09",
    "2p09_no_basin",
    "2p08",
    "2p07",
    "2p06",
    "2p03",
    "2p02",
]
OUTLINE = {
    "type": "FeatureCollection",
    "features": [
        {
            "type": "Feature",
            "properties": {},
            "geometry": {
                "type": "Polygon",
                "coordinates": [[[172, -43], [173, -43], [173, -44], [172, -43]]],
            },
        }
    ],
}


def test_versions_are_listed_newest_first():
    assert in_list_order(sorted(NINE)) == NINE


@pytest.mark.parametrize(
    "version, name",
    [
        ("2p09", "2.09"),
        ("3p01_EP2020", "3.01 EP2020"),
        ("2p09_no_basin", "2.09 no basin"),
    ],
)
def test_display_name_keeps_capitals(version: str, name: str):
    assert display_name(version) == name


def test_installed_engine_has_exactly_these_versions():
    """A new engine may bring versions that this app has not been tried with."""
    installed = {path.stem for path in MODEL_VERSIONS_ROOT.glob("*.yaml")}
    assert installed == {*NINE, "3p01_EP2025"}


class Versions:
    """A small engine and data folder, and the outlines made from them."""

    def __init__(self, folder: Path, monkeypatch: pytest.MonkeyPatch):
        self.definitions = folder / "engine/model_versions"
        self.outlines = folder / "outlines"
        data = folder / "data"
        self.definitions.mkdir(parents=True)
        (data / "regional/Canterbury").mkdir(parents=True)
        (data / "regional/Canterbury/outline.geojson").write_text(json.dumps(OUTLINE))
        registry = {"tomography": [{"name": "EP2010"}, {"name": "EP2020"}]}
        (data / "nzcvm_registry.yaml").write_text(yaml.safe_dump(registry))
        monkeypatch.setenv("NZCVM_DATA_ROOT", str(data))
        monkeypatch.setattr(backend, "MODEL_VERSIONS_DIR", self.definitions)
        monkeypatch.setattr(backend, "GEOJSON_DIR", self.outlines)

    def define(self, version: str, tomography: str, *basins: str) -> None:
        definition: dict = {"tomography": [{"name": tomography, "GTL": True}]}
        if basins:
            definition["basins"] = list(basins)
        path = self.definitions / f"{version}.yaml"
        path.write_text(yaml.safe_dump(definition))

    def generate(self) -> None:
        """Make the outlines; startup.sh carries on whatever this ends with."""
        try:
            generate_model_outlines.main(
                str(self.definitions.parent), output_dir=str(self.outlines)
            )
        except generate_model_outlines.typer.Exit:
            pass

    def features(self, version: str) -> list:
        path = self.outlines / f"{version}_basins.geojson"
        return json.loads(path.read_text())["features"]


@pytest.fixture
def versions(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Versions:
    return Versions(tmp_path, monkeypatch)


@pytest.fixture
def client() -> FlaskClient:
    return backend.app.test_client()


def listed(client: FlaskClient) -> list[dict]:
    response = client.get("/model-versions/list")
    assert response.status_code == 200
    return response.get_json()["model_versions"]


def test_list_is_named_ordered_and_has_one_default(
    versions: Versions, client: FlaskClient
):
    for version in sorted(NINE):
        versions.define(version, "EP2020", "Canterbury_v25p9")
    versions.generate()
    models = listed(client)
    assert [model["version"] for model in models] == NINE
    assert [m["version"] for m in models if m["default"]] == ["2p09"]
    assert models[0] == {
        "version": "3p01_EP2020",
        "display_version": "3.01 EP2020",
        "geojson_file": "3p01_EP2020_basins.geojson",
        "yaml_file": "3p01_EP2020.yaml",
        "base_version": "3p01",
        "default": False,
    }


def test_version_whose_tomography_the_data_lacks_is_left_out(
    versions: Versions, client: FlaskClient, capsys: pytest.CaptureFixture[str]
):
    versions.define("2p09", "EP2020", "Canterbury_v25p9")
    versions.define("3p01_EP2025", "EP2025", "Canterbury_v25p9")
    versions.generate()
    assert [model["version"] for model in listed(client)] == ["2p09"]
    reason = [line for line in capsys.readouterr().out.splitlines() if "EP2025" in line]
    assert any("3p01_EP2025" in line and "tomography" in line for line in reason)


def test_version_without_basins_has_empty_outlines(
    versions: Versions, client: FlaskClient
):
    versions.define("2p09_no_basin", "EP2020")
    versions.generate()
    assert [model["version"] for model in listed(client)] == ["2p09_no_basin"]
    outline = client.get("/geojson/2p09_no_basin_basins.geojson").get_json()
    assert outline == {"type": "FeatureCollection", "features": []}


def test_version_whose_basins_have_no_outline_files_is_left_out(
    versions: Versions, client: FlaskClient, capsys: pytest.CaptureFixture[str]
):
    versions.define("2p08", "EP2020", "Atlantis_v25p9")
    versions.define("2p09", "EP2020", "Canterbury_v25p9")
    versions.generate()
    assert [model["version"] for model in listed(client)] == ["2p09"]
    assert "Atlantis_v25p9" in capsys.readouterr().out


def test_version_with_basins_has_their_outlines(versions: Versions):
    versions.define("2p09", "EP2020", "Canterbury_v25p9")
    versions.generate()
    assert len(versions.features("2p09")) == 1


@pytest.fixture
def from_shell(versions: Versions, monkeypatch: pytest.MonkeyPatch) -> Callable:
    monkeypatch.setattr(
        generate_model_outlines, "MODEL_VERSIONS_ROOT", versions.definitions
    )
    return versions


def test_command_uses_the_installed_engine_by_default(from_shell: Versions):
    """startup.sh gives the output folder only."""
    from typer.testing import CliRunner

    from_shell.define("2p09", "EP2020", "Canterbury_v25p9")
    result = CliRunner().invoke(
        generate_model_outlines.app,
        ["generate", "--output", str(from_shell.outlines)],
    )
    assert result.exit_code == 0, result.output
    assert len(from_shell.features("2p09")) == 1
